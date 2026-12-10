"""Busca e download de mídia de banco gratuito (Pixabay / Pexels): vídeos B-roll e imagens."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from . import USER_AGENT
from .config import RECENT_MEDIA_FILE
from .security import redact

PIXABAY_VIDEO_URL = "https://pixabay.com/api/videos/"
PIXABAY_IMAGE_URL = "https://pixabay.com/api/"
PEXELS_VIDEO_URL = "https://api.pexels.com/videos/search"
PEXELS_PHOTO_URL = "https://api.pexels.com/v1/search"

ALLOWED_DOWNLOAD_HOSTS = (
    "pixabay.com",
    "cdn.pixabay.com",
    "player.vimeo.com",
    "videos.pexels.com",
    "images.pexels.com",
    "www.pexels.com",
)
MAX_DOWNLOAD_BYTES = 300 * 1024 * 1024  # 300 MB por arquivo

LogFn = Callable[[str], None]


@dataclass
class MediaResult:
    path: Path
    kind: str  # "video" | "image"
    source: str  # "pixabay" | "pexels" | "gemini" | "local" | "card"
    credit: str = ""
    preview_url: str = ""


def build_session(retry_statuses: tuple[int, ...] = (429, 500, 502, 503, 504)) -> requests.Session:
    session = requests.Session()
    retry = Retry(
        total=3,
        backoff_factor=0.8,
        status_forcelist=retry_statuses,
        allowed_methods=frozenset({"GET", "POST"}),
        raise_on_status=False,
    )
    session.mount("https://", HTTPAdapter(max_retries=retry))
    session.headers.update({"User-Agent": USER_AGENT})
    return session


def _host_allowed(url: str) -> bool:
    from urllib.parse import urlparse

    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    return parsed.scheme == "https" and any(host == h or host.endswith("." + h) for h in ALLOWED_DOWNLOAD_HOSTS)


def _candidate_queries(query: str) -> list[str]:
    words = query.split()
    out: list[str] = []
    for q in (query, " ".join(words[:3]), " ".join(words[:2]), words[0] if words else ""):
        q = q.strip()
        if q and q not in out:
            out.append(q)
    return out


class StockMediaClient:
    """Cliente unificado para Pixabay e Pexels com cache local, anti-repetição e créditos."""

    def __init__(
        self,
        pixabay_key: str | None,
        pexels_key: str | None,
        video_cache: Path,
        image_cache: Path,
        provider: str = "auto",
        log: LogFn = print,
        timeout: int = 25,
    ) -> None:
        self.pixabay_key = pixabay_key
        self.pexels_key = pexels_key
        self.video_cache = video_cache
        self.image_cache = image_cache
        self.provider = provider
        self.log = log
        self.timeout = timeout
        self.session = build_session()
        self.used_ids: set[str] = set()
        self.recent_ids: list[str] = self._load_recent()
        self.credits: list[str] = []

    @staticmethod
    def _load_recent(limit: int = 40) -> list[str]:
        try:
            if RECENT_MEDIA_FILE.exists():
                data = json.loads(RECENT_MEDIA_FILE.read_text(encoding="utf-8"))
                if isinstance(data, list):
                    return [str(x) for x in data[-limit:]]
        except (OSError, ValueError):
            pass
        return []

    def _mark_used(self, key_id: str, limit: int = 40) -> None:
        self.used_ids.add(key_id)
        self.recent_ids = [x for x in self.recent_ids if x != key_id]
        self.recent_ids.append(key_id)
        self.recent_ids = self.recent_ids[-limit:]
        try:
            RECENT_MEDIA_FILE.parent.mkdir(parents=True, exist_ok=True)
            RECENT_MEDIA_FILE.write_text(json.dumps(self.recent_ids), encoding="utf-8")
        except OSError:
            pass

    def _sort_fresh(self, items: list[Any], key_fn: Callable[[Any], str]) -> list[Any]:
        """Coloca itens inéditos (fora de recent_ids) antes dos usados recentemente."""
        recent_set = set(self.recent_ids)
        fresh = [it for it in items if key_fn(it) not in recent_set]
        stale = [it for it in items if key_fn(it) in recent_set]
        return fresh + stale

    # ------------------------------------------------------------------ util
    @property
    def has_any_key(self) -> bool:
        return bool(self._providers())

    def _providers(self) -> list[str]:
        order: list[str] = []
        if self.provider in ("auto", "pixabay") and self.pixabay_key:
            order.append("pixabay")
        if self.provider in ("auto", "pexels") and self.pexels_key:
            order.append("pexels")
        return order

    def _get_json(self, url: str, params: dict[str, Any], headers: dict[str, str] | None = None) -> dict | None:
        try:
            resp = self.session.get(url, params=params, headers=headers, timeout=self.timeout)
            if resp.status_code in (400, 401, 403):
                self.log(f"    [Aviso] API recusou a requisição (HTTP {resp.status_code}). Verifique a chave.")
                return None
            resp.raise_for_status()
            return resp.json()
        except (requests.RequestException, ValueError) as exc:
            self.log(redact(f"    [Aviso] Falha na busca: {exc}"))
            return None

    def _download(self, url: str, dest: Path, min_bytes: int = 10_000) -> bool:
        if not _host_allowed(url):
            self.log("    [Segurança] Download bloqueado: domínio não permitido.")
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(dest.suffix + ".part")
        try:
            with self.session.get(url, stream=True, timeout=self.timeout * 2) as resp:
                resp.raise_for_status()
                total = 0
                with tmp.open("wb") as fp:
                    for chunk in resp.iter_content(chunk_size=1 << 16):
                        total += len(chunk)
                        if total > MAX_DOWNLOAD_BYTES:
                            raise ValueError("arquivo excede o limite de tamanho")
                        fp.write(chunk)
            if tmp.stat().st_size < min_bytes:
                raise ValueError("arquivo muito pequeno / corrompido")
            tmp.replace(dest)
            return True
        except (requests.RequestException, ValueError, OSError) as exc:
            self.log(redact(f"    [Aviso] Erro no download: {exc}"))
            tmp.unlink(missing_ok=True)
            return False

    def _add_credit(self, line: str) -> None:
        if line not in self.credits:
            self.credits.append(line)

    # ------------------------------------------------------------- vídeos
    def fetch_video(self, query: str, width: int, height: int, alt_query_pt: str = "") -> MediaResult | None:
        for provider in self._providers():
            fn = self._pixabay_video if provider == "pixabay" else self._pexels_video
            result = fn(query, width, height, alt_query_pt)
            if result:
                return result
        return None

    def _pixabay_video(self, query: str, width: int, height: int, alt_pt: str) -> MediaResult | None:
        attempts = [(q, "en") for q in _candidate_queries(query)]
        if alt_pt:
            attempts.append((alt_pt, "pt"))
        for q, lang in attempts:
            payload = self._get_json(
                PIXABAY_VIDEO_URL,
                {"key": self.pixabay_key, "q": q[:100], "lang": lang, "per_page": 20, "safesearch": "true"},
            )
            if payload is None:
                return None  # erro de chave/rede: não insistir
            hits = payload.get("hits", [])
            vertical = height > width
            # Prioriza clipes com a orientação desejada e não usados em execuções recentes
            hits.sort(key=lambda h: (self._pixabay_orient_penalty(h, vertical)))
            hits = self._sort_fresh(hits, lambda h: f"pixabay_v_{h.get('id')}")
            for hit in hits:
                key_id = f"pixabay_v_{hit.get('id')}"
                if key_id in self.used_ids:
                    continue
                videos = hit.get("videos") or {}
                item = next(
                    (videos[v] for v in ("large", "medium", "small") if videos.get(v, {}).get("url")),
                    None,
                )
                if not item:
                    continue
                dest = self.video_cache / f"pixabay_{hit['id']}.mp4"
                if not (dest.exists() and dest.stat().st_size > 10_000) and not self._download(item["url"], dest):
                    continue
                self._mark_used(key_id)
                self._add_credit(
                    f"- Vídeo Pixabay {hit['id']} | '{q}' | Autor: {hit.get('user', '?')} | {hit.get('pageURL', '')}"
                )
                self.log(f"    [Pixabay vídeo OK] '{q}' -> {dest.name} ({item.get('width')}x{item.get('height')})")
                return MediaResult(dest, "video", "pixabay", hit.get("pageURL", ""), hit.get("pageURL", ""))
        self.log(f"    [Pixabay] Nenhum vídeo encontrado para '{query}'.")
        return None

    @staticmethod
    def _pixabay_orient_penalty(hit: dict, vertical: bool) -> int:
        v = (hit.get("videos") or {}).get("medium") or {}
        w, h = v.get("width") or 16, v.get("height") or 9
        return 0 if (h > w) == vertical else 1

    def _pexels_video(self, query: str, width: int, height: int, _alt: str) -> MediaResult | None:
        orientation = "portrait" if height > width else "landscape"
        for q in _candidate_queries(query):
            payload = self._get_json(
                PEXELS_VIDEO_URL,
                {"query": q, "orientation": orientation, "size": "medium", "per_page": 15},
                headers={"Authorization": self.pexels_key or ""},
            )
            if payload is None:
                return None
            videos = self._sort_fresh(payload.get("videos", []), lambda v: f"pexels_v_{v.get('id')}")
            for vid in videos:
                key_id = f"pexels_v_{vid.get('id')}"
                if key_id in self.used_ids:
                    continue
                files = [
                    f for f in vid.get("video_files", [])
                    if f.get("file_type") == "video/mp4" and f.get("link") and f.get("width") and f.get("height")
                ]
                if not files:
                    continue
                target = width * height
                files.sort(key=lambda f: (min(f["width"], f["height"]) < 720, max(f["width"], f["height"]) > 2160,
                                          abs(f["width"] * f["height"] - target)))
                dest = self.video_cache / f"pexels_{orientation}_{vid['id']}.mp4"
                if not (dest.exists() and dest.stat().st_size > 10_000) and not self._download(files[0]["link"], dest):
                    continue
                self._mark_used(key_id)
                author = (vid.get("user") or {}).get("name", "?")
                self._add_credit(f"- Vídeo Pexels {vid['id']} | '{q}' | Autor: {author} | {vid.get('url', '')}")
                self.log(f"    [Pexels vídeo OK] '{q}' -> {dest.name}")
                return MediaResult(dest, "video", "pexels", vid.get("url", ""), vid.get("url", ""))
        self.log(f"    [Pexels] Nenhum vídeo encontrado para '{query}'.")
        return None

    # ------------------------------------------------------------- imagens
    def fetch_image(self, query: str, width: int, height: int, alt_query_pt: str = "") -> MediaResult | None:
        for provider in self._providers():
            fn = self._pixabay_image if provider == "pixabay" else self._pexels_image
            result = fn(query, width, height, alt_query_pt)
            if result:
                return result
        return None

    def search_images(self, query: str, vertical: bool = False, limit: int = 12) -> list[dict[str, str]]:
        """Retorna miniaturas para pré-visualização na interface (sem baixar em alta)."""
        results: list[dict[str, str]] = []
        if self.pixabay_key and self.provider in ("auto", "pixabay"):
            payload = self._get_json(
                PIXABAY_IMAGE_URL,
                {"key": self.pixabay_key, "q": query[:100], "image_type": "photo",
                 "orientation": "vertical" if vertical else "horizontal",
                 "per_page": max(3, limit), "safesearch": "true"},
            ) or {}
            for hit in payload.get("hits", [])[:limit]:
                results.append({"id": f"pixabay_{hit.get('id')}", "thumb": hit.get("webformatURL", ""),
                                "full": hit.get("largeImageURL") or hit.get("webformatURL", ""),
                                "page": hit.get("pageURL", ""), "author": hit.get("user", ""),
                                "source": "Pixabay"})
        if len(results) < limit and self.pexels_key and self.provider in ("auto", "pexels"):
            payload = self._get_json(
                PEXELS_PHOTO_URL,
                {"query": query, "orientation": "portrait" if vertical else "landscape", "per_page": limit},
                headers={"Authorization": self.pexels_key},
            ) or {}
            for p in payload.get("photos", [])[: limit - len(results)]:
                src = p.get("src") or {}
                results.append({"id": f"pexels_{p.get('id')}", "thumb": src.get("medium", ""),
                                "full": src.get("large2x") or src.get("original", ""),
                                "page": p.get("url", ""), "author": p.get("photographer", ""),
                                "source": "Pexels"})
        return results

    def download_selected(self, item: dict[str, str]) -> Path | None:
        """Baixa uma imagem escolhida manualmente na interface para o cache local."""
        from .security import sanitize_id

        dest = self.image_cache / f"{sanitize_id(item.get('id', ''), cache_key(item.get('full', '')))}.jpg"
        if dest.exists() and dest.stat().st_size > 5_000:
            return dest
        return dest if self._download(item.get("full", ""), dest, 5_000) else None

    def _pixabay_image(self, query: str, width: int, height: int, alt_pt: str) -> MediaResult | None:
        vertical = height > width
        attempts = [(q, "en") for q in _candidate_queries(query)]
        if alt_pt:
            attempts.append((alt_pt, "pt"))
        for q, lang in attempts:
            payload = self._get_json(
                PIXABAY_IMAGE_URL,
                {"key": self.pixabay_key, "q": q[:100], "lang": lang, "image_type": "photo",
                 "orientation": "vertical" if vertical else "horizontal",
                 "min_width": 1280 if not vertical else 720, "per_page": 20, "safesearch": "true"},
            )
            if payload is None:
                return None
            hits = self._sort_fresh(payload.get("hits", []), lambda h: f"pixabay_i_{h.get('id')}")
            for hit in hits:
                key_id = f"pixabay_i_{hit.get('id')}"
                url = hit.get("largeImageURL") or hit.get("webformatURL")
                if key_id in self.used_ids or not url:
                    continue
                dest = self.image_cache / f"pixabay_{hit['id']}.jpg"
                if not (dest.exists() and dest.stat().st_size > 5_000) and not self._download(url, dest, 5_000):
                    continue
                self._mark_used(key_id)
                self._add_credit(
                    f"- Imagem Pixabay {hit['id']} | '{q}' | Autor: {hit.get('user', '?')} | {hit.get('pageURL', '')}"
                )
                self.log(f"    [Pixabay imagem OK] '{q}' -> {dest.name}")
                return MediaResult(dest, "image", "pixabay", hit.get("pageURL", ""), hit.get("webformatURL", ""))
        self.log(f"    [Pixabay] Nenhuma imagem encontrada para '{query}'.")
        return None

    def _pexels_image(self, query: str, width: int, height: int, _alt: str) -> MediaResult | None:
        orientation = "portrait" if height > width else "landscape"
        for q in _candidate_queries(query):
            payload = self._get_json(
                PEXELS_PHOTO_URL,
                {"query": q, "orientation": orientation, "size": "large", "per_page": 15},
                headers={"Authorization": self.pexels_key or ""},
            )
            if payload is None:
                return None
            photos = self._sort_fresh(payload.get("photos", []), lambda p: f"pexels_i_{p.get('id')}")
            for photo in photos:
                key_id = f"pexels_i_{photo.get('id')}"
                src = photo.get("src") or {}
                url = src.get("large2x") or src.get("original")
                if key_id in self.used_ids or not url:
                    continue
                dest = self.image_cache / f"pexels_{photo['id']}.jpg"
                if not (dest.exists() and dest.stat().st_size > 5_000) and not self._download(url, dest, 5_000):
                    continue
                self._mark_used(key_id)
                self._add_credit(
                    f"- Foto Pexels {photo['id']} | '{q}' | Autor: {photo.get('photographer', '?')} | {photo.get('url', '')}"
                )
                self.log(f"    [Pexels imagem OK] '{q}' -> {dest.name}")
                return MediaResult(dest, "image", "pexels", photo.get("url", ""), src.get("medium", ""))
        return None


# ----------------------------------------------------------------- testes de chave
def test_pixabay_key(key: str) -> tuple[bool, str]:
    try:
        r = build_session().get(PIXABAY_IMAGE_URL, params={"key": key, "q": "technology", "per_page": 3}, timeout=15)
        if r.status_code == 200:
            return True, f"Pixabay OK — {r.json().get('totalHits', 0)} resultados de teste."
        return False, f"Pixabay recusou a chave (HTTP {r.status_code})."
    except requests.RequestException as exc:
        return False, redact(f"Erro de conexão com Pixabay: {exc}")


def test_pexels_key(key: str) -> tuple[bool, str]:
    try:
        r = build_session().get(PEXELS_PHOTO_URL, params={"query": "technology", "per_page": 1},
                                headers={"Authorization": key}, timeout=15)
        if r.status_code == 200:
            return True, "Pexels OK."
        return False, f"Pexels recusou a chave (HTTP {r.status_code})."
    except requests.RequestException as exc:
        return False, redact(f"Erro de conexão com Pexels: {exc}")


def cache_key(*parts: str) -> str:
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:20]
