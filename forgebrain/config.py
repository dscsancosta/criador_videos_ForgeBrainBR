"""Configuração central: caminhos do projeto e carregamento seguro de variáveis de ambiente."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .security import register_secret

PROJECT_ROOT = Path(__file__).resolve().parent.parent
ASSETS_DIR = PROJECT_ROOT / "assets"
EPISODES_DIR = PROJECT_ROOT / "episodes"
OUTPUT_DIR = PROJECT_ROOT / "output"
CACHE_DIR = PROJECT_ROOT / "cache"
BROLL_CACHE_DIR = CACHE_DIR / "broll"
IMAGE_CACHE_DIR = CACHE_DIR / "images"
AI_CACHE_DIR = CACHE_DIR / "ai_images"
LOGO_PATH = ASSETS_DIR / "logo.png"
LOGO_CIRCLE_PATH = ASSETS_DIR / "logo_circle.png"
BANNER_PATH = ASSETS_DIR / "banner.jpg"
FAVICON_PATH = ASSETS_DIR / "favicon.png"
RECENT_MEDIA_FILE = CACHE_DIR / "recent_media.json"

KEY_NAMES = ("PIXABAY_API_KEY", "PEXELS_API_KEY", "GEMINI_API_KEY")


def load_local_dotenv(*dirs: Path) -> None:
    """Carrega KEY=VALUE de `.env` (e `.env.txt`, por compatibilidade) sem sobrescrever o ambiente."""
    seen: set[Path] = set()
    for directory in dirs:
        for name in (".env", ".env.txt"):
            env_file = (directory / name).resolve()
            if env_file in seen or not env_file.is_file():
                continue
            seen.add(env_file)
            for raw_line in env_file.read_text(encoding="utf-8-sig").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip().removeprefix("export ").strip()
                value = value.strip().strip('"').strip("'")
                if key and value and key not in os.environ:
                    os.environ[key] = value


@dataclass
class ApiKeys:
    pixabay: str | None = None
    pexels: str | None = None
    gemini: str | None = None

    @classmethod
    def from_env(cls) -> "ApiKeys":
        load_local_dotenv(PROJECT_ROOT, Path.cwd())
        keys = cls(
            pixabay=(os.environ.get("PIXABAY_API_KEY") or "").strip() or None,
            pexels=(os.environ.get("PEXELS_API_KEY") or "").strip() or None,
            gemini=(os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()
            or None,
        )
        keys.register()
        return keys

    def register(self) -> None:
        for value in (self.pixabay, self.pexels, self.gemini):
            register_secret(value)

    def merged(self, override: "ApiKeys") -> "ApiKeys":
        """Chaves digitadas na interface têm prioridade sobre as do .env."""
        result = ApiKeys(
            pixabay=override.pixabay or self.pixabay,
            pexels=override.pexels or self.pexels,
            gemini=override.gemini or self.gemini,
        )
        result.register()
        return result


@dataclass
class BuildOptions:
    """Opções de renderização compartilhadas entre CLI e interface Streamlit."""

    visual_source: str = "auto"  # auto | stock_video | stock_image | gemini | card
    stock_provider: str = "auto"  # auto | pixabay | pexels
    gemini_model: str = "gemini-2.5-flash-image"
    gemini_style: str = (
        "cinematic, dark tech aesthetic, high detail, dramatic lighting, "
        "no text, no letters, no watermark"
    )
    burn_subtitles: bool = True
    make_long: bool = True
    make_short: bool = True
    watermark_logo: bool = True
    intro_channel: bool = True
    video_speed: float = 1.0
    demo_offline: bool = False
    crf: int = 20
    preset: str = "medium"
    fps: int = 30
    extra: dict = field(default_factory=dict)
