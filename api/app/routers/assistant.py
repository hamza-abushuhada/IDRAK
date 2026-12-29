import asyncio
import json
import logging

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import db, paging
from ..auth import Ctx, org_ctx
from ..services import ai as _ai
from ..services import assistant as A
from ..services import attachments, cashier

router = APIRouter(prefix="/assistant", tags=["assistant"])
log = logging.getLogger(__name__)


class FileIn(BaseModel):
    name: str
    data: str
    earlier: bool = False


class ChatIn(BaseModel):
    message: str
    session_id: str | None = None
    locale: str = "ar"
    page: dict | None = None
    files: list[FileIn] = []


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@router.post("/chat")
async def chat(body: ChatIn, ctx: Ctx = Depends(org_ctx)):
    try:
        files = await asyncio.to_thread(attachments.read_all, [(f.name, f.data) for f in body.files])
    except attachments.BadFile as e:
        raise HTTPException(422, e.detail) from None
    for f, sent in zip(files, body.files):
        f["earlier"] = sent.earlier
    if not await _ai.budget_reserve(ctx.org_id):
        ar = (body.locale or "ar") == "ar"
        notice = ("وصل محلّك لحدّ استخدام مساعد إدراك مؤقتاً 🙏 جرّب بعد شوي، "
                  "أو تواصل معنا لرفع الحد.") if ar else \
                 ("Your shop hit the AI usage limit for now 🙏 Please try again "
                  "later, or contact us to raise it.")

        async def limited():
            yield _sse({"type": "text", "delta": notice})
            yield _sse({"type": "done"})

        return StreamingResponse(limited(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    q: asyncio.Queue = asyncio.Queue()

    async def emit(e: dict):
        await q.put(e)

    async def worker():
        try:
            await A.chat(ctx.org_id, ctx.user, ctx.role, body.message[:4000], body.session_id, body.locale, body.page, emit, files)
        except Exception:
            log.exception("The assistant stopped")
            await q.put({"type": "error", "text": "صار خطأ عنا. جرّب مرة ثانية." if (body.locale or "ar") == "ar" else "Something went wrong on our side. Try again."})
            await q.put({"type": "done"})
        finally:
            await _ai.budget_release(ctx.org_id)

    task = asyncio.create_task(worker())

    async def gen():
        try:
            while True:
                e = await q.get()
                yield _sse(e)
                if e.get("type") == "done":
                    break
        finally:
            if not task.done():
                task.cancel()

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


def _readable(ctx: Ctx) -> str:
    return cashier.OWN_CHATS if cashier.is_limited(ctx.role) else "true"


@router.get("/sessions")
async def sessions(offset: int = 0, limit: int = paging.PAGE, ctx: Ctx = Depends(org_ctx)):
    start, size = paging.bounds(offset, limit)
    mine = f"from chat_sessions s where s.org_id=$1 and s.user_id=$2 and {_readable(ctx)}"
    total, items = await asyncio.gather(
        db.fetchval(f"select count(*) {mine}", ctx.org_id, ctx.user.id),
        db.fetch(f"select s.id, s.title, s.created_at, s.updated_at {mine} order by s.updated_at desc, s.id offset $3 limit $4",
                 ctx.org_id, ctx.user.id, start, size))
    return {"total": total, "items": items}


@router.get("/sessions/{sid}")
async def session(sid: str, ctx: Ctx = Depends(org_ctx)):
    return await db.fetch(f"""select m.role, m.content, m.events, m.created_at from chat_messages m join chat_sessions s on s.id=m.session_id
                             where s.id=$1 and s.user_id=$2 and s.org_id=$3 and {_readable(ctx)} and m.role in ('user','assistant') order by m.created_at""", sid, ctx.user.id, ctx.org_id)


@router.delete("/sessions/{sid}")
async def delete_session(sid: str, ctx: Ctx = Depends(org_ctx)):
    await db.execute("delete from chat_sessions where id=$1 and user_id=$2 and org_id=$3", sid, ctx.user.id, ctx.org_id)
    return {"ok": True}
