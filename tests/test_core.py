"""Testes unitários das partes puras (sem rede/FFmpeg). Rode: python -m pytest -q"""

from pathlib import Path

import pytest

from forgebrain.media_sources import StockMediaClient
from forgebrain.news_gemini import _split_long_scenes
from forgebrain.pipeline import normalize_episode, validate_episode
from forgebrain.security import mask_secret, redact, register_secret, safe_resolve, sanitize_slug
from forgebrain.subtitles import SceneTiming, build_srt, format_srt_time
from forgebrain.visuals import create_intro_card, make_watermark


def test_sanitize_slug():
    assert sanitize_slug("OpenAI & NSA: Alerta!") == "openai_nsa_alerta"
    assert sanitize_slug("../../etc") == "etc"
    assert sanitize_slug("") == "episodio"


def test_safe_resolve_blocks_traversal(tmp_path: Path):
    (tmp_path / "ok.png").write_bytes(b"x")
    assert safe_resolve(tmp_path, "ok.png") == (tmp_path / "ok.png").resolve()
    with pytest.raises(PermissionError):
        safe_resolve(tmp_path, "../fora.png")


def test_redact_secret_and_url_key():
    register_secret("SUPERSECRETKEY123456")
    text = redact("erro com SUPERSECRETKEY123456 em https://x.com/api?key=abc123&q=1")
    assert "SUPERSECRETKEY123456" not in text
    assert "key=***" in text
    assert mask_secret("SUPERSECRETKEY123456").startswith("SUPE")


def test_srt_time():
    assert format_srt_time(3661.5) == "01:01:01,500"


def test_srt_word_timing(tmp_path: Path):
    t = SceneTiming("ola mundo teste", 10.0, 12.0, [(0.0, 0.4, "ola"), (0.5, 0.9, "mundo"), (1.0, 1.5, "teste")])
    out = build_srt([t], tmp_path / "a.srt", max_words_per_cue=2).read_text(encoding="utf-8")
    assert "00:00:10,000 --> 00:00:11,000" in out
    assert "ola mundo" in out and "teste" in out


def test_validate_episode():
    assert validate_episode({"title": "", "scenes": []})
    ep = {"title": "T", "scenes": [{"id": "a b", "narration": "oi", "accent_color": "red"}]}
    assert validate_episode(ep) == []
    norm = normalize_episode(ep)
    assert norm["scenes"][0]["id"] == "a_b"
    assert norm["scenes"][0]["accent_color"] == "#F59E0B"


def test_sort_fresh_avoids_recent(tmp_path: Path):
    client = StockMediaClient(None, None, tmp_path, tmp_path)
    client.recent_ids = ["pixabay_v_1", "pixabay_v_2"]
    items = [{"id": 1}, {"id": 2}, {"id": 3}, {"id": 4}]
    ordered = client._sort_fresh(items, lambda h: f"pixabay_v_{h['id']}")
    assert [x["id"] for x in ordered[:2]] == [3, 4]


def test_create_intro_card(tmp_path: Path):
    out = create_intro_card(tmp_path / "intro.png", 1280, 720)
    assert out.exists() and out.stat().st_size > 1000
    wm = make_watermark(tmp_path / "wm.png", 1280, 720)
    assert wm is not None and wm.exists()


def test_split_long_scenes_caps_30s():
    long_text = " ".join(["palavra"] * 150)
    res = _split_long_scenes([{"id": "c1", "narration": long_text}], max_words=72)
    assert len(res) == 3
    assert all(len(s["narration"].split()) <= 72 for s in res)
