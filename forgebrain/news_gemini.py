"""Descoberta de tendências das últimas 24h e geração de roteiro JSON via Gemini."""

from __future__ import annotations

import json
import math
import re
import xml.etree.ElementTree as ET
from datetime import datetime
from typing import Any
from urllib.parse import quote_plus

import requests

from .ai_images import GEMINI_ENDPOINT, GeminiImageError
from .media_sources import build_session
from .pipeline import normalize_episode, validate_episode
from .security import redact, sanitize_slug

GEMINI_TEXT_MODELS = (
    "gemini-3.5-flash-lite",
    "gemini-3.8-flash",
    "gemini-3.5-flash",
)


def _extract_json_block(text: str) -> Any:
    """Extrai o primeiro objeto ou lista JSON válido da resposta do modelo."""
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)```", cleaned, re.IGNORECASE)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    match = re.search(r"(\{[\s\S]*\}|\[[\s\S]*\])", cleaned)
    if match:
        try:
            return json.loads(match.group(1))
        except ValueError:
            pass
    raise GeminiImageError("A resposta do Gemini não trouxe um JSON válido. Tente novamente.")


def _call_gemini_text(
    api_key: str,
    model: str,
    prompt: str,
    use_search: bool = False,
    json_mode: bool = False,
    timeout: int = 90,
) -> str:
    body: dict[str, Any] = {
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {"temperature": 0.4 if use_search else 0.6},
    }
    if use_search:
        body["tools"] = [{"google_search": {}}]
    if json_mode:
        body["generationConfig"]["responseMimeType"] = "application/json"

    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    session = build_session(retry_statuses=(500, 502, 503, 504))
    try:
        resp = session.post(
            GEMINI_ENDPOINT.format(model=model), json=body, headers=headers, timeout=timeout
        )
    except requests.RequestException as exc:
        raise GeminiImageError(redact(f"Erro de conexão com Gemini: {exc}")) from exc

    if resp.status_code != 200:
        try:
            msg = resp.json().get("error", {}).get("message", "")
        except ValueError:
            msg = resp.text[:300]
        raise GeminiImageError(redact(f"Gemini HTTP {resp.status_code}: {msg[:400]}") + (
            " — Cota esgotada ou faturamento não ativado no Google AI Studio para este modelo."
            if resp.status_code == 429 else ""
        ))

    data = resp.json()
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()
    if not text:
        raise GeminiImageError("Gemini retornou resposta vazia.")
    return text


def _fetch_google_news_rss(niche: str, limit: int = 20) -> list[dict[str, str]]:
    """Busca manchetes reais das últimas 24h no Google News RSS (gratuito, sem cota de API)."""
    terms = " ".join(w.strip(",;") for w in niche.split() if len(w.strip(",;")) > 2)[:120]
    url = f"https://news.google.com/rss/search?q={quote_plus(terms + ' when:1d')}&hl=pt-BR&gl=BR&ceid=BR:pt-419"
    session = build_session()
    try:
        resp = session.get(url, timeout=15)
        resp.raise_for_status()
        root = ET.fromstring(resp.text)
    except (requests.RequestException, ET.ParseError):
        return []
    out: list[dict[str, str]] = []
    for item in root.findall(".//item")[:limit]:
        title = (item.findtext("title") or "").strip()
        pub = (item.findtext("pubDate") or "").strip()
        source = (item.findtext("source") or "").strip()
        if title:
            out.append({"title": title, "source": source, "pubDate": pub})
    return out


def fetch_trends_24h(
    api_key: str,
    niche: str = "Inteligência Artificial, Tecnologia, Cibersegurança e Ciência",
    model: str = "gemini-3.5-flash-lite",
    count: int = 6,
) -> list[dict[str, str]]:
    """Busca notícias reais das últimas 24h (Google News RSS) e usa Gemini para selecionar e estruturar."""
    today = datetime.now().strftime("%d/%m/%Y %H:%M")
    headlines = _fetch_google_news_rss(niche, limit=20)
    if headlines:
        feed_txt = "\n".join(
            f"- {h['title']} | Fonte: {h['source'] or 'Google News'} | Data: {h['pubDate']}"
            for h in headlines
        )
        prompt = (
            f"Data e hora atual: {today}.\n"
            f"Abaixo estão notícias REAIS das últimas 24 horas sobre '{niche}':\n\n{feed_txt}\n\n"
            f"Selecione as {count} notícias com maior potencial de retenção para o canal ForgeBrain BR "
            f"(Inteligência Artificial, Tecnologia e Cibersegurança).\n"
            f"Responda EXCLUSIVAMENTE com um array JSON válido, cada item contendo:\n"
            f'- "title": título jornalístico direto em português (máx 90 caracteres)\n'
            f'- "summary": resumo objetivo do fato em 2 frases em português\n'
            f'- "source": veículo/fonte e data\n'
            f'- "why_trending": por que isso importa para o público agora\n'
            f'- "suggested_angle": ângulo de vídeo sugerido para o canal ForgeBrain BR'
        )
        raw = _call_gemini_text(api_key, model, prompt, use_search=False, json_mode=True)
    else:
        prompt = (
            f"Data e hora atual: {today}. Liste {count} tendências atuais relevantes sobre '{niche}' "
            f"em array JSON com chaves: title, summary, source, why_trending, suggested_angle."
        )
        raw = _call_gemini_text(api_key, model, prompt, use_search=False, json_mode=True)
    parsed = _extract_json_block(raw)
    if not isinstance(parsed, list):
        raise GeminiImageError("Formato inesperado ao listar tendências.")
    out: list[dict[str, str]] = []
    for i, item in enumerate(parsed[:count], 1):
        if not isinstance(item, dict):
            continue
        out.append(
            {
                "id": str(i),
                "title": str(item.get("title", "")).strip(),
                "summary": str(item.get("summary", "")).strip(),
                "source": str(item.get("source", "")).strip(),
                "why_trending": str(item.get("why_trending", "")).strip(),
                "suggested_angle": str(item.get("suggested_angle", "")).strip(),
            }
        )
    if not out:
        raise GeminiImageError("Nenhuma tendência encontrada para este tema.")
    return out


def _split_long_scenes(scenes: list[dict[str, Any]], max_words: int = 72) -> list[dict[str, Any]]:
    """Garante que nenhuma cena ultrapasse ~30 segundos de narração (~72 palavras a 150 ppm)."""
    out: list[dict[str, Any]] = []
    for sc in scenes:
        words = (sc.get("narration") or "").split()
        if len(words) <= max_words:
            out.append(sc)
            continue
        parts = math.ceil(len(words) / max_words)
        chunk_size = math.ceil(len(words) / parts)
        for p in range(parts):
            clone = dict(sc)
            clone["id"] = sc["id"] if p == 0 else f"{sc['id']}_p{p + 1}"
            clone["narration"] = " ".join(words[p * chunk_size : (p + 1) * chunk_size])
            out.append(clone)
    return out


def generate_episode_json(
    api_key: str,
    topic: dict[str, str],
    target_minutes: float = 4.0,
    short_seconds: int = 45,
    num_scenes: int | None = None,
    voice: str = "pt-BR-AntonioNeural",
    model: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """Gera um manifesto JSON completo no padrão ForgeBrain BR (máx. 30s por cena)."""
    total_seconds = max(30, int(round(target_minutes * 60)))
    # Cada cena tem no máximo ~25s (<= 30s) no modo automático
    scenes_count = num_scenes if (num_scenes and num_scenes >= 1) else max(2, math.ceil(total_seconds / 25))
    target_words = max(80, min(scenes_count * 70, int(round(target_minutes * 150))))
    words_per_scene = max(25, min(68, round(target_words / scenes_count)))
    short_words = max(45, int(round(short_seconds * 2.5)))

    prompt = (
        f"Você é roteirista sênior do canal brasileiro de tecnologia ForgeBrain BR "
        f"(Dados · Inteligência · Ação).\n"
        f"Crie um episódio completo em JSON baseado nesta notícia/tema:\n"
        f"- Título base: {topic.get('title', '')}\n"
        f"- Resumo: {topic.get('summary', '')}\n"
        f"- Fonte: {topic.get('source', '')}\n"
        f"- Ângulo: {topic.get('suggested_angle', '')}\n\n"
        f"REQUISITOS OBRIGATÓRIOS:\n"
        f"1. Crie EXATAMENTE {scenes_count} cenas em 'scenes' (duração alvo total: ~{target_minutes:.1f} min).\n"
        f"2. REGRA RÍGIDA DE RITMO: cada cena em 'scenes' e 'short_scenes' NUNCA pode passar de 30 segundos "
        f"(escreva cerca de {words_per_scene} palavras por cena, e no máximo 70 palavras por cena).\n"
        f"3. Para o YouTube Short 9:16: crie 3 cenas em 'short_scenes' (gancho, meio, cta) totalizando "
        f"~{short_words} palavras (~{short_seconds}s).\n"
        f"4. Cada cena DEVE ter: id (snake_case), title (curto), visual_note (PT-BR), "
        f"broll_query (3 a 5 palavras-chave em INGLÊS para busca no Pixabay/Pexels), "
        f"accent_color (hex como #EF4444, #F59E0B, #38BDF8, #A855F7 ou #22C55E), "
        f"image_prompt (descrição visual em inglês para geração opcional por IA, sem texto na imagem), "
        f"narration (texto falado natural em português do Brasil, sem marcações de cena).\n"
        f"5. A última cena de 'scenes' e 'short_scenes' deve convidar o público a seguir/inscrever-se "
        f"no canal ForgeBrain BR.\n"
        f"6. Responda APENAS com um objeto JSON seguindo exatamente estas chaves:\n"
        f"slug, title, description, tags (lista de strings), voice (\"{voice}\"), "
        f"speech_rate (\"+4%\"), short_speech_rate (\"+8%\"), background_music (\"\"), "
        f"scenes (lista), short_scenes (lista)."
    )
    raw = _call_gemini_text(api_key, model, prompt, use_search=False, json_mode=True, timeout=120)
    data = _extract_json_block(raw)
    if not isinstance(data, dict):
        raise GeminiImageError("O roteiro gerado não é um objeto JSON.")
    data["slug"] = sanitize_slug(data.get("slug") or data.get("title", "episodio_ia"))
    data.setdefault("voice", voice)
    data.setdefault("speech_rate", "+4%")
    data.setdefault("short_speech_rate", "+8%")
    data["background_music"] = ""  # IA não deve inventar caminho de arquivo local
    data["scenes"] = _split_long_scenes(data.get("scenes") or [], max_words=72)
    data["short_scenes"] = _split_long_scenes(data.get("short_scenes") or [], max_words=72)
    data = normalize_episode(data)
    errors = validate_episode(data)
    if errors:
        raise GeminiImageError("Roteiro gerado falhou na validação: " + "; ".join(errors))
    return data
