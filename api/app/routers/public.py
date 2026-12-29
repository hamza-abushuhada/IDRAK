import asyncio
import html
import logging

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from starlette.datastructures import UploadFile

from .. import db
from ..body import read_body
from ..cleaning import engine
from ..cleaning.fields import auto_map
from ..cleaning.io import TooLarge, read_table
from ..config import settings
from ..services import email

router = APIRouter(prefix="/public", tags=["public"])
log = logging.getLogger(__name__)

CHECK_BYTES = 2 * 1024 * 1024
CHECK_TOO_BIG = {"en": "File too large (max 2MB)", "ar": "الملف كبير. الحد 2 ميغا."}


class Waitlist(BaseModel):
    email: str = Field(min_length=5, max_length=200)
    name: str | None = None
    business_name: str | None = None
    business_type: str | None = None
    city: str | None = None
    locale: str | None = "ar"


@router.post("/waitlist")
async def waitlist(w: Waitlist):
    if "@" not in w.email:
        raise HTTPException(422, "Invalid email")
    await db.execute("""insert into waitlist(email,name,business_name,business_type,city,locale) values($1,$2,$3,$4,$5,$6)
                        on conflict (email) do update set name=coalesce(excluded.name, waitlist.name), business_name=coalesce(excluded.business_name, waitlist.business_name)""",
                     w.email.strip().lower(), w.name, w.business_name, w.business_type, w.city, w.locale)
    pos = await db.fetchval("select count(*) from waitlist")
    ar = w.locale == "ar"
    body = (f"<p>{'أهلين' if ar else 'Hi'} {html.escape(w.name or '')}،</p><p>"
            + ("انضممت لقائمة الانتظار. رح نبعثلك أول ما نفتح لمحلّك." if ar else "You're on the Idrak waitlist. We'll write as soon as your spot opens.") + "</p>")
    await email.send(w.email, "أهلاً بك في إدراك" if ar else "You're on the Idrak waitlist", email.layout("قائمة الانتظار" if ar else "Waitlist", body, w.locale or "ar"))
    return {"ok": True, "position": pos}


class Contact(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str = Field(min_length=5, max_length=200)
    phone: str | None = None
    message: str = Field(min_length=2, max_length=5000)
    locale: str | None = "ar"


@router.post("/contact")
async def contact(c: Contact):
    await db.execute("insert into contact_messages(name,email,phone,message,locale) values($1,$2,$3,$4,$5)", c.name, c.email, c.phone, c.message, c.locale)
    body = f"<p><b>{html.escape(c.name)}</b> &lt;{html.escape(c.email)}&gt; {html.escape(c.phone or '')}</p><p>{html.escape(c.message)}</p>"
    delivery = await email.send(
        settings.contact_recipient,
        f"New contact message from {c.name}",
        email.layout("Contact form", body, "en"),
        reply_to=c.email,
    )
    if not delivery.get("ok"):
        raise HTTPException(503, "Message saved, but email delivery is temporarily unavailable")
    return {"ok": True}


@router.post("/health-check")
async def health_check(request: Request):
    raw = await read_body(request, CHECK_BYTES + 16 * 1024, CHECK_TOO_BIG)  # the form around the file adds a little

    async def again():
        return {"type": "http.request", "body": raw, "more_body": False}

    async with Request(request.scope, again).form(max_files=1, max_fields=10) as form:
        file = form.get("file")
        if not isinstance(file, UploadFile):
            raise HTTPException(422, {"en": "Choose a file first.", "ar": "اختار ملف أول."})
        data = await file.read()
    if len(data) > CHECK_BYTES:
        raise HTTPException(413, CHECK_TOO_BIG)
    try:
        headers, rows, _ = await asyncio.to_thread(read_table, file.filename or "file.csv", data, max_rows=1000, cut=True)
    except TooLarge as e:
        raise HTTPException(413, CHECK_TOO_BIG) from e
    except Exception as e:
        log.info("Health check couldn't read a file", exc_info=e)
        raise HTTPException(422, {"en": "We couldn't read this file. Try a CSV or Excel file.", "ar": "ما قدرنا نقرأ الملف. جرّب ملف CSV أو Excel."}) from e
    if not headers or not rows:
        raise HTTPException(422, "The file looks empty")
    rows = rows[:1000]
    mapping = {h: m["field"] for h, m in auto_map(headers, rows).items()}
    res = engine.run(headers, rows, mapping)
    await db.execute("insert into health_checks(file_name,row_count,score) values($1,$2,$3)", file.filename, len(rows), res["score_before"]["score"])
    return {
        "file_name": file.filename, "rows": res["rows_before"], "columns": len(headers), "entity": res["entity"],
        "score": res["score_before"]["score"], "projected_score": res["score_after"]["score"],
        "dimensions": res["score_before"]["dimensions"], "dimensions_after": res["score_after"]["dimensions"],
        "issues": [{k: i[k] for k in ("key", "kind", "title_en", "title_ar", "count", "category", "examples")} for i in res["issues"][:12]],
        "fixes_total": len(res["changes"]),
    }
