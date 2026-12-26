import asyncio
import json

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .. import db
from ..auth import Ctx, org_ctx
from ..services import ai as _ai
from ..services import assistant as A
from ..services import cashier

router = APIRouter(prefix="/assistant", tags=["assistant"])


class ChatIn(BaseModel):
    message: str
    session_id: str | None = None
    locale: str = "ar"
    page: dict | None = None


def _sse(event: dict) -> str:
    return f"data: {json.dumps(event, ensure_ascii=False, default=str)}\n\n"


@router.post("/chat")
async def chat(body: ChatIn, ctx: Ctx = Depends(org_ctx)):
    # حدّ التكلفة: نحجز حصّة ونفحص السقف ذرّياً قبل إنشاء الجلسة/الرسالة. لو
    # تجاوز المحلّ سقفه اليومي نردّ برسالة لطيفة بدل تشغيل نموذج مدفوع، فلا
    # يُحفظ طلب مرفوض. الحجز يُحرَّر في نهاية العامل أدناه.
    if not await _ai.budget_reserve(ctx.org_id):
        ar = (body.locale or "ar") == "ar"
        notice = ("وصل محلّك لحدّ استخدام إدراك الذكي مؤقتاً 🙏 جرّب بعد شوي، "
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
        if e.get("type") != "done":
            await q.put(e)

    async def worker():
        try:
            await A.chat(ctx.org_id, ctx.user, ctx.role, body.message[:4000], body.session_id, body.locale, body.page, emit)
        except Exception as e:
            await q.put({"type": "error", "text": str(e)[:300]})
        finally:
            # نحرّر الحجز بعد انتهاء الطلب (نجح أو فشل أو أُلغي)؛ التكلفة
            # الفعلية بقيت مسجّلة على العدّاد عبر ai.track. "done" تُرسل بعده:
            # gen يلغي العامل عند وصولها، فكانت تقطع التحرير ويضيع الحجز.
            await _ai.budget_release(ctx.org_id)
            await q.put({"type": "done"})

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
async def sessions(ctx: Ctx = Depends(org_ctx)):
    return await db.fetch(f"""select s.id, s.title, s.created_at, s.updated_at from chat_sessions s
                              where s.org_id=$1 and s.user_id=$2 and {_readable(ctx)} order by s.updated_at desc limit 30""", ctx.org_id, ctx.user.id)


@router.get("/sessions/{sid}")
async def session(sid: str, ctx: Ctx = Depends(org_ctx)):
    # نضيف s.org_id=$3 حتى تظلّ الجلسة متاحة فقط من المؤسسة التي أُنشئت
    # فيها. بدونه، مستخدم في عدّة مؤسسات يمكنه قراءة جلساته من مؤسسة أخرى
    # بعد إلغاء عضويته منها، لأن user_id وحده ليس كافياً للحدود.
    return await db.fetch(f"""select m.role, m.content, m.events, m.created_at from chat_messages m join chat_sessions s on s.id=m.session_id
                             where s.id=$1 and s.user_id=$2 and s.org_id=$3 and {_readable(ctx)} and m.role in ('user','assistant') order by m.created_at""", sid, ctx.user.id, ctx.org_id)


@router.delete("/sessions/{sid}")
async def delete_session(sid: str, ctx: Ctx = Depends(org_ctx)):
    await db.execute("delete from chat_sessions where id=$1 and user_id=$2 and org_id=$3", sid, ctx.user.id, ctx.org_id)
    return {"ok": True}


@router.get("/screens")
async def screens():
    return {p: {"description": d, "elements": e} for p, (d, e) in A.SCREENS.items()}
