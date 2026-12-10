"""Interface de linha de comando do ForgeBrain BR Studio."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .ai_images import GEMINI_MODELS
from .config import OUTPUT_DIR, PROJECT_ROOT, ApiKeys, BuildOptions
from .pipeline import VISUAL_SOURCES, EpisodeBuilder
from .security import sanitize_slug


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="ForgeBrain BR Studio - vídeos 16:9 + Shorts 9:16 automatizados")
    p.add_argument("manifest", type=Path, help="Arquivo JSON do episódio")
    p.add_argument("--output-dir", type=Path, default=None, help="Pasta de saída (padrão: ./output/<slug>)")
    p.add_argument("--visual-source", choices=tuple(VISUAL_SOURCES), default="auto")
    p.add_argument("--broll-provider", choices=("auto", "pixabay", "pexels"), default="auto")
    p.add_argument("--gemini-model", default=GEMINI_MODELS[0])
    p.add_argument("--no-burn-subs", action="store_true")
    p.add_argument("--no-logo", action="store_true", help="Não aplica a marca d'água do canal")
    p.add_argument("--no-intro", action="store_true", help="Não adiciona a abertura do canal")
    p.add_argument("--video-speed", type=float, default=1.0, help="Velocidade dos clipes de vídeo (ex.: 1.25)")
    p.add_argument("--skip-short", action="store_true")
    p.add_argument("--skip-long", action="store_true")
    p.add_argument("--demo-offline", action="store_true", help="Testa o pipeline sem TTS nem APIs")
    p.add_argument("--preset", default="medium", choices=("ultrafast", "veryfast", "fast", "medium", "slow"))
    # Chaves via CLI ficam no histórico do shell: preferir .env. Mantidas por compatibilidade.
    p.add_argument("--pixabay-api-key", default=None, help=argparse.SUPPRESS)
    p.add_argument("--pexels-api-key", default=None, help=argparse.SUPPRESS)
    return p.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    manifest = args.manifest.resolve()
    if not manifest.is_file():
        print(f"Erro: arquivo JSON não encontrado: {manifest}", file=sys.stderr)
        return 1
    data = json.loads(manifest.read_text(encoding="utf-8"))
    keys = ApiKeys.from_env().merged(ApiKeys(pixabay=args.pixabay_api_key, pexels=args.pexels_api_key))
    options = BuildOptions(
        visual_source=args.visual_source,
        stock_provider=args.broll_provider,
        gemini_model=args.gemini_model,
        burn_subtitles=not args.no_burn_subs,
        watermark_logo=not args.no_logo,
        intro_channel=not args.no_intro,
        video_speed=max(0.5, min(2.0, args.video_speed)),
        make_long=not args.skip_long,
        make_short=not args.skip_short,
        demo_offline=args.demo_offline,
        preset=args.preset,
    )
    slug = sanitize_slug(data.get("slug") or data.get("title", manifest.stem))
    out_dir = (args.output_dir or OUTPUT_DIR / slug).resolve()
    try:
        # Caminhos de mídia nos manifestos são relativos à raiz do projeto.
        result = EpisodeBuilder(data, PROJECT_ROOT, out_dir, keys, options).build()
    except Exception as exc:  # noqa: BLE001
        print(f"\nErro: {exc}", file=sys.stderr)
        return 2
    for path in (result.long_video, result.short_video, result.credits_file, result.description_file):
        if path:
            print(f"  -> {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
