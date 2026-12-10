"""Narração neural PT-BR (edge-tts) com marcação de tempo por palavra."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from pathlib import Path

from .ffmpeg_utils import run_cmd
from .security import safe_resolve

VOICES_PT_BR = (
    "pt-BR-AntonioNeural",
    "pt-BR-FranciscaNeural",
    "pt-BR-ThalitaMultilingualNeural",
    "pt-BR-MacerioMultilingualNeural",
)


@dataclass
class NarrationResult:
    audio: Path
    words: list[tuple[float, float, str]] = field(default_factory=list)  # (início, fim, palavra) em segundos


async def _edge_tts_stream(text: str, voice: str, rate: str, out_path: Path) -> list[tuple[float, float, str]]:
    try:
        import edge_tts  # type: ignore
    except ImportError as exc:
        raise RuntimeError("Biblioteca 'edge-tts' não instalada. Rode: pip install -r requirements.txt") from exc

    try:
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate, boundary="WordBoundary")
    except TypeError:  # versões antigas do edge-tts
        communicate = edge_tts.Communicate(text=text, voice=voice, rate=rate)

    words: list[tuple[float, float, str]] = []
    with out_path.open("wb") as fp:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                fp.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                start = chunk["offset"] / 10_000_000
                end = start + chunk["duration"] / 10_000_000
                words.append((start, end, chunk["text"]))
    return words


def _to_aac(src: Path, dest: Path) -> None:
    run_cmd(["ffmpeg", "-y", "-i", str(src), "-ar", "44100", "-ac", "2", "-c:a", "aac", "-b:a", "192k", str(dest)])


def generate_narration(
    scene: dict,
    voice: str,
    rate: str,
    out_audio: Path,
    base_dir: Path,
    demo_offline: bool = False,
) -> NarrationResult:
    """Usa áudio local da cena, gera via edge-tts ou cria silêncio calibrado (modo demo)."""
    if scene.get("audio_path"):
        src = safe_resolve(base_dir, scene["audio_path"])
        if not src.exists():
            raise FileNotFoundError(f"Áudio da cena não encontrado: {src.name}")
        _to_aac(src, out_audio)
        return NarrationResult(out_audio)

    text = (scene.get("narration") or "").strip()
    if not text:
        raise ValueError(f"Cena '{scene.get('id')}' sem narração.")

    if demo_offline:
        duration = round(max(2.0, min(8.0, len(text.split()) / 2.6)), 2)
        run_cmd(["ffmpeg", "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", str(duration),
                 "-c:a", "aac", "-b:a", "128k", str(out_audio)])
        return NarrationResult(out_audio)

    raw_mp3 = out_audio.with_suffix(".mp3")
    words = asyncio.run(_edge_tts_stream(text, voice, rate, raw_mp3))
    _to_aac(raw_mp3, out_audio)
    raw_mp3.unlink(missing_ok=True)
    return NarrationResult(out_audio, words)


async def _list_voices() -> list[str]:
    import edge_tts  # type: ignore

    voices = await edge_tts.list_voices()
    return sorted(v["ShortName"] for v in voices if v.get("Locale", "").startswith("pt-"))


def list_portuguese_voices() -> list[str]:
    try:
        found = asyncio.run(_list_voices())
        return found or list(VOICES_PT_BR)
    except Exception:  # noqa: BLE001 - fallback offline
        return list(VOICES_PT_BR)


def preview_voice(text: str, voice: str, rate: str, out_mp3: Path) -> Path:
    asyncio.run(_edge_tts_stream(text, voice, rate, out_mp3))
    return out_mp3
