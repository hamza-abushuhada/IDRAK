import logging
import secrets

import httpx

from ..config import settings

log = logging.getLogger("idrak.avatars")

BUCKET = "avatars"
MAX_BYTES = 2 * 1024 * 1024


class StorageError(Exception):
    pass


def kind_of(data: bytes) -> tuple[str, str] | None:
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg", "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png", "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp", "image/webp"
    return None


def _headers() -> dict[str, str]:
    key = settings.supabase_service_key
    return {"apikey": key, "Authorization": f"Bearer {key}"}


def _public(user_id: str) -> str:
    return f"{settings.supabase_url}/storage/v1/object/public/{BUCKET}/{user_id}/"


def own_path(user_id: str, url: str | None) -> str | None:
    base = _public(str(user_id))
    if not url or not url.startswith(base):
        return None
    name = url[len(base):]
    return f"{user_id}/{name}" if name and "/" not in name and ".." not in name else None


async def save(user_id: str, data: bytes, kind: tuple[str, str], transport: httpx.AsyncBaseTransport | None = None) -> str:
    ext, mime = kind
    name = f"{secrets.token_urlsafe(16)}.{ext}"
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as cx:
            r = await cx.post(f"{settings.supabase_url}/storage/v1/object/{BUCKET}/{user_id}/{name}", content=data,
                              headers={**_headers(), "Content-Type": mime, "Cache-Control": "max-age=31536000"})
    except httpx.HTTPError as e:
        log.warning("avatar upload failed: %s", type(e).__name__)
        raise StorageError from e
    if r.status_code >= 300:
        log.warning("avatar upload refused: %s", r.status_code)
        raise StorageError
    return _public(user_id) + name


async def remove(user_id: str, url: str | None, transport: httpx.AsyncBaseTransport | None = None) -> None:
    path = own_path(user_id, url)
    if not path:
        return
    try:
        async with httpx.AsyncClient(timeout=20, transport=transport) as cx:
            await cx.delete(f"{settings.supabase_url}/storage/v1/object/{BUCKET}/{path}", headers=_headers())
    except httpx.HTTPError as e:
        log.warning("old avatar not removed: %s", type(e).__name__)
