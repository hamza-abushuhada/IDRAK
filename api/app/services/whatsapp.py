import hashlib
import hmac
import json
import os
import re
import secrets
from urllib.parse import quote, urlsplit

import httpx

from .. import db
from ..cleaning.arabic import clean_text
from ..cleaning.parsers import parse_phone
from .pos import pairing

GRAPH = "https://graph.facebook.com"
NOTICE = "idrak_notice"
NOTICE_BODY = {
    "ar": ("تنبيه من إدراك لمحلك {{1}}: {{2}}. افتح إدراك لتشوف التفاصيل.", ["بقالة النشامى", "3 أصناف قربت تخلص"]),
    "en": ("Idrak notice for your shop {{1}}: {{2}}. Open Idrak to see the details.", ["Al-Nashama Market", "3 products are running low"]),
}
MAX_BODY = 1_000_000


class Problem(Exception):
    def __init__(self, en: str, ar: str, code: int | None = None):
        super().__init__(en)
        self.detail, self.code = {"en": en, "ar": ar}, code


def version() -> str:
    v = os.getenv("WHATSAPP_GRAPH_VERSION", "").strip()
    return v if re.fullmatch(r"v\d{2}\.0", v) else "v24.0"


def number(raw) -> str | None:
    if not raw:
        return None
    local, _ = parse_phone(raw)
    if local:
        return local[1:]
    text = clean_text(raw)
    digits = re.sub(r"\D", "", text)
    if text.startswith("+") or digits.startswith("00"):
        digits = digits.removeprefix("00")
        return digits if 8 <= len(digits) <= 15 else None
    return digits if 11 <= len(digits) <= 15 and not digits.startswith("0") else None


def link(text: str, phone=None) -> str:
    return f"https://wa.me/{number(phone) or ''}?text={quote(text, safe='')}"


def _client() -> httpx.AsyncClient:
    return httpx.AsyncClient(timeout=20)


def _refusal(status: int, error: dict) -> Problem:
    code = error.get("code")
    said = str(error.get("message") or "")[:200]
    if code == 190 or status == 401:
        return Problem("WhatsApp no longer accepts the access token. Connect the number again with a new one.",
                       "واتساب ما عاد يقبل رمز الدخول. اربط الرقم من جديد برمز جديد.", 190)
    if code == 100 and "appsecret_proof" in said:
        return Problem("The app secret doesn't belong to the same Meta app as the access token.",
                       "سر التطبيق مش لنفس تطبيق Meta اللي طلع منه رمز الدخول.", code)
    if code == 131047:
        return Problem("More than 24 hours passed since the customer wrote, so WhatsApp only lets you answer from your phone.",
                       "مرّ أكثر من 24 ساعة على رسالة الزبون، فواتساب بيسمح بالرد من تلفونك بس.", code)
    if code in (132000, 132001, 132007, 132015):
        return Problem("WhatsApp has not approved Idrak's notice message for your number yet. This usually takes up to a day.",
                       "واتساب لسا ما وافق على رسالة التنبيه لرقمك. عادةً بتاخد لحد يوم.", code)
    if code in (131026, 131030):
        return Problem("This phone number can't receive the message on WhatsApp.",
                       "رقم التلفون هاد ما بيقدر يستقبل الرسالة على واتساب.", code)
    if code in (4, 80007, 130429, 131056) or status == 429:
        return Problem("WhatsApp is asking to slow down. Try again in a few minutes.",
                       "واتساب طالب نخفف. جرّب بعد كم دقيقة.", code)
    return Problem(f"WhatsApp refused: {said or status}", f"واتساب رفض الطلب: {said or status}", code)


async def call(method: str, path: str, creds: dict, *, body: dict | None = None, params: dict | None = None) -> dict:
    proof = hmac.new(creds["app_secret"].encode(), creds["token"].encode(), hashlib.sha256).hexdigest()
    try:
        async with _client() as cx:
            r = await cx.request(method, f"{GRAPH}/{version()}/{path}", json=body,
                                 params={**(params or {}), "appsecret_proof": proof},
                                 headers={"Authorization": f"Bearer {creds['token']}"})
        data = r.json()
    except (httpx.HTTPError, ValueError):
        raise Problem("WhatsApp didn't answer. Try again in a minute.", "واتساب ما رد. جرّب بعد دقيقة.") from None
    if r.status_code >= 300 or (isinstance(data, dict) and data.get("error")):
        raise _refusal(r.status_code, (data.get("error") if isinstance(data, dict) else None) or {})
    return data


def seal(token: str, app_secret: str) -> str:
    return pairing.cipher().encrypt(json.dumps({"token": token, "app_secret": app_secret}).encode()).decode()


def unseal(conn: dict) -> dict:
    return json.loads(pairing.cipher().decrypt(conn["credentials_encrypted"].encode()))


async def connection(org_id) -> dict | None:
    return await db.fetchrow("select * from whatsapp_connections where org_id=$1", org_id)


async def _offer_notice(waba_id: str, creds: dict) -> str:
    states = []
    for lang, (text, example) in NOTICE_BODY.items():
        try:
            r = await call("POST", f"{waba_id}/message_templates", creds, body={
                "name": NOTICE, "language": lang, "category": "UTILITY",
                "components": [{"type": "BODY", "text": text, "example": {"body_text": [example]}}]})
            states.append(str(r.get("status") or "PENDING"))
        except Problem:
            states.append("")
    return next((s for s in states if s), "") or await notice_status(waba_id, creds)


async def notice_status(waba_id: str, creds: dict) -> str:
    try:
        r = await call("GET", f"{waba_id}/message_templates", creds, params={"name": NOTICE, "fields": "name,status,language"})
    except Problem:
        return "MISSING"
    found = [str(t.get("status")) for t in r.get("data") or [] if t.get("name") == NOTICE]
    return "APPROVED" if "APPROVED" in found else (found[0] if found else "MISSING")


async def connect(org_id, user_id, *, phone_number_id: str, waba_id: str, token: str, app_secret: str) -> dict:
    phone_number_id, waba_id = re.sub(r"\s", "", phone_number_id), re.sub(r"\s", "", waba_id)
    creds = {"token": token.strip(), "app_secret": app_secret.strip()}
    if not re.fullmatch(r"\d{5,32}", phone_number_id) or not re.fullmatch(r"\d{5,32}", waba_id):
        raise Problem("The two IDs are numbers only. Copy them from WhatsApp → API Setup.",
                      "المعرّفين أرقام بس. انسخهم من WhatsApp ← API Setup.")
    if not re.fullmatch(r"[0-9a-fA-F]{32}", creds["app_secret"]):
        raise Problem("The app secret is 32 letters and numbers, under App settings → Basic.",
                      "سر التطبيق 32 حرف ورقم، بتلاقيه بـ App settings ← Basic.")
    if len(creds["token"]) < 40 or not creds["token"].isascii() or re.search(r"\s", creds["token"]):
        raise Problem("The access token looks incomplete. Copy it again.", "رمز الدخول شكله ناقص. انسخه مرة ثانية.")
    sealed = seal(**creds)
    taken = await db.fetchval("select 1 from whatsapp_connections where phone_number_id=$1 and org_id<>$2", phone_number_id, org_id)
    if taken:
        raise Problem("This WhatsApp number is already connected to another business.", "رقم الواتساب هاد مربوط بمشروع ثاني.")
    info = await call("GET", phone_number_id, creds, params={"fields": "display_phone_number,verified_name"})
    await call("POST", f"{waba_id}/subscribed_apps", creds)
    notice = await _offer_notice(waba_id, creds)
    return await db.fetchrow(
        """insert into whatsapp_connections(org_id,phone_number_id,waba_id,display_phone,verified_name,credentials_encrypted,verify_token,notice_status,created_by)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9)
           on conflict (org_id) do update set phone_number_id=excluded.phone_number_id, waba_id=excluded.waba_id,
             display_phone=excluded.display_phone, verified_name=excluded.verified_name,
             credentials_encrypted=excluded.credentials_encrypted, notice_status=excluded.notice_status, last_error=null,
             status=case when whatsapp_connections.webhook_verified_at is null then 'waiting' else 'active' end, updated_at=now()
           returning *""",
        org_id, phone_number_id, waba_id, str(info.get("display_phone_number") or "")[:40],
        str(info.get("verified_name") or "")[:120], sealed, secrets.token_urlsafe(24), notice, user_id)


async def disconnect(conn: dict) -> None:
    try:
        await call("DELETE", f"{conn['waba_id']}/subscribed_apps", unseal(conn))
    except Exception:
        pass
    await db.execute("delete from whatsapp_connections where id=$1", conn["id"])


async def check(conn: dict) -> dict:
    creds = unseal(conn)
    try:
        info = await call("GET", conn["phone_number_id"], creds, params={"fields": "display_phone_number,verified_name"})
    except Problem as e:
        if e.code == 190:
            await _broken(conn["id"], e)
        raise
    notice = await notice_status(conn["waba_id"], creds)
    if notice == "MISSING":
        notice = await _offer_notice(conn["waba_id"], creds)
    return await db.fetchrow(
        """update whatsapp_connections set display_phone=$2, verified_name=$3, notice_status=$4, last_error=null,
             status=case when webhook_verified_at is null then 'waiting' else 'active' end, updated_at=now() where id=$1 returning *""",
        conn["id"], str(info.get("display_phone_number") or "")[:40], str(info.get("verified_name") or "")[:120], notice)


async def _broken(conn_id, e: Problem) -> None:
    await db.execute("update whatsapp_connections set status='error', last_error=$2, updated_at=now() where id=$1", conn_id, "token")


async def _send(conn: dict, body: dict) -> str | None:
    try:
        r = await call("POST", f"{conn['phone_number_id']}/messages", unseal(conn), body={"messaging_product": "whatsapp", **body})
    except Problem as e:
        if e.code == 190:
            await _broken(conn["id"], e)
        raise
    return ((r.get("messages") or [{}])[0]).get("id")


async def send_text(conn: dict, phone, text: str) -> str | None:
    to = number(phone)
    if not to:
        raise Problem("There is no phone number to answer.", "ما في رقم تلفون نرد عليه.")
    return await _send(conn, {"recipient_type": "individual", "to": to, "type": "text", "text": {"body": text[:4000], "preview_url": False}})


async def send_notice(org_id, phone, shop: str, text: str, locale: str = "ar") -> str | None:
    conn = await connection(org_id)
    if not conn:
        raise Problem("Connect WhatsApp first.", "اربط واتساب أولاً.")
    to = number(phone)
    if not to:
        raise Problem("The phone number is not complete.", "رقم التلفون مش كامل.")
    flat = [" ".join(str(v).split())[:300] or "-" for v in (shop, text)]
    return await _send(conn, {"to": to, "type": "template", "template": {
        "name": NOTICE, "language": {"code": "en" if locale == "en" else "ar"},
        "components": [{"type": "body", "parameters": [{"type": "text", "text": v} for v in flat]}]}})


async def media(conn: dict, media_id: str, most: int) -> bytes | None:
    creds = unseal(conn)
    info = await call("GET", media_id, creds)
    url = str(info.get("url") or "")
    host = urlsplit(url).hostname or ""
    if not url.startswith("https://") or not host.endswith((".fbsbx.com", ".facebook.com")) or int(info.get("file_size") or 0) > most:
        return None
    try:
        async with _client() as cx, cx.stream("GET", url, headers={"Authorization": f"Bearer {creds['token']}"}) as r:
            if r.status_code != 200:
                return None
            data = bytearray()
            async for chunk in r.aiter_bytes():
                data.extend(chunk)
                if len(data) > most:
                    return None
            return bytes(data)
    except httpx.HTTPError:
        return None


def signed(conn: dict, raw: bytes, header: str | None) -> bool:
    want = "sha256=" + hmac.new(unseal(conn)["app_secret"].encode(), raw, hashlib.sha256).hexdigest()
    return isinstance(header, str) and hmac.compare_digest(header.encode(), want.encode())


def _body(m: dict) -> tuple[str, str | None] | None:
    kind = str(m.get("type") or "")
    part = m.get(kind) if isinstance(m.get(kind), dict) else {}
    if kind == "text":
        return kind, str(part.get("body") or "")
    if kind == "button":
        return "text", str(part.get("text") or "")
    if kind == "interactive":
        reply = part.get("button_reply") or part.get("list_reply") or {}
        return "text", str(reply.get("title") or "")
    if kind == "order":
        lines = [f"{i.get('quantity')} × {i.get('product_retailer_id')}" for i in part.get("product_items") or []]
        return "text", "\n".join([*lines, str(part.get("text") or "")]).strip()
    if kind == "location":
        place = " ".join(str(part.get(k) or "") for k in ("name", "address")).strip()
        return kind, f"{place} https://maps.google.com/?q={part.get('latitude')},{part.get('longitude')}".strip()
    if kind in ("image", "audio", "video", "document", "sticker"):
        return kind, str(part.get("caption") or "") or None
    return None


MEDIA = ("image", "audio", "document")


def _media_of(m: dict) -> tuple[str | None, str | None]:
    part = _dict(m.get(m.get("type"))) if m.get("type") in MEDIA else {}
    media_id = str(part.get("id") or "")
    return (media_id if re.fullmatch(r"\d{1,40}", media_id) else None), clean_text(part.get("filename") or "")[:120] or None


def _dicts(v) -> list[dict]:
    return [x for x in v if isinstance(x, dict)] if isinstance(v, list) else []


def _dict(v) -> dict:
    return v if isinstance(v, dict) else {}


def incoming(payload: dict, phone_number_id: str) -> list[dict]:
    out = []
    for entry in _dicts(payload.get("entry")):
        for change in _dicts(entry.get("changes")):
            v = _dict(change.get("value"))
            if change.get("field") != "messages" or str(_dict(v.get("metadata")).get("phone_number_id")) != phone_number_id:
                continue
            people = _dicts(v.get("contacts"))
            for m in _dicts(v.get("messages")):
                read = _body(m)
                uid, phone = m.get("from_user_id"), re.sub(r"\D", "", str(m.get("from") or ""))
                who = next((p for p in people if (phone and p.get("wa_id") == phone) or (uid and p.get("user_id") == uid)), None)
                who = who or (people[0] if len(people) == 1 else {})
                uid = uid or who.get("user_id")
                phone = phone or re.sub(r"\D", "", str(who.get("wa_id") or ""))
                if not read or not m.get("id") or not (uid or phone):
                    continue
                stamp = str(m.get("timestamp") or "")
                media_id, file_name = _media_of(m)
                out.append({"wa_id": str(m["id"])[:200], "kind": read[0], "body": (read[1] or "")[:4000] or None,
                            "media_id": media_id, "file_name": file_name,
                            "at": int(stamp) if stamp.isdigit() else None,
                            "phone": f"+{phone}" if phone else None, "sender_key": (f"id:{uid}" if uid else f"tel:{phone}")[:200],
                            "name": clean_text(_dict(who.get("profile")).get("name") or "")[:120] or None})
    return out
