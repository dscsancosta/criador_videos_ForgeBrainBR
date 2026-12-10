# Política de segurança

## Boas práticas aplicadas

- **Segredos fora do Git**: `.env`, `.env.txt` e `.streamlit/secrets.toml` estão no `.gitignore`. Use `.env.example` como modelo.
- **Chaves na interface só em memória**: chaves coladas na barra lateral ficam apenas na sessão do navegador (nunca são gravadas em disco).
- **Mascaramento automático**: todas as chaves ativas são registradas e removidas de logs, exceções e mensagens de erro (`forgebrain/security.py`).
- **Chave Gemini no cabeçalho** (`x-goog-api-key`), nunca na URL.
- **Servidor só local**: `.streamlit/config.toml` fixa `server.address = "localhost"`, ativa proteção XSRF, desativa telemetria e oculta detalhes de erro.
- **Sem shell**: FFmpeg é chamado com lista de argumentos (`subprocess.run` sem `shell=True`), com timeout.
- **Anti path-traversal**: caminhos vindos de manifestos JSON são validados para permanecer dentro do projeto.
- **Downloads restritos**: apenas HTTPS e domínios de Pixabay/Pexels, com limite de tamanho e gravação atômica.
- **Uploads validados**: limite de tamanho, verificação real de imagem e re-encode (remove metadados/payloads embutidos); nomes de arquivos sanitizados.
- **Validação de manifesto**: limites de cenas e tamanho de narração, cores e IDs sanitizados.

## Recomendações

- Não exponha o app na internet sem autenticação (ex.: proxy reverso com login). Ele foi feito para uso local.
- Se uma chave vazar, revogue-a imediatamente no painel do provedor e gere outra.
- Restrinja a chave Gemini no Google AI Studio / Cloud Console (limite de uso e APIs permitidas).

## Reportar vulnerabilidades

Abra uma *issue* privada (Security Advisory) no repositório.
