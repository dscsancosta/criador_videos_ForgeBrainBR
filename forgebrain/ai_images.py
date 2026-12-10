"""Geração de imagens por cena com a API Gemini (modelos de imagem nativos / "Nano Banana")."""

from __future__ import annotations

import base64
from pathlib import Path
from typing import Callable

import requests

from .media_sources import MediaResult, build_session, cache_key
from .security import redact

GEMINI_ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
GEMINI_MODELS = (
    "gemini-3.1-flash-lite-image",
    "gemini-3.1-flash-image",
    "gemini-3-pro-image",
    "gemini-2.5-flash-image",
    "gemini-3.1-flash-image-preview",
    "gemini-3-pro-image-preview",
)

LogFn = Callable[[str], None]


class GeminiImageError(RuntimeError):
    pass


def build_scene_prompt(scene: dict, style: str, vertical: bool) -> str:
    """Monta um prompt visual a partir dos campos da cena (ou usa `image_prompt` se existir)."""
    custom = (scene.get("image_prompt") or "").strip()
    if custom:
        base = custom
    else:
        parts = [
            f"Scene concept: {scene.get('title', '')}.",
            f"Visual context: {scene.get('visual_note', '')}." if scene.get("visual_note") else "",
            f"Key visual elements: {scene.get('broll_query', '')}." if scene.get("broll_query") else "",
        ]
        base = " ".join(p for p in parts if p)
    framing = "vertical 9:16 composition for YouTube Shorts" if vertical else "widescreen 16:9 composition for YouTube"
    return (
        f"Create a photorealistic editorial illustration for a Brazilian tech news YouTube channel. "
        f"{base} Style: {style}. Framing: {framing}. "
        f"Leave the lower third relatively clean for subtitles. Do not render any text, logos or watermarks."
    )


class GeminiImageClient:
    def __init__(self, api_key: str, model: str, cache_dir: Path, log: LogFn = print, timeout: int = 120) -> None:
        self.api_key = api_key
        self.model = model
        self.cache_dir = cache_dir
        self.log = log
        self.timeout = timeout
        # 429 (cota) não é repetido: a mensagem da API é mostrada ao usuário imediatamente.
        self.session = build_session(retry_statuses=(500, 502, 503, 504))

    def generate(self, prompt: str, aspect_ratio: str = "16:9", use_cache: bool = True) -> Path:
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        dest = self.cache_dir / f"gemini_{cache_key(self.model, aspect_ratio, prompt)}.png"
        if use_cache and dest.exists() and dest.stat().st_size > 5_000:
            self.log(f"    [Gemini] Reutilizando imagem em cache: {dest.name}")
            return dest

        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseModalities": ["TEXT", "IMAGE"],
                "imageConfig": {"aspectRatio": aspect_ratio},
            },
        }
        # A chave vai no cabeçalho (nunca na URL) para não vazar em logs/proxies.
        headers = {"x-goog-api-key": self.api_key, "Content-Type": "application/json"}
        try:
            resp = self.session.post(
                GEMINI_ENDPOINT.format(model=self.model), json=body, headers=headers, timeout=self.timeout
            )
        except requests.RequestException as exc:
            raise GeminiImageError(redact(f"Erro de conexão com a API Gemini: {exc}")) from exc

        if resp.status_code != 200:
            try:
                msg = resp.json().get("error", {}).get("message", "")
            except ValueError:
                msg = resp.text[:300]
            raise GeminiImageError(redact(f"Gemini HTTP {resp.status_code}: {msg[:400]}") + (
                " — Cota esgotada ou modelo sem cota gratuita: ative o faturamento no Google AI Studio "
                "ou escolha outro modelo." if resp.status_code == 429 else ""))

        data = resp.json()
        for cand in data.get("candidates", []):
            for part in (cand.get("content") or {}).get("parts", []):
                inline = part.get("inlineData") or part.get("inline_data")
                if inline and inline.get("data"):
                    dest.write_bytes(base64.b64decode(inline["data"]))
                    self.log(f"    [Gemini OK] Imagem gerada -> {dest.name}")
                    return dest
        reason = (data.get("promptFeedback") or {}).get("blockReason") or (
            (data.get("candidates") or [{}])[0].get("finishReason", "sem imagem na resposta")
        )
        raise GeminiImageError(f"Gemini não retornou imagem ({reason}).")

    def scene_image(self, scene: dict, style: str, width: int, height: int) -> MediaResult:
        vertical = height > width
        prompt = build_scene_prompt(scene, style, vertical)
        path = self.generate(prompt, "9:16" if vertical else "16:9")
        return MediaResult(path, "image", "gemini", f"Imagem gerada por IA ({self.model})")


def test_gemini_key(key: str) -> tuple[bool, str]:
    try:
        r = build_session().get(
            "https://generativelanguage.googleapis.com/v1beta/models",
            headers={"x-goog-api-key": key},
            params={"pageSize": 200},
            timeout=15,
        )
        if r.status_code == 200:
            names = [m.get("name", "").split("/")[-1] for m in r.json().get("models", [])]
            image_models = [n for n in names if "image" in n]
            extra = f" Modelos de imagem: {', '.join(image_models[:5])}" if image_models else ""
            return True, f"Gemini OK.{extra}"
        return False, f"Gemini recusou a chave (HTTP {r.status_code})."
    except requests.RequestException as exc:
        return False, redact(f"Erro de conexão com Gemini: {exc}")
