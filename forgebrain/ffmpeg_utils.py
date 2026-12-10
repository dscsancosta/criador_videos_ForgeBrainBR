"""Wrappers seguros para FFmpeg/FFprobe."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

from .security import redact

_CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class FFmpegError(RuntimeError):
    pass


def check_ffmpeg() -> None:
    """Garante que ffmpeg e ffprobe estejam instalados no PATH."""
    missing = [b for b in ("ffmpeg", "ffprobe") if shutil.which(b) is None]
    if missing:
        raise FFmpegError(
            f"Não encontrado no PATH: {', '.join(missing)}. "
            "No Windows, instale com: winget install Gyan.FFmpeg"
        )


def ffmpeg_available() -> bool:
    return all(shutil.which(b) for b in ("ffmpeg", "ffprobe"))


def run_cmd(cmd: list[str], cwd: Path | None = None, timeout: int = 1800) -> subprocess.CompletedProcess[str]:
    """Executa comando sem shell (evita injeção) e retorna erro legível e sem segredos."""
    try:
        result = subprocess.run(
            cmd,
            cwd=str(cwd) if cwd else None,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=_CREATE_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as exc:
        raise FFmpegError(f"Tempo limite excedido executando {cmd[0]}") from exc
    if result.returncode != 0:
        raise FFmpegError(
            redact(f"Falha ao executar {cmd[0]} (código {result.returncode}).\n\n{result.stderr[-1500:]}")
        )
    return result


def get_media_duration(media_path: Path) -> float:
    res = run_cmd(
        [
            "ffprobe", "-v", "error", "-show_entries", "format=duration",
            "-of", "default=noprint_wrappers=1:nokey=1", str(media_path),
        ]
    )
    try:
        return max(0.5, float(res.stdout.strip()))
    except ValueError as exc:
        raise FFmpegError(f"Não foi possível ler a duração de {media_path.name}") from exc
