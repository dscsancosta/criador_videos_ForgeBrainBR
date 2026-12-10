"""Utilitários de segurança: mascaramento de segredos, sanitização e validação de caminhos."""

from __future__ import annotations

import re
import threading
from pathlib import Path

_SLUG_RE = re.compile(r"[^a-z0-9_\-]+")
_HEX_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
_ID_RE = re.compile(r"[^A-Za-z0-9_\-]+")

# Registro global (thread-safe) de segredos ativos para mascarar em logs e mensagens de erro.
_secrets_lock = threading.Lock()
_registered_secrets: set[str] = set()


def register_secret(value: str | None) -> None:
    """Registra um segredo para que nunca apareça em logs, exceções ou na interface."""
    if value and len(value) >= 6:
        with _secrets_lock:
            _registered_secrets.add(value)


def redact(text: str) -> str:
    """Substitui qualquer segredo registrado (e padrões comuns de chave em URL) por '***'."""
    if not text:
        return text
    with _secrets_lock:
        secrets = sorted(_registered_secrets, key=len, reverse=True)
    for secret in secrets:
        text = text.replace(secret, mask_secret(secret))
    # Defesa extra: parâmetros key=/api_key= em URLs
    text = re.sub(r"(?i)([?&](?:key|api_key|apikey)=)[^&\s'\"]+", r"\1***", text)
    return text


def mask_secret(value: str | None) -> str:
    """Retorna uma versão mascarada do segredo (ex.: 'AIza…9xQ')."""
    if not value:
        return ""
    if len(value) <= 8:
        return "***"
    return f"{value[:4]}…{value[-3:]}"


def sanitize_slug(value: str, fallback: str = "episodio") -> str:
    """Converte qualquer texto em slug seguro para nomes de arquivos/pastas."""
    slug = _SLUG_RE.sub("_", (value or "").strip().lower()).strip("_-")
    return slug[:80] or fallback


def sanitize_id(value: str, fallback: str) -> str:
    cleaned = _ID_RE.sub("_", (value or "").strip()).strip("_-")
    return cleaned[:60] or fallback


def safe_color(value: str | None, default: str = "#F59E0B") -> str:
    return value if value and _HEX_RE.match(value) else default


def safe_resolve(base_dir: Path, relative: str) -> Path:
    """Resolve um caminho relativo garantindo que ele permaneça dentro de base_dir.

    Impede path traversal (ex.: '../../Windows/System32/...') vindo de manifestos JSON.
    """
    base = base_dir.resolve()
    candidate = (base / relative).resolve()
    try:
        candidate.relative_to(base)
    except ValueError as exc:
        raise PermissionError(
            f"Caminho fora da pasta permitida bloqueado por segurança: {relative!r}"
        ) from exc
    return candidate


def looks_like_api_key(value: str) -> bool:
    """Validação superficial de formato (evita colar texto aleatório/espaços)."""
    return bool(value) and bool(re.fullmatch(r"[A-Za-z0-9_\-\.]{10,200}", value))
