"""ForgeBrain BR Studio — interface Streamlit.

Execute:  streamlit run app.py
"""

from __future__ import annotations

import io
import json
import os
import time
import uuid
from copy import deepcopy
from pathlib import Path

import streamlit as st
from PIL import Image

from forgebrain import APP_NAME, CHANNEL_URL, __version__
from forgebrain.ai_images import GEMINI_MODELS, GeminiImageClient, GeminiImageError, test_gemini_key
from forgebrain.config import (
    AI_CACHE_DIR, BROLL_CACHE_DIR, EPISODES_DIR, FAVICON_PATH, IMAGE_CACHE_DIR, LOGO_PATH, OUTPUT_DIR,
    PROJECT_ROOT, ApiKeys, BuildOptions,
)
from forgebrain.ffmpeg_utils import ffmpeg_available
from forgebrain.media_sources import StockMediaClient, test_pexels_key, test_pixabay_key
from forgebrain.news_gemini import GEMINI_TEXT_MODELS, fetch_trends_24h, generate_episode_json
from forgebrain.pipeline import VISUAL_SOURCES, EpisodeBuilder, normalize_episode, validate_episode
from forgebrain.security import looks_like_api_key, mask_secret, redact, register_secret, sanitize_id, sanitize_slug
from forgebrain.tts import VOICES_PT_BR, list_portuguese_voices, preview_voice
from forgebrain.visuals import make_circle_logo

MAX_JSON_BYTES = 1 * 1024 * 1024
MAX_IMAGE_BYTES = 15 * 1024 * 1024
MAX_AUDIO_BYTES = 40 * 1024 * 1024
UPLOAD_DIR = PROJECT_ROOT / "media" / "uploads"

LOGO = make_circle_logo()

st.set_page_config(
    page_title=APP_NAME,
    page_icon=str(FAVICON_PATH) if FAVICON_PATH.exists() else "🎬",
    layout="wide",
    initial_sidebar_state="expanded",
    menu_items={"About": f"{APP_NAME} v{__version__} — {CHANNEL_URL}"},
)

# --------------------------------------------------------------------------- estilo
# CSS estático (nenhum dado do usuário é interpolado aqui).
st.markdown(
    """
<style>
:root { --fb-accent: #F59E0B; --fb-bg2: #111A2E; --fb-line: #1F2A44; }
.block-container { padding-top: 1.6rem; max-width: 1400px; }
.fb-hero { display:flex; align-items:center; gap:1.1rem; padding:1.1rem 1.4rem; border-radius:18px;
  background: linear-gradient(120deg, #0B1120 0%, #111A2E 55%, #1b1406 100%);
  border:1px solid var(--fb-line); margin-bottom: 1rem; }
.fb-hero h1 { font-size: 1.9rem; margin:0; letter-spacing: .5px; }
.fb-hero h1 span { color: var(--fb-accent); }
.fb-hero p { margin: .2rem 0 0 0; color:#94A3B8; }
.fb-pill { display:inline-block; padding:.15rem .6rem; border-radius:999px; font-size:.75rem;
  border:1px solid var(--fb-line); background:#0F172A; color:#CBD5E1; margin-right:.35rem; }
.fb-ok { color:#22C55E; } .fb-warn { color:#F59E0B; } .fb-err { color:#EF4444; }
div[data-testid="stMetric"] { background: var(--fb-bg2); border:1px solid var(--fb-line);
  border-radius: 14px; padding: .7rem 1rem; }
div[data-testid="stExpander"] { border-radius: 14px; }
.stTabs [data-baseweb="tab-list"] { gap: .4rem; }
.stTabs [data-baseweb="tab"] { background: var(--fb-bg2); border-radius: 10px 10px 0 0; padding: .4rem 1rem; }
footer { visibility: hidden; }
</style>
""",
    unsafe_allow_html=True,
)


# --------------------------------------------------------------------------- estado
def _uid() -> str:
    return uuid.uuid4().hex[:10]


def blank_scene(i: int, short: bool = False) -> dict:
    return {"_uid": _uid(), "id": f"{'short_' if short else ''}cena_{i:02d}", "title": "", "narration": "",
            "broll_query": "", "visual_note": "", "image_prompt": "", "visual_source": "",
            "accent_color": "#F59E0B", "image_path": ""}


def blank_episode() -> dict:
    return {"slug": "novo_episodio", "title": "Novo episódio ForgeBrain BR", "description": "", "tags": [],
            "voice": "pt-BR-AntonioNeural", "speech_rate": "+4%", "short_speech_rate": "+8%",
            "background_music": "", "scenes": [blank_scene(1)], "short_scenes": [blank_scene(1, True)]}


def attach_uids(ep: dict) -> dict:
    ep = deepcopy(ep)
    for key in ("scenes", "short_scenes"):
        ep[key] = [{**sc, "_uid": _uid()} for sc in ep.get(key) or []]
    return ep


def export_episode(ep: dict) -> dict:
    """Remove campos internos e vazios antes de salvar/baixar."""
    out = {k: v for k, v in ep.items() if not k.startswith("_")}
    for key in ("scenes", "short_scenes"):
        out[key] = [{k: v for k, v in sc.items() if not k.startswith("_") and v not in ("", None)}
                    for sc in ep.get(key) or []]
    return out


def list_episode_files() -> list[Path]:
    EPISODES_DIR.mkdir(exist_ok=True)
    return sorted(EPISODES_DIR.glob("*.json"))


if "episode" not in st.session_state:
    files = list_episode_files()
    st.session_state.episode = (
        attach_uids(json.loads(files[0].read_text(encoding="utf-8"))) if files else blank_episode()
    )
    st.session_state.episode_file = files[0].name if files else ""
st.session_state.setdefault("ui_keys", {"pixabay": "", "pexels": "", "gemini": ""})
st.session_state.setdefault("last_result", None)
st.session_state.setdefault("search_results", {})
st.session_state.setdefault("ai_previews", {})
st.session_state.setdefault("trends_24h", [])

ep: dict = st.session_state.episode


@st.cache_data(show_spinner=False, ttl=3600)
def cached_voices() -> list[str]:
    return list_portuguese_voices()


def current_keys() -> ApiKeys:
    env = ApiKeys.from_env()
    ui = st.session_state.ui_keys
    return env.merged(ApiKeys(pixabay=ui["pixabay"] or None, pexels=ui["pexels"] or None,
                              gemini=ui["gemini"] or None))


# --------------------------------------------------------------------------- cabeçalho
hero_logo, hero_text = st.columns([2, 10], vertical_alignment="center")
with hero_logo:
    thumb = LOGO_PATH if LOGO_PATH.exists() else LOGO
    if thumb:
        st.image(str(thumb), width=110)
    st.link_button("🔔 Seguir o Canal", CHANNEL_URL, use_container_width=True)
with hero_text:
    st.markdown(
        f"""<div class="fb-hero"><div><h1>FORGEBRAIN <span>BR</span> · STUDIO</h1>
<p>Dados · Inteligência · Ação — Narração neural + mídia automática → 16:9 e Shorts 9:16</p>
<span class="fb-pill">v{__version__}</span><span class="fb-pill">PT-BR</span></div></div>""",
        unsafe_allow_html=True,
    )
if LOGO:
    st.logo(str(LOGO), link=CHANNEL_URL, size="large")

# --------------------------------------------------------------------------- barra lateral
env_keys = ApiKeys.from_env()
with st.sidebar:
    st.subheader("🔐 Chaves de API")
    st.caption("As chaves digitadas aqui ficam **apenas na memória desta sessão** — nunca são salvas em disco "
               "nem exibidas em logs. Para uso permanente, configure o arquivo `.env`.")

    def key_input(label: str, field: str, env_value: str | None, help_url: str, tester) -> None:
        status = f"✅ .env/ambiente ({mask_secret(env_value)})" if env_value else "⚪ não configurada"
        val = st.text_input(f"{label} — {status}", type="password", key=f"key_{field}",
                            placeholder="Colar chave para esta sessão…", help=f"Obtenha em {help_url}")
        val = (val or "").strip()
        if val and not looks_like_api_key(val):
            st.error("Formato de chave inválido.")
            val = ""
        st.session_state.ui_keys[field] = val
        register_secret(val)
        active = val or env_value
        if active and st.button(f"Testar {label}", key=f"test_{field}", width="stretch"):
            with st.spinner("Testando…"):
                ok, msg = tester(active)
            (st.success if ok else st.error)(msg)

    key_input("Pixabay", "pixabay", env_keys.pixabay, "https://pixabay.com/api/docs/", test_pixabay_key)
    key_input("Pexels", "pexels", env_keys.pexels, "https://www.pexels.com/api/", test_pexels_key)
    key_input("Gemini", "gemini", env_keys.gemini, "https://aistudio.google.com/apikey", test_gemini_key)
    st.caption("💡 No **nível gratuito** do Gemini, a busca de tendências e criação de roteiro JSON (`gemini-3.5-flash-lite`) "
               "funciona normalmente; já a geração de imagens por IA pode exigir faturamento ativo (Pixabay/Pexels "
               "entram automaticamente como fallback gratuito).")

    st.divider()
    st.subheader("🎨 Mídia por cena")
    visual_source = st.selectbox("Fonte visual padrão", list(VISUAL_SOURCES), format_func=VISUAL_SOURCES.get,
                                 help="Cada cena pode sobrescrever. Se a fonte falhar, o app tenta as demais "
                                      "automaticamente até cair no cartão gráfico.")
    stock_provider = st.radio("Banco de mídia", ["auto", "pixabay", "pexels"], horizontal=True,
                              format_func={"auto": "Auto", "pixabay": "Pixabay", "pexels": "Pexels"}.get)
    model_choice = st.selectbox("Modelo Gemini (imagens)", [*GEMINI_MODELS, "Outro…"])
    gemini_model = (st.text_input("ID do modelo", value=GEMINI_MODELS[0]) if model_choice == "Outro…"
                    else model_choice)
    gemini_style = st.text_area("Estilo visual da IA", value=BuildOptions().gemini_style, height=90)

    st.divider()
    st.subheader("⚙️ Renderização")
    c1, c2 = st.columns(2)
    make_long = c1.toggle("Vídeo 16:9", value=True)
    make_short = c2.toggle("Short 9:16", value=True)
    burn_subs = c1.toggle("Legendas", value=True)
    watermark = c2.toggle("Logo no vídeo", value=True)
    intro_channel = st.toggle("Apresentar o canal no início", value=True,
                              help="Insere abertura oficial do ForgeBrain BR antes das cenas.")
    video_speed = st.slider("Velocidade dos vídeos (B-roll)", 0.50, 2.00, 1.00, 0.05, format="%.2fx",
                            help="Ajusta a velocidade de reprodução dos clipes baixados do Pixabay/Pexels.")
    quality = st.select_slider("Qualidade × velocidade", ["Rascunho", "Rápido", "Padrão", "Máxima"], value="Padrão")
    preset, crf = {"Rascunho": ("ultrafast", 28), "Rápido": ("veryfast", 23),
                   "Padrão": ("medium", 20), "Máxima": ("slow", 18)}[quality]
    demo_offline = st.toggle("Modo offline (teste sem APIs/TTS)", value=False)

    st.divider()
    ff_ok = ffmpeg_available()
    st.markdown(f"FFmpeg: {'<span class=fb-ok>● instalado</span>' if ff_ok else '<span class=fb-err>● ausente</span>'}",
                unsafe_allow_html=True)
    b_rst, b_stop = st.columns(2)
    if b_rst.button("🔄 Reiniciar", width="stretch", help="Limpa cache, resultados temporários e recarrega o episódio."):
        st.cache_data.clear()
        for k in ("search_results", "ai_previews", "trends_24h", "last_result"):
            st.session_state[k] = {} if k in ("search_results", "ai_previews") else ([] if k == "trends_24h" else None)
        fname = st.session_state.get("episode_file")
        if fname and (EPISODES_DIR / fname).exists():
            st.session_state.episode = attach_uids(json.loads((EPISODES_DIR / fname).read_text(encoding="utf-8")))
        st.rerun()
    if b_stop.button("🛑 Encerrar", width="stretch", help="Encerra o servidor Streamlit desta janela."):
        st.warning("Servidor encerrado. Você pode fechar esta aba do navegador.")
        import threading

        threading.Timer(0.4, lambda: os._exit(0)).start()
        st.stop()
    st.caption(f"{APP_NAME} v{__version__}")

options = BuildOptions(
    visual_source=visual_source, stock_provider=stock_provider, gemini_model=gemini_model.strip(),
    gemini_style=gemini_style.strip()[:600], burn_subtitles=burn_subs, make_long=make_long, make_short=make_short,
    watermark_logo=watermark, intro_channel=intro_channel, video_speed=video_speed, demo_offline=demo_offline,
    crf=crf, preset=preset,
)
keys = current_keys()

# --------------------------------------------------------------------------- métricas
m1, m2, m3, m4 = st.columns(4)
n_long = len(ep.get("scenes") or [])
n_short = len(ep.get("short_scenes") or [])
m1.metric("Total de cenas", f"{n_long + n_short}", delta=f"{n_long} (16:9) · {n_short} (Short)", delta_color="off")
words_long = sum(len((s.get("narration") or "").split()) for s in ep.get("scenes") or [])
sec_long = int(round(words_long / 2.6)) + (3 if intro_channel and n_long else 0)
m2.metric("Duração 16:9 est.", f"{sec_long // 60}m {sec_long % 60:02d}s")
words_short = sum(len((s.get("narration") or "").split()) for s in ep.get("short_scenes") or [])
sec_short = int(round(words_short / 2.7)) + (3 if intro_channel and n_short else 0)
m3.metric("Duração Short est.", f"{sec_short}s")
m4.metric("Fontes ativas", " · ".join(n for n, k in (("Pixabay", keys.pixabay), ("Pexels", keys.pexels),
                                                     ("Gemini", keys.gemini)) if k) or "Nenhuma")

tab_ai, tab_ep, tab_scenes, tab_search, tab_build, tab_lib = st.tabs(
    ["✨ Criar com IA (24h)", "📝 Episódio", "🎬 Cenas", "🖼️ Buscar imagens", "🚀 Gerar vídeo", "📁 Biblioteca"]
)

# --------------------------------------------------------------------------- aba criar com IA (24h)
with tab_ai:
    st.markdown("##### Criar novo episódio a partir de tendências das últimas 24 horas")
    if not keys.gemini:
        st.warning("Cole sua chave **Gemini** na barra lateral (ou no `.env`) para buscar tendências e gerar o JSON.")
    a1, a2, a3 = st.columns([3, 1, 1])
    niche = a1.text_input("Tema / nicho da busca",
                          value="Inteligência Artificial, Tecnologia, Cibersegurança e Ciência")
    text_model = a2.selectbox("Modelo Gemini", GEMINI_TEXT_MODELS)
    target_min = a3.slider("Duração 16:9 (min)", 1.0, 15.0, 4.0, 0.5)

    c_mode, c_num, c_short = st.columns([2, 1, 1])
    scene_mode = c_mode.radio("Quantidade de cenas (máx. 30s por cena)",
                              ["Automático pelo tempo", "Manual"], horizontal=True)
    manual_scenes = (
        int(c_num.number_input("Nº de cenas 16:9", min_value=2, max_value=40,
                               value=max(2, int(-(-target_min * 60 // 25)))))
        if scene_mode == "Manual" else None
    )
    if scene_mode == "Automático pelo tempo":
        c_num.caption(f"≈ {max(2, int(-(-target_min * 60 // 25)))} cenas (~25s cada)")
    elif manual_scenes and manual_scenes * 30 < target_min * 60:
        c_num.caption(f"⚠️ Máx. ~{manual_scenes * 30 / 60:.1f} min (≤30s/cena)")
    short_sec = c_short.slider("Short (seg)", 30, 60, 45, 5)

    if st.button("🔍 Buscar tendências das últimas 24h", type="primary", disabled=not keys.gemini,
                 use_container_width=True):
        try:
            with st.spinner("Pesquisando notícias e tendências das últimas 24 horas…"):
                st.session_state.trends_24h = fetch_trends_24h(keys.gemini, niche=niche, model=text_model)
        except GeminiImageError as exc:
            st.error(str(exc))

    trends = st.session_state.trends_24h
    chosen_topic: dict[str, str] | None = None
    if trends:
        st.markdown("##### Escolha uma tendência para transformar em episódio:")
        idx_pick = st.radio(
            "Tendências encontradas",
            range(len(trends)),
            format_func=lambda k: f"{trends[k]['title']} ({trends[k]['source']})",
            label_visibility="collapsed",
        )
        chosen_topic = trends[idx_pick]
        st.info(f"**Resumo:** {chosen_topic['summary']}\n\n"
                f"**Por que agora:** {chosen_topic['why_trending']}\n\n"
                f"**Ângulo sugerido:** {chosen_topic['suggested_angle']}")

    with st.expander("Ou informe um tema manual para a IA roteirizar", expanded=not bool(trends)):
        manual_title = st.text_input("Assunto / notícia personalizada", key="manual_ai_topic")
        manual_notes = st.text_area("Contexto adicional (opcional)", key="manual_ai_notes", height=80)
        if manual_title.strip():
            chosen_topic = {"title": manual_title.strip(), "summary": manual_notes.strip(),
                            "source": "Tema manual", "suggested_angle": "Análise prática ForgeBrain BR"}

    if st.button("🤖 Gerar JSON no padrão ForgeBrain e carregar", disabled=not (keys.gemini and chosen_topic),
                 use_container_width=True):
        try:
            with st.spinner(f"Gerando roteiro para ~{target_min:.1f} min com {text_model}…"):
                new_ep = generate_episode_json(
                    keys.gemini, chosen_topic, target_minutes=target_min,
                    short_seconds=short_sec, num_scenes=manual_scenes,
                    voice=ep.get("voice", VOICES_PT_BR[0]), model=text_model,
                )
            EPISODES_DIR.mkdir(exist_ok=True)
            fname = f"{new_ep['slug']}.json"
            (EPISODES_DIR / fname).write_text(
                json.dumps(new_ep, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
            )
            st.session_state.episode = attach_uids(new_ep)
            st.session_state.episode_file = fname
            st.success(f"Episódio criado e salvo em `episodes/{fname}`! Já carregado nas abas Episódio, Cenas e Gerar vídeo.")
            st.rerun()
        except GeminiImageError as exc:
            st.error(str(exc))

# --------------------------------------------------------------------------- aba episódio
with tab_ep:
    left, right = st.columns([2, 1])
    with right:
        st.markdown("##### Abrir / importar")
        files = list_episode_files()
        names = [f.name for f in files]
        if names:
            pick = st.selectbox("Episódios salvos", names,
                                index=names.index(st.session_state.episode_file)
                                if st.session_state.episode_file in names else 0)
            if st.button("📂 Abrir episódio", width="stretch"):
                st.session_state.episode = attach_uids(json.loads((EPISODES_DIR / pick).read_text(encoding="utf-8")))
                st.session_state.episode_file = pick
                st.rerun()
        up = st.file_uploader("Importar JSON", type=["json"], key="json_up")
        if up is not None and st.button("⬆️ Carregar JSON importado", width="stretch"):
            raw = up.getvalue()
            if len(raw) > MAX_JSON_BYTES:
                st.error("Arquivo JSON muito grande (máx. 1 MB).")
            else:
                try:
                    data = json.loads(raw.decode("utf-8"))
                    errs = validate_episode(data)
                    if errs:
                        st.error("Manifesto inválido:\n\n- " + "\n- ".join(errs))
                    else:
                        st.session_state.episode = attach_uids(normalize_episode(data))
                        st.session_state.episode_file = ""
                        st.rerun()
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    st.error(f"JSON inválido: {exc}")
        if st.button("✨ Novo episódio em branco", width="stretch"):
            st.session_state.episode = blank_episode()
            st.session_state.episode_file = ""
            st.rerun()

    with left:
        st.markdown("##### Metadados")
        ep["title"] = st.text_input("Título do vídeo", value=ep.get("title", ""), max_chars=100)
        ep["slug"] = sanitize_slug(st.text_input("Slug (nome dos arquivos)",
                                                 value=ep.get("slug") or sanitize_slug(ep["title"])))
        ep["description"] = st.text_area("Descrição para o YouTube", value=ep.get("description", ""),
                                         height=110, max_chars=4500)
        tags = st.text_input("Tags (separadas por vírgula)", value=", ".join(ep.get("tags") or []))
        ep["tags"] = [t.strip() for t in tags.split(",") if t.strip()][:30]

        st.markdown("##### Narração")
        voices = cached_voices()
        cur_voice = ep.get("voice", VOICES_PT_BR[0])
        if cur_voice not in voices:
            voices = [cur_voice, *voices]
        v1, v2, v3 = st.columns([2, 1, 1])
        ep["voice"] = v1.selectbox("Voz neural", voices, index=voices.index(cur_voice))
        rate_long = v2.slider("Velocidade 16:9", -20, 30, int(str(ep.get("speech_rate", "+4%")).strip("%+") or 0))
        rate_short = v3.slider("Velocidade Short", -20, 30,
                               int(str(ep.get("short_speech_rate", "+8%")).strip("%+") or 0))
        ep["speech_rate"] = f"{rate_long:+d}%"
        ep["short_speech_rate"] = f"{rate_short:+d}%"
        if st.button("🔊 Ouvir amostra da voz"):
            sample = (ep.get("scenes") or [{}])[0].get("narration") or "Olá, este é o ForgeBrain BR."
            try:
                tmp = OUTPUT_DIR / "_preview_voice.mp3"
                OUTPUT_DIR.mkdir(exist_ok=True)
                with st.spinner("Gerando amostra…"):
                    preview_voice(sample[:280], ep["voice"], ep["speech_rate"], tmp)
                st.audio(tmp.read_bytes(), format="audio/mp3")
            except Exception as exc:  # noqa: BLE001
                st.error(redact(f"Falha ao gerar amostra: {exc}"))

        st.markdown("##### Trilha sonora (opcional)")
        music = st.file_uploader("Música de fundo (MP3/WAV/M4A, volume 10%)", type=["mp3", "wav", "m4a"])
        if music is not None:
            if music.size > MAX_AUDIO_BYTES:
                st.error("Arquivo de áudio muito grande (máx. 40 MB).")
            else:
                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                safe_name = f"music_{sanitize_id(Path(music.name).stem, 'trilha')}{Path(music.name).suffix.lower()}"
                (UPLOAD_DIR / safe_name).write_bytes(music.getvalue())
                ep["background_music"] = (UPLOAD_DIR / safe_name).relative_to(PROJECT_ROOT).as_posix()
        if ep.get("background_music"):
            cm1, cm2 = st.columns([4, 1])
            cm1.caption(f"🎵 {ep['background_music']}")
            if cm2.button("Remover", key="rm_music"):
                ep["background_music"] = ""
                st.rerun()

    st.divider()
    s1, s2 = st.columns(2)
    if s1.button("💾 Salvar episódio em /episodes", type="primary", width="stretch"):
        errs = validate_episode(export_episode(ep))
        if errs:
            st.error("Corrija antes de salvar:\n\n- " + "\n- ".join(errs))
        else:
            fname = f"{sanitize_slug(ep['slug'])}.json"
            (EPISODES_DIR / fname).write_text(json.dumps(export_episode(ep), ensure_ascii=False, indent=2) + "\n",
                                              encoding="utf-8")
            st.session_state.episode_file = fname
            st.success(f"Salvo em episodes/{fname}")
    s2.download_button("⬇️ Baixar JSON", data=json.dumps(export_episode(ep), ensure_ascii=False, indent=2),
                       file_name=f"{ep['slug']}.json", mime="application/json", width="stretch")


# --------------------------------------------------------------------------- aba cenas
def ai_preview(scene: dict, vertical: bool) -> None:
    if not keys.gemini:
        st.warning("Cole uma chave Gemini na barra lateral para gerar imagens por IA.")
        return
    client = GeminiImageClient(keys.gemini, options.gemini_model, AI_CACHE_DIR, log=lambda m: None)
    try:
        with st.spinner("Gerando imagem com Gemini…"):
            res = client.scene_image(scene, options.gemini_style, 1080 if vertical else 1920,
                                     1920 if vertical else 1080)
        st.session_state.ai_previews[scene["_uid"]] = str(res.path)
    except GeminiImageError as exc:
        st.error(str(exc))


def scene_editor(list_key: str, short: bool) -> None:
    scenes: list[dict] = ep.setdefault(list_key, [])
    for i, sc in enumerate(scenes):
        sc.setdefault("_uid", _uid())
        u = sc["_uid"]
        label = f"{i + 1:02d} · {sc.get('title') or sc.get('id')}"
        src_tag = f" · 🖼️ {sc.get('image_source', 'imagem fixa')}" if sc.get("image_path") else ""
        with st.expander(label + src_tag, expanded=False):
            a, b = st.columns([3, 2])
            with a:
                sc["title"] = st.text_input("Título da cena", value=sc.get("title", ""), key=f"{u}_title",
                                            max_chars=120)
                sc["narration"] = st.text_area("Narração", value=sc.get("narration", ""), key=f"{u}_narr",
                                               height=150, max_chars=3000)
                w_count = len(sc["narration"].split())
                est_s = w_count / 2.6
                limit_note = " · ⚠️ acima de 30s" if est_s > 30 else ""
                st.caption(f"{w_count} palavras · ~{est_s:.0f}s{limit_note}")
            with b:
                sc["id"] = sanitize_id(st.text_input("ID", value=sc.get("id", ""), key=f"{u}_id"), f"cena_{i + 1:02d}")
                sc["broll_query"] = st.text_input("Busca de mídia (inglês funciona melhor)",
                                                  value=sc.get("broll_query", ""), key=f"{u}_q")
                sc["visual_note"] = st.text_input("Nota visual / subtítulo do cartão",
                                                  value=sc.get("visual_note", ""), key=f"{u}_note")
                opts = ["", *VISUAL_SOURCES]
                cur = sc.get("visual_source", "") if sc.get("visual_source", "") in opts else ""
                sc["visual_source"] = st.selectbox(
                    "Fonte visual desta cena", opts, index=opts.index(cur), key=f"{u}_vs",
                    format_func=lambda x: "↳ usar padrão da barra lateral" if not x else VISUAL_SOURCES[x])
                sc["accent_color"] = st.color_picker("Cor de destaque", value=sc.get("accent_color", "#F59E0B"),
                                                     key=f"{u}_color")
            sc["image_prompt"] = st.text_input("Prompt de IA personalizado (opcional — senão é montado da cena)",
                                               value=sc.get("image_prompt", ""), key=f"{u}_prompt", max_chars=800)

            c1, c2, c3, c4 = st.columns(4)
            if c1.button("✨ Gerar imagem IA", key=f"{u}_ai", width="stretch"):
                ai_preview(sc, short)
            img_up = c2.file_uploader("Imagem própria", type=["png", "jpg", "jpeg", "webp"], key=f"{u}_up",
                                      label_visibility="collapsed")
            if img_up is not None and c2.button("Usar imagem enviada", key=f"{u}_useup", width="stretch"):
                if img_up.size > MAX_IMAGE_BYTES:
                    st.error("Imagem muito grande (máx. 15 MB).")
                else:
                    try:
                        im = Image.open(io.BytesIO(img_up.getvalue()))
                        im.verify()  # valida que é realmente uma imagem
                        im = Image.open(io.BytesIO(img_up.getvalue())).convert("RGB")
                        UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                        dest = UPLOAD_DIR / f"{sanitize_slug(ep['slug'])}_{sc['id']}_{u}.jpg"
                        im.save(dest, quality=92)  # re-encode remove metadados/payloads
                        sc["image_path"] = dest.relative_to(PROJECT_ROOT).as_posix()
                        sc["image_source"] = "upload"
                        sc.pop("credit", None)
                        st.rerun()
                    except Exception:  # noqa: BLE001
                        st.error("Arquivo de imagem inválido.")
            if sc.get("image_path") and c3.button("🗑️ Remover imagem fixa", key=f"{u}_clr", width="stretch"):
                for k in ("image_path", "image_source", "credit"):
                    sc.pop(k, None)
                st.rerun()
            if c4.button("❌ Excluir cena", key=f"{u}_del", width="stretch"):
                scenes.pop(i)
                st.rerun()

            pv = st.session_state.ai_previews.get(u)
            if pv and Path(pv).exists():
                p1, p2 = st.columns([3, 1])
                p1.image(pv, caption="Pré-visualização Gemini", width="stretch")
                if p2.button("✅ Usar nesta cena", key=f"{u}_useai", width="stretch"):
                    sc["image_path"] = Path(pv).relative_to(PROJECT_ROOT).as_posix()
                    sc["image_source"] = "gemini"
                    sc["credit"] = f"- Imagem gerada por IA ({options.gemini_model}) — cena '{sc['id']}'"
                    st.session_state.ai_previews.pop(u, None)
                    st.rerun()
            elif sc.get("image_path"):
                path = PROJECT_ROOT / sc["image_path"]
                if path.exists():
                    st.image(str(path), caption=f"Imagem fixa: {sc['image_path']}", width=360)

            mv1, mv2, _ = st.columns([1, 1, 4])
            if i > 0 and mv1.button("⬆️ Subir", key=f"{u}_up_btn"):
                scenes[i - 1], scenes[i] = scenes[i], scenes[i - 1]
                st.rerun()
            if i < len(scenes) - 1 and mv2.button("⬇️ Descer", key=f"{u}_dn_btn"):
                scenes[i + 1], scenes[i] = scenes[i], scenes[i + 1]
                st.rerun()

    if st.button("➕ Adicionar cena", key=f"add_{list_key}"):
        scenes.append(blank_scene(len(scenes) + 1, short))
        st.rerun()


with tab_scenes:
    st.caption("Ordem de prioridade da mídia: vídeo/imagem fixa da cena → fonte escolhida → demais fontes → "
               "cartão gráfico com a identidade do canal.")
    sub_long, sub_short = st.tabs(["🖥️ Vídeo longo 16:9", "📱 Short 9:16"])
    with sub_long:
        scene_editor("scenes", short=False)
    with sub_short:
        scene_editor("short_scenes", short=True)

# --------------------------------------------------------------------------- aba busca
with tab_search:
    if not (keys.pixabay or keys.pexels):
        st.warning("Configure a chave Pixabay (gratuita) ou Pexels na barra lateral ou no `.env` para buscar imagens.")
    all_scenes = [("16:9", s) for s in ep.get("scenes") or []] + [("9:16", s) for s in ep.get("short_scenes") or []]
    if all_scenes:
        labels = [f"[{fmt}] {s.get('id')} — {s.get('title', '')[:50]}" for fmt, s in all_scenes]
        sel = st.selectbox("Cena de destino", range(len(all_scenes)), format_func=lambda k: labels[k])
        fmt, target = all_scenes[sel]
        q1, q2 = st.columns([4, 1])
        query = q1.text_input("Termo de busca", value=target.get("broll_query") or target.get("title", ""),
                              key=f"search_q_{target['_uid']}")
        if q2.button("🔍 Buscar", width="stretch", disabled=not (keys.pixabay or keys.pexels)):
            client = StockMediaClient(keys.pixabay, keys.pexels, BROLL_CACHE_DIR, IMAGE_CACHE_DIR,
                                      provider=options.stock_provider, log=lambda m: None)
            with st.spinner("Buscando…"):
                st.session_state.search_results = {
                    "uid": target["_uid"], "items": client.search_images(query, vertical=fmt == "9:16", limit=12)}
        res = st.session_state.search_results
        if res.get("uid") == target["_uid"]:
            items = res.get("items") or []
            if not items:
                st.info("Nenhum resultado. Tente termos em inglês mais genéricos (ex.: 'cyber security', 'server').")
            cols = st.columns(4)
            for k, item in enumerate(items):
                with cols[k % 4]:
                    st.image(item["thumb"], width="stretch")
                    st.caption(f"{item['source']} · {item['author']}")
                    if st.button("Usar nesta cena", key=f"pick_{k}_{item['id']}", width="stretch"):
                        client = StockMediaClient(keys.pixabay, keys.pexels, BROLL_CACHE_DIR, IMAGE_CACHE_DIR,
                                                  log=lambda m: None)
                        path = client.download_selected(item)
                        if path:
                            target["image_path"] = path.relative_to(PROJECT_ROOT).as_posix()
                            target["image_source"] = item["source"].lower()
                            target["credit"] = f"- Imagem {item['source']} | Autor: {item['author']} | {item['page']}"
                            st.success(f"Imagem definida para '{target['id']}'.")
                        else:
                            st.error("Falha ao baixar a imagem.")

# --------------------------------------------------------------------------- aba gerar
with tab_build:
    exported = export_episode(ep)
    errors = validate_episode(exported)
    if not ff_ok:
        st.error("FFmpeg não encontrado. Instale com `winget install Gyan.FFmpeg` e reinicie o app.")
    if errors:
        st.warning("Ajuste o episódio antes de gerar:\n\n- " + "\n- ".join(errors))
    if not (keys.pixabay or keys.pexels or keys.gemini) and not demo_offline:
        st.info("Nenhuma chave de mídia ativa: as cenas sem imagem fixa usarão cartões gráficos.")
    if options.visual_source == "gemini" and not keys.gemini:
        st.warning("Fonte padrão é Gemini, mas nenhuma chave Gemini foi informada.")

    go = st.button("🚀 Gerar vídeos", type="primary", width="stretch",
                   disabled=bool(errors) or not ff_ok or not (make_long or make_short))
    if go:
        out_dir = OUTPUT_DIR / sanitize_slug(exported["slug"])
        log_lines: list[str] = []
        bar = st.progress(0.0, "Iniciando…")
        with st.status("Renderizando…", expanded=True) as status:
            log_box = st.empty()

            def log(msg: str) -> None:
                log_lines.append(redact(msg))
                log_box.code("\n".join(log_lines[-40:]), language="text")

            def progress(frac: float, msg: str) -> None:
                bar.progress(frac, msg)

            t0 = time.time()
            try:
                result = EpisodeBuilder(exported, PROJECT_ROOT, out_dir, keys, options, log, progress).build()
                st.session_state.last_result = result
                status.update(label=f"Concluído em {time.time() - t0:.0f}s", state="complete", expanded=False)
                st.toast("Vídeos prontos!", icon="✅")
            except Exception as exc:  # noqa: BLE001
                status.update(label="Falha na renderização", state="error")
                st.error(redact(str(exc)))
        if out_dir.exists():
            (out_dir / "render.log").write_text("\n".join(log_lines), encoding="utf-8")

    result = st.session_state.last_result
    if result:
        st.subheader("Resultado")
        v1, v2 = st.columns([16, 9])
        for col, video, srt, label in ((v1, result.long_video, result.long_srt, "16:9"),
                                       (v2, result.short_video, result.short_srt, "Short 9:16")):
            if video and Path(video).exists():
                with col:
                    st.markdown(f"**{label}** · {Path(video).stat().st_size / 1e6:.1f} MB")
                    st.video(str(video))
                    with open(video, "rb") as fh:
                        st.download_button(f"⬇️ Baixar {label}", fh, file_name=Path(video).name, mime="video/mp4",
                                           width="stretch", key=f"dl_{label}")
                    if srt and Path(srt).exists():
                        st.download_button(f"⬇️ Legenda .srt ({label})", Path(srt).read_bytes(),
                                           file_name=Path(srt).name, key=f"dl_srt_{label}")
        if result.description_file and Path(result.description_file).exists():
            st.markdown("##### Descrição sugerida para o YouTube")
            st.code(Path(result.description_file).read_text(encoding="utf-8"), language="text")
        if result.scene_report:
            st.markdown("##### Mídia usada por cena")
            st.dataframe(result.scene_report, width="stretch", hide_index=True)

# --------------------------------------------------------------------------- aba biblioteca
with tab_lib:
    OUTPUT_DIR.mkdir(exist_ok=True)
    folders = sorted([p for p in OUTPUT_DIR.iterdir() if p.is_dir() and not p.name.startswith("_")],
                     key=lambda p: p.stat().st_mtime, reverse=True)
    if not folders:
        st.info("Nenhum vídeo gerado ainda.")
    for folder in folders:
        videos = sorted(folder.glob("*.mp4"))
        if not videos:
            continue
        with st.expander(f"📁 {folder.name} — {len(videos)} vídeo(s) · "
                         f"{time.strftime('%d/%m/%Y %H:%M', time.localtime(folder.stat().st_mtime))}"):
            cols = st.columns(len(videos))
            for col, vid in zip(cols, videos):
                with col:
                    st.caption(vid.name)
                    st.video(str(vid))
            st.caption(f"Pasta: {folder}")

st.markdown(
    f"<div style='text-align:center;color:#64748B;margin-top:2rem;font-size:.8rem'>"
    f"{APP_NAME} v{__version__} · feito para <a href='{CHANNEL_URL}' target='_blank'>ForgeBrain BR</a></div>",
    unsafe_allow_html=True,
)
