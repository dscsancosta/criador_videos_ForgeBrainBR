"""Geração de legendas .srt sincronizadas (por palavra quando disponível)."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class SceneTiming:
    narration: str
    start: float
    end: float
    words: list[tuple[float, float, str]] = field(default_factory=list)  # relativos à cena


def format_srt_time(seconds: float) -> str:
    ms_total = max(0, int(round(seconds * 1000)))
    hours, rem = divmod(ms_total, 3_600_000)
    minutes, rem = divmod(rem, 60_000)
    secs, ms = divmod(rem, 1_000)
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{ms:03d}"


def split_caption_chunks(text: str, max_words: int = 8) -> list[str]:
    words = text.split()
    return [" ".join(words[i : i + max_words]) for i in range(0, len(words), max_words)]


def _norm(token: str) -> str:
    return "".join(ch for ch in token.lower() if ch.isalnum())


def align_words(narration: str, words: list[tuple[float, float, str]]) -> list[tuple[float, float, str]] | None:
    """Reaplica a pontuação original do roteiro sobre os tempos por palavra do TTS."""
    out: list[tuple[float, float, str]] = []
    j = 0
    for tok in narration.split():
        n = _norm(tok)
        if not n:  # pontuação solta (ex.: "—") gruda na palavra anterior
            if out:
                out[-1] = (out[-1][0], out[-1][1], f"{out[-1][2]} {tok}")
            continue
        if j >= len(words):
            return None
        start, end = words[j][0], words[j][1]
        acc = _norm(words[j][2])
        j += 1
        while acc != n and j < len(words) and len(acc) < len(n) and n.startswith(acc):
            acc += _norm(words[j][2])
            end = words[j][1]
            j += 1
        out.append((start, end, tok))
    return out or None


def _cues_from_words(t: SceneTiming, max_words: int) -> list[tuple[float, float, str]]:
    aligned = align_words(t.narration, t.words)
    if aligned is None:
        return _cues_proportional(t, max_words)
    cues = []
    for i in range(0, len(aligned), max_words):
        group = aligned[i : i + max_words]
        start = t.start + group[0][0]
        end = t.start + group[-1][1]
        cues.append((start, min(end, t.end), " ".join(w[2] for w in group)))
    # Estende cada cue até o início do próximo para evitar "piscar"
    for i in range(len(cues) - 1):
        cues[i] = (cues[i][0], cues[i + 1][0], cues[i][2])
    if cues:
        cues[-1] = (cues[-1][0], t.end, cues[-1][2])
    return cues


def _cues_proportional(t: SceneTiming, max_words: int) -> list[tuple[float, float, str]]:
    chunks = split_caption_chunks(t.narration, max_words)
    if not chunks:
        return []
    total_chars = sum(len(c) for c in chunks)
    duration = max(0.5, t.end - t.start)
    cursor = t.start
    cues = []
    for i, chunk in enumerate(chunks):
        end = t.end if i == len(chunks) - 1 else min(t.end, cursor + duration * len(chunk) / total_chars)
        cues.append((cursor, end, chunk))
        cursor = end
    return cues


def build_srt(timings: list[SceneTiming], out_srt: Path, max_words_per_cue: int = 8) -> Path:
    lines: list[str] = []
    idx = 1
    for t in timings:
        cues = _cues_from_words(t, max_words_per_cue) if t.words else _cues_proportional(t, max_words_per_cue)
        for start, end, text in cues:
            lines += [str(idx), f"{format_srt_time(start)} --> {format_srt_time(end)}", text, ""]
            idx += 1
    out_srt.write_text("\n".join(lines), encoding="utf-8")
    return out_srt
