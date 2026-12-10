<p align="center">
  <img src="assets/logo_circle.png" width="120" alt="ForgeBrain BR" />
</p>

<h1 align="center">ForgeBrain BR · Studio</h1>

<p align="center">
  Criador automatizado de vídeos para o canal <a href="https://www.youtube.com/@ForgeBrainBR">youtube.com/@ForgeBrainBR</a><br/>
  Roteiro → narração neural PT-BR → mídia por cena (Pixabay · Pexels · Gemini) → vídeo 16:9 + YouTube Short 9:16
</p>

---

## ✨ Recursos

| Recurso | Detalhes |
|---|---|
| 🖥️ Interface Streamlit | Editor de episódio e cenas, busca visual de imagens, pré-visualização de IA, render com progresso, biblioteca de vídeos |
| 🎙️ Narração neural | `edge-tts` (gratuito) com vozes PT-BR e **legendas sincronizadas por palavra** |
| 🎞️ B-roll automático | Vídeos e **imagens** da API Pixabay (gratuita) e Pexels, com cache local, anti-repetição e créditos automáticos |
| 🤖 Imagens por IA | Chave Gemini opcional: gera uma imagem por cena (`gemini-2.5-flash-image`, `gemini-3.1-flash-image-preview`, …) |
| 🔁 Fallback inteligente | Fonte escolhida → demais fontes → cartão gráfico com a identidade do canal. O vídeo **nunca** fica sem visual |
| 🏷️ Identidade do canal | Logo do canal como marca d'água, cartões dark-tech, efeito Ken Burns, fades entre cenas |
| 📦 Saídas | `*_16x9.mp4`, `*_short_9x16.mp4`, `.srt`, `credits_midia.txt`, `youtube_descricao.txt`, `relatorio_cenas.json` |

## 🚀 Instalação (Windows)

```powershell
git clone https://github.com/dscsancosta/criador_videos_ForgeBrainBR.git
cd criador_videos_ForgeBrainBR
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
winget install Gyan.FFmpeg          # se ainda não tiver o FFmpeg
copy .env.example .env              # e preencha suas chaves
```

## ▶️ Uso

**Interface (recomendado):**

```powershell
streamlit run app.py      # ou dê duplo clique em iniciar.bat
```

Abre em http://localhost:8501.

**Linha de comando:**

```powershell
python forgebrain_video_builder.py episodes/episodio_criptografia_ia.json
python -m forgebrain.cli episodes/episodio_criptografia_ia.json --visual-source gemini
python -m forgebrain.cli episodes/episodio_criptografia_ia.json --demo-offline --preset ultrafast
```

Opções: `--visual-source {auto,stock_video,stock_image,gemini,card}`, `--broll-provider {auto,pixabay,pexels}`,
`--gemini-model`, `--skip-long`, `--skip-short`, `--no-burn-subs`, `--no-logo`, `--preset`.

## 🔑 Chaves de API

| Variável | Obrigatória | Onde obter |
|---|---|---|
| `PIXABAY_API_KEY` | Recomendada (gratuita) | https://pixabay.com/api/docs/ |
| `PEXELS_API_KEY` | Opcional | https://www.pexels.com/api/ |
| `GEMINI_API_KEY` | Opcional (imagens IA) | https://aistudio.google.com/apikey |

As chaves podem estar no `.env` **ou** ser coladas na barra lateral da interface (ficam só na memória da sessão).

## 📝 Formato do episódio (`episodes/*.json`)

```json
{
  "slug": "meu_episodio",
  "title": "Título do vídeo",
  "description": "Descrição para o YouTube",
  "tags": ["IA", "Tecnologia"],
  "voice": "pt-BR-AntonioNeural",
  "speech_rate": "+4%",
  "short_speech_rate": "+8%",
  "background_music": "media/trilha.mp3",
  "scenes": [
    {
      "id": "gancho",
      "title": "Título exibido no cartão",
      "narration": "Texto narrado…",
      "broll_query": "cybersecurity digital lock",
      "visual_note": "Subtítulo do cartão",
      "visual_source": "gemini",
      "image_prompt": "Prompt opcional para a IA",
      "image_path": "media/minha_imagem.jpg",
      "accent_color": "#EF4444"
    }
  ],
  "short_scenes": []
}
```

Caminhos de mídia (`image_path`, `video_path`, `audio_path`, `background_music`) são relativos à raiz do projeto
e, por segurança, **não podem apontar para fora dela**.

## 🗂️ Estrutura

```
app.py                      Interface Streamlit
forgebrain/
  config.py                 Caminhos, .env, opções
  security.py               Mascaramento de segredos, sanitização, anti path-traversal
  media_sources.py          Pixabay/Pexels (vídeos + imagens), cache, créditos
  ai_images.py              Geração de imagens com Gemini
  tts.py                    Narração edge-tts com tempos por palavra
  subtitles.py              Legendas .srt
  visuals.py                Logo, marca d'água, cartões
  pipeline.py               Montagem completa via FFmpeg
  cli.py                    Linha de comando
episodes/                   Roteiros JSON
assets/                     Logo do canal
tests/                      Testes (python -m pytest -q)
```

## 🛡️ Segurança

Veja [SECURITY.md](SECURITY.md).
