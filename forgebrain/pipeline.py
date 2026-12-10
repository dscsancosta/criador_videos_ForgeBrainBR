"""Pipeline de montagem: narração -> mídia por cena -> clipes -> concatenação -> legendas/logo."""

from __future__ import annotations

import json
import math
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from . import CHANNEL_URL
from .ai_images import GeminiImageClient, GeminiImageError
from .config import AI_CACHE_DIR, BROLL_CACHE_DIR, IMAGE_CACHE_DIR, ApiKeys, BuildOptions
from .ffmpeg_utils import check_ffmpeg, get_media_duration, run_cmd
from .media_sources import MediaResult, StockMediaClient
from .security import redact, safe_color, safe_resolve, sanitize_id, sanitize_slug
from .subtitles import SceneTiming, build_srt
from .tts import generate_narration
from .visuals import create_fallback_card, create_intro_card, make_watermark

LogFn = Callable[[str], None]
ProgressFn = Callable[[float, str], None]

VISUAL_SOURCES = {
    "auto": "Automático (vídeo → imagem → IA → cartão)",
    "stock_video": "Vídeo B-roll (Pixabay/Pexels)",
    "stock_image": "Imagem de banco (Pixabay/Pexels)",
    "gemini": "Imagem gerada por IA (Gemini)",
    "card": "Cartão gráfico ForgeBrain",
}

MAX_SCENES = 60
MAX_NARRATION_CHARS = 3000


# --------------------------------------------------------------------------- validação
def validate_episode(data: dict[str, Any]) -> list[str]:
    """Valida o manifesto do episódio e retorna lista de erros legíveis (vazia = OK)."""
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["O manifesto deve ser um objeto JSON."]
    if not (data.get("title") or "").strip():
        errors.append("Campo 'title' é obrigatório.")
    for key in ("scenes", "short_scenes"):
        scenes = data.get(key) or []
        if not isinstance(scenes, list):
            errors.append(f"'{key}' deve ser uma lista.")
            continue
        if len(scenes) > MAX_SCENES:
            errors.append(f"'{key}' excede o limite de {MAX_SCENES} cenas.")
        for i, sc in enumerate(scenes, 1):
            if not isinstance(sc, dict):
                errors.append(f"{key}[{i}] inválida.")
                continue
            narration = (sc.get("narration") or "").strip()
            if not narration and not sc.get("audio_path"):
                errors.append(f"{key}[{i}] ('{sc.get('id', '?')}') sem narração.")
            if len(narration) > MAX_NARRATION_CHARS:
                errors.append(f"{key}[{i}] narração muito longa (máx. {MAX_NARRATION_CHARS} caracteres).")
            vs = sc.get("visual_source")
            if vs and vs not in VISUAL_SOURCES:
                errors.append(f"{key}[{i}] visual_source inválido: {vs}")
    if not data.get("scenes") and not data.get("short_scenes"):
        errors.append("Inclua ao menos uma cena em 'scenes' ou 'short_scenes'.")
    return errors


def normalize_episode(data: dict[str, Any]) -> dict[str, Any]:
    data = dict(data)
    data["slug"] = sanitize_slug(data.get("slug") or data.get("title", ""))
    for key in ("scenes", "short_scenes"):
        cleaned = []
        for i, sc in enumerate(data.get(key) or [], 1):
            sc = dict(sc)
            sc["id"] = sanitize_id(sc.get("id", ""), f"cena_{i:02d}")
            sc["accent_color"] = safe_color(sc.get("accent_color"))
            cleaned.append(sc)
        data[key] = cleaned
    return data


# --------------------------------------------------------------------------- resultado
@dataclass
class BuildResult:
    out_dir: Path
    long_video: Path | None = None
    long_srt: Path | None = None
    short_video: Path | None = None
    short_srt: Path | None = None
    credits_file: Path | None = None
    description_file: Path | None = None
    scene_report: list[dict[str, str]] = field(default_factory=list)


# --------------------------------------------------------------------------- builder
class EpisodeBuilder:
    def __init__(
        self,
        episode: dict[str, Any],
        base_dir: Path,
        out_dir: Path,
        keys: ApiKeys,
        options: BuildOptions,
        log: LogFn = print,
        progress: ProgressFn | None = None,
    ) -> None:
        self.data = normalize_episode(episode)
        self.base_dir = base_dir.resolve()
        self.out_dir = out_dir.resolve()
        self.keys = keys
        self.opt = options
        self.log = log
        self.progress = progress or (lambda f, m: None)
        offline = options.demo_offline
        self.stock = StockMediaClient(
            pixabay_key=None if offline else keys.pixabay,
            pexels_key=None if offline else keys.pexels,
            video_cache=BROLL_CACHE_DIR,
            image_cache=IMAGE_CACHE_DIR,
            provider=options.stock_provider,
            log=log,
        )
        self.gemini = (
            GeminiImageClient(keys.gemini, options.gemini_model, AI_CACHE_DIR, log=log)
            if keys.gemini and not offline
            else None
        )
        self.report: list[dict[str, str]] = []
        self._steps_done = 0
        self._steps_total = 1

    # ---------------------------------------------------------------- helpers
    def _step(self, message: str) -> None:
        self._steps_done += 1
        self.progress(min(0.99, self._steps_done / max(1, self._steps_total)), message)

    def _source_chain(self, scene: dict) -> list[str]:
        primary = scene.get("visual_source") or self.opt.visual_source
        chains = {
            "auto": ["stock_video", "stock_image", "gemini", "card"],
            "stock_video": ["stock_video", "stock_image", "gemini", "card"],
            "stock_image": ["stock_image", "stock_video", "gemini", "card"],
            "gemini": ["gemini", "stock_image", "stock_video", "card"],
            "card": ["card"],
        }
        return chains.get(primary, chains["auto"])

    def resolve_visual(self, scene: dict, width: int, height: int, work_dir: Path) -> MediaResult:
        """Decide a mídia de cada cena: local > fonte escolhida > fallbacks > cartão."""
        if scene.get("video_path"):
            p = safe_resolve(self.base_dir, scene["video_path"])
            if not p.exists():
                raise FileNotFoundError(f"Vídeo da cena '{scene['id']}' não encontrado: {p.name}")
            return MediaResult(p, "video", "local")
        if scene.get("image_path"):
            p = safe_resolve(self.base_dir, scene["image_path"])
            if not p.exists():
                raise FileNotFoundError(f"Imagem da cena '{scene['id']}' não encontrada: {p.name}")
            if scene.get("credit"):
                self.stock._add_credit(str(scene["credit"])[:300])
            return MediaResult(p, "image", scene.get("image_source") or "local")

        query = (scene.get("broll_query") or scene.get("title") or "").strip()
        title_pt = (scene.get("title") or "").strip()
        for source in self._source_chain(scene):
            if source == "stock_video" and self.stock.has_any_key and query:
                r = self.stock.fetch_video(query, width, height, alt_query_pt=title_pt)
                if r:
                    return r
            elif source == "stock_image" and self.stock.has_any_key and query:
                r = self.stock.fetch_image(query, width, height, alt_query_pt=title_pt)
                if r:
                    return r
            elif source == "gemini" and self.gemini:
                try:
                    return self.gemini.scene_image(scene, self.opt.gemini_style, width, height)
                except GeminiImageError as exc:
                    self.log(f"    [Gemini] {exc}")
                    if "HTTP 4" in str(exc):  # chave/cota/modelo inválido: não insistir nas próximas cenas
                        self.log("    [Gemini] Desativado para o restante deste render; usando fallbacks.")
                        self.gemini = None
            elif source == "card":
                break

        card = work_dir / f"{scene['id']}_card.png"
        create_fallback_card(scene.get("title", "ForgeBrain BR"), scene.get("visual_note", ""), card,
                             width, height, scene.get("accent_color", "#F59E0B"),
                             include_logo=not self.opt.watermark_logo)
        return MediaResult(card, "image", "card")

    def _video_duration_eff(self, path: Path) -> float:
        return max(0.5, get_media_duration(path) / max(0.5, self.opt.video_speed))

    def resolve_visual_segments(
        self, scene: dict, duration: float, width: int, height: int, work_dir: Path
    ) -> list[tuple[MediaResult, float]]:
        """Retorna segmentos (mídia, duração) que cobrem `duration` sem repetir um vídeo em loop."""
        primary = self.resolve_visual(scene, width, height, work_dir)
        if primary.kind != "video":
            return [(primary, duration)]

        eff = self._video_duration_eff(primary.path)
        if eff >= duration - 0.15:
            return [(primary, duration)]

        # Clipe mais curto que a cena: busca clipes adicionais (ou imagem) em vez de fazer loop
        segments: list[tuple[MediaResult, float]] = [(primary, eff)]
        remaining = duration - eff
        query = (scene.get("broll_query") or scene.get("title") or "").strip()
        title_pt = (scene.get("title") or "").strip()

        for _ in range(3):
            if remaining <= 0.2 or not self.stock.has_any_key or not query:
                break
            extra = self.stock.fetch_video(query, width, height, alt_query_pt=title_pt)
            if not extra:
                break
            extra_eff = self._video_duration_eff(extra.path)
            seg_d = min(remaining, extra_eff)
            segments.append((extra, seg_d))
            remaining -= seg_d

        if remaining > 0.2:
            # Completa o restante com imagem (sem repetir vídeo em loop)
            img_seg: MediaResult | None = None
            if self.stock.has_any_key and query:
                img_seg = self.stock.fetch_image(query, width, height, alt_query_pt=title_pt)
            if not img_seg and self.gemini:
                try:
                    img_seg = self.gemini.scene_image(scene, self.opt.gemini_style, width, height)
                except GeminiImageError:
                    pass
            if not img_seg:
                card = work_dir / f"{scene['id']}_fill_card.png"
                create_fallback_card(
                    scene.get("title", "Forge Brain"), scene.get("visual_note", ""), card,
                    width, height, scene.get("accent_color", "#F59E0B"),
                    include_logo=not self.opt.watermark_logo,
                )
                img_seg = MediaResult(card, "image", "card")
            segments.append((img_seg, remaining))

        return segments

    def _encode_args(self) -> list[str]:
        return ["-c:v", "libx264", "-preset", self.opt.preset, "-crf", str(self.opt.crf),
                "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "192k", "-ar", "44100"]

    def render_scene_clip(
        self, segments: list[tuple[MediaResult, float]], audio: Path, duration: float,
        out_clip: Path, width: int, height: int, index: int,
    ) -> Path:
        fps = self.opt.fps
        fade_out_start = max(0.0, duration - 0.3)
        fades = f"fade=t=in:st=0:d=0.3,fade=t=out:st={fade_out_start:.3f}:d=0.3"
        speed_filter = f"setpts=PTS/{self.opt.video_speed:.3f}," if abs(self.opt.video_speed - 1.0) > 1e-3 else ""

        if len(segments) == 1:
            media, _ = segments[0]
            if media.kind == "video":
                vf = (f"{speed_filter}scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                      f"fps={fps},eq=brightness=-0.05:contrast=1.06,setsar=1,{fades},format=yuv420p")
                cmd = ["ffmpeg", "-y", "-i", str(media.path), "-i", str(audio)]
            else:
                frames = max(1, int(math.ceil(duration * fps)))
                if index % 2 == 0:
                    z, x, y = "min(zoom+0.0006,1.10)", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
                else:
                    z, x, y = "if(eq(on,0),1.10,max(zoom-0.0006,1.0))", "iw/2-(iw/zoom/2)", "ih/2-(ih/zoom/2)"
                vf = (f"scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                      f"crop={width * 2}:{height * 2},"
                      f"zoompan=z='{z}':d={frames}:x='{x}':y='{y}':s={width}x{height}:fps={fps},"
                      f"setsar=1,{fades},format=yuv420p")
                cmd = ["ffmpeg", "-y", "-loop", "1", "-i", str(media.path), "-i", str(audio)]
            cmd += ["-t", f"{duration:.3f}", "-vf", vf, "-map", "0:v:0", "-map", "1:a:0",
                    *self._encode_args(), "-shortest", str(out_clip)]
            run_cmd(cmd)
            return out_clip

        # Múltiplos segmentos na mesma cena: normaliza cada trecho e concatena sem loop
        cmd = ["ffmpeg", "-y"]
        chains: list[str] = []
        concat_inputs = []
        for i, (media, seg_dur) in enumerate(segments):
            if media.kind == "video":
                cmd += ["-i", str(media.path)]
                chains.append(
                    f"[{i}:v]{speed_filter}trim=0:{seg_dur:.3f},setpts=PTS-STARTPTS,"
                    f"scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},"
                    f"fps={fps},eq=brightness=-0.05:contrast=1.06,setsar=1,format=yuv420p[v{i}]"
                )
            else:
                frames = max(1, int(math.ceil(seg_dur * fps)))
                cmd += ["-loop", "1", "-t", f"{seg_dur:.3f}", "-i", str(media.path)]
                chains.append(
                    f"[{i}:v]scale={width * 2}:{height * 2}:force_original_aspect_ratio=increase,"
                    f"crop={width * 2}:{height * 2},"
                    f"zoompan=z='min(zoom+0.0005,1.08)':d={frames}:x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)'"
                    f":s={width}x{height}:fps={fps},setsar=1,format=yuv420p[v{i}]"
                )
            concat_inputs.append(f"[v{i}]")
        audio_idx = len(segments)
        cmd += ["-i", str(audio)]
        chains.append(f"{''.join(concat_inputs)}concat=n={len(segments)}:v=1:a=0,{fades},format=yuv420p[vout]")
        cmd += ["-filter_complex", ";".join(chains), "-map", "[vout]", "-map", f"{audio_idx}:a:0",
                "-t", f"{duration:.3f}", *self._encode_args(), "-shortest", str(out_clip)]
        run_cmd(cmd)
        return out_clip

    # ---------------------------------------------------------------- montagem
    def assemble(self, scenes: list[dict], label: str, out_video: Path, out_srt: Path, work_dir: Path,
                 rate: str, width: int, height: int, max_words: int, bg_music: Path | None) -> Path:
        work_dir.mkdir(parents=True, exist_ok=True)
        voice = self.data.get("voice", "pt-BR-AntonioNeural")
        clips: list[Path] = []
        timings: list[SceneTiming] = []
        cursor = 0.0

        if self.opt.intro_channel:
            self.log(f"  [{label} 0/{len(scenes)}] Abertura oficial do canal")
            intro_scene = {
                "id": "intro_canal",
                "narration": "Forge Brain. Dados, Inteligência e Ação.",
            }
            intro_narr = generate_narration(
                intro_scene, voice, rate, work_dir / "00_intro_canal.m4a",
                self.base_dir, self.opt.demo_offline,
            )
            intro_dur = get_media_duration(intro_narr.audio)
            intro_img = create_intro_card(work_dir / "00_intro_canal.png", width, height)
            intro_clip = self.render_scene_clip(
                [(MediaResult(intro_img, "image", "canal"), intro_dur)],
                intro_narr.audio, intro_dur, work_dir / "00_intro_canal.mp4",
                width, height, 0,
            )
            clips.append(intro_clip)
            cursor += intro_dur
            self.report.append({"formato": label, "cena": "intro_canal", "fonte": "canal", "tipo": "intro",
                                "duração (s)": f"{intro_dur:.1f}", "arquivo": intro_img.name})

        for idx, scene in enumerate(scenes, 1):
            sid = scene["id"]
            self.log(f"  [{label} {idx}/{len(scenes)}] Cena '{sid}'")
            narr = generate_narration(scene, voice, rate, work_dir / f"{idx:02d}_{sid}.m4a",
                                      self.base_dir, self.opt.demo_offline)
            duration = get_media_duration(narr.audio)
            segments = self.resolve_visual_segments(scene, duration, width, height, work_dir)
            clip = self.render_scene_clip(segments, narr.audio, duration, work_dir / f"{idx:02d}_{sid}.mp4",
                                          width, height, idx)
            clips.append(clip)
            timings.append(SceneTiming(scene.get("narration", ""), cursor, cursor + duration, narr.words))
            cursor += duration
            sources_used = " + ".join(m.source for m, _ in segments)
            files_used = ", ".join(m.path.name for m, _ in segments)
            self.report.append({"formato": label, "cena": sid, "fonte": sources_used,
                                "tipo": segments[0][0].kind, "duração (s)": f"{duration:.1f}", "arquivo": files_used})
            self._step(f"{label}: cena {idx}/{len(scenes)} pronta ({sources_used})")

        build_srt(timings, out_srt, max_words)

        concat_file = work_dir / "concat_list.txt"
        concat_file.write_text("\n".join(f"file '{c.resolve().as_posix()}'" for c in clips), encoding="utf-8")
        merged = work_dir / "merged_raw.mp4"
        run_cmd(["ffmpeg", "-y", "-f", "concat", "-safe", "0", "-i", str(concat_file), "-c", "copy", str(merged)])

        current = merged
        if bg_music and bg_music.exists():
            mixed = work_dir / "merged_music.mp4"
            run_cmd(["ffmpeg", "-y", "-i", str(current), "-stream_loop", "-1", "-i", str(bg_music),
                     "-filter_complex",
                     "[1:a]volume=0.10[bg];[0:a][bg]amix=inputs=2:duration=first:dropout_transition=2[aout]",
                     "-map", "0:v:0", "-map", "[aout]", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                     "-shortest", str(mixed)])
            current = mixed

        self.progress(min(0.99, self._steps_done / max(1, self._steps_total)), f"{label}: finalizando…")
        self._finalize(current, out_video, out_srt, work_dir, width, height)
        self._step(f"{label}: vídeo final pronto")
        return out_video

    def _finalize(self, src: Path, out_video: Path, out_srt: Path, work_dir: Path, width: int, height: int) -> None:
        """Passo final único: queima legendas e aplica a marca d'água do canal."""
        vertical = height > width
        watermark = make_watermark(work_dir / "watermark.png", width, height) if self.opt.watermark_logo else None
        if not self.opt.burn_subtitles and not watermark:
            shutil.copy2(src, out_video)
            return

        chain: list[str] = []
        last = "0:v"
        if self.opt.burn_subtitles:
            # Escala libass para SRT: PlayResY=288. Short: legenda acima da área de UI do YouTube.
            style = (f"FontName=Arial,FontSize={13 if vertical else 16},Bold=1,PrimaryColour=&H00FFFFFF,"
                     f"OutlineColour=&H00000000,BackColour=&H80000000,BorderStyle=1,Outline=1.6,Shadow=0.8,"
                     f"Alignment=2,MarginL=20,MarginR=20,MarginV={75 if vertical else 20}")
            chain.append(f"[{last}]subtitles={out_srt.name}:force_style='{style}'[subs]")
            last = "subs"
        cmd = ["ffmpeg", "-y", "-i", str(src.resolve())]
        if watermark:
            cmd += ["-i", str(watermark.resolve())]
            margin = int(min(width, height) * 0.035)
            y_pos = f"{int(height * 0.06)}" if vertical else f"{margin}"
            chain.append(f"[{last}][1:v]overlay=W-w-{margin}:{y_pos}[out]")
            last = "out"
        cmd += ["-filter_complex", ";".join(chain), "-map", f"[{last}]", "-map", "0:a",
                "-c:v", "libx264", "-preset", self.opt.preset, "-crf", str(max(16, self.opt.crf - 1)),
                "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(out_video.resolve())]
        # cwd na pasta do .srt evita problemas de escape de caminho do Windows no filtro subtitles
        run_cmd(cmd, cwd=out_srt.parent)

    # ---------------------------------------------------------------- execução
    def build(self) -> BuildResult:
        check_ffmpeg()
        errors = validate_episode(self.data)
        if errors:
            raise ValueError("Manifesto inválido:\n- " + "\n- ".join(errors))

        slug = self.data["slug"]
        self.out_dir.mkdir(parents=True, exist_ok=True)
        result = BuildResult(out_dir=self.out_dir)

        bg_music = None
        if self.data.get("background_music"):
            candidate = safe_resolve(self.base_dir, self.data["background_music"])
            bg_music = candidate if candidate.exists() else None

        long_scenes = (self.data.get("scenes") or []) if self.opt.make_long else []
        short_scenes = (self.data.get("short_scenes") or []) if self.opt.make_short else []
        self._steps_total = len(long_scenes) + len(short_scenes) + bool(long_scenes) + bool(short_scenes)

        sources = []
        if self.stock.pixabay_key:
            sources.append("Pixabay")
        if self.stock.pexels_key:
            sources.append("Pexels")
        if self.gemini:
            sources.append(f"Gemini ({self.opt.gemini_model})")
        self.log(f"=== Forge Brain Studio: {self.data.get('title', slug)} ===")
        self.log(f"Saída: {self.out_dir}")
        self.log(f"Fontes de mídia ativas: {', '.join(sources) or 'nenhuma (cartões gráficos)'}")

        try:
            if long_scenes:
                self.log("\n[16:9] Montando vídeo longo 1920x1080…")
                result.long_video = self.out_dir / f"{slug}_16x9.mp4"
                result.long_srt = self.out_dir / f"{slug}_16x9.srt"
                self.assemble(long_scenes, "16:9", result.long_video, result.long_srt, self.out_dir / "_tmp_long",
                              self.data.get("speech_rate", "+4%"), 1920, 1080, 9, bg_music)
            if short_scenes:
                self.log("\n[9:16] Montando YouTube Short 1080x1920…")
                result.short_video = self.out_dir / f"{slug}_short_9x16.mp4"
                result.short_srt = self.out_dir / f"{slug}_short_9x16.srt"
                self.assemble(short_scenes, "9:16", result.short_video, result.short_srt,
                              self.out_dir / "_tmp_short", self.data.get("short_speech_rate", "+8%"),
                              1080, 1920, 5, bg_music)
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(redact(str(exc))) from None

        credits = self.stock.credits
        if credits:
            result.credits_file = self.out_dir / "credits_midia.txt"
            result.credits_file.write_text("Créditos de mídia:\n" + "\n".join(credits) + "\n", encoding="utf-8")

        result.description_file = self.out_dir / "youtube_descricao.txt"
        result.description_file.write_text(self._youtube_description(credits), encoding="utf-8")
        (self.out_dir / "relatorio_cenas.json").write_text(
            json.dumps(self.report, ensure_ascii=False, indent=2), encoding="utf-8")
        result.scene_report = self.report
        self.progress(1.0, "Concluído!")
        self.log("\nConcluído com sucesso!")
        return result

    def _youtube_description(self, credits: list[str]) -> str:
        lines = [self.data.get("title", ""), ""]
        if self.data.get("description"):
            lines += [self.data["description"], ""]
        lines += [f"Inscreva-se no Forge Brain: {CHANNEL_URL}", ""]
        if self.data.get("tags"):
            lines += [" ".join(f"#{t.strip().replace(' ', '')}" for t in self.data["tags"] if t.strip()), ""]
        if credits:
            lines += ["Créditos de mídia (Pixabay/Pexels):", *credits, ""]
        if self.gemini and any(r["fonte"] == "gemini" for r in self.report):
            lines += ["Algumas imagens deste vídeo foram geradas com IA (Google Gemini).", ""]
        return "\n".join(lines)
