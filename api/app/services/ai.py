import json
import logging
import os

import anthropic

from .. import db
from ..cleaning.fields import FIELDS
from ..config import settings

log = logging.getLogger("idrak.ai")
_client: anthropic.AsyncAnthropic | None = None

PRICES = {
    "claude-opus-5-5": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-haiku-5-5": (0.10, 0.50),
    "claude-opus-4-8": (5.00, 25.00),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# سقف تكلفة الذكاء الاصطناعي لكل مؤسسة في اليوم (توقيت عمّان، بالدولار). يمنع
# عضواً واحداً من تضخيم فاتورة الذكاء الاصطناعي. مطبَّق عبر عدّاد ذرّي في جدول
# ai_budget_day (migration 006): الحجز والفحص بجملة واحدة ذرّية فلا تتجاوز
# الدفعات المتزامنة السقف. يصمد عبر نسخ Serverless. 0 = تعطيل الحدّ.
try:
    AI_DAILY_BUDGET_USD = float(os.getenv("AI_DAILY_BUDGET_USD", "3.0") or 0)
except ValueError:
    # قيمة بيئة غير رقمية يجب ألا تُسقط إقلاع الخدمة كلها (النشر تلقائي
    # للإنتاج). نرجع للافتراضي مع تحذير بدل تعطيل الـAPI بالكامل.
    log.warning("AI_DAILY_BUDGET_USD is not a number; falling back to 3.0")
    AI_DAILY_BUDGET_USD = 3.0

# مبلغ الحجز المؤقّت لكل طلب قيد التنفيذ. يجعل الطلبات المتزامنة ترى بعضها
# فتُرفَض عند بلوغ السقف، ثم يُحرَّر عند انتهاء الطلب بينما تبقى التكلفة
# الفعلية مسجّلة. قيمة صغيرة تكفي لعدّة محادثات نموذجية.
try:
    AI_RESERVE_USD = float(os.getenv("AI_RESERVE_USD", "0.05") or 0)
except ValueError:
    AI_RESERVE_USD = 0.05

# مفتاح اليوم للعدّاد: تاريخ عمّان الحالي.
_AMMAN_DAY = "(now() at time zone 'Asia/Amman')::date"


async def org_spend_today_usd(org_id) -> float:
    """مجموع تكلفة الذكاء الاصطناعي لهذه المؤسسة في آخر ٢٤ ساعة (المسار القديم)."""
    v = await db.fetchval(
        "select coalesce(sum(cost_usd), 0) from ai_usage"
        " where org_id=$1 and created_at > now() - interval '1 day'",
        org_id)
    return float(v or 0)


async def _over_budget_legacy(org_id) -> bool:
    """فحص تقريبي قديم على ai_usage، يُستخدم كتراجع لو جدول العدّاد غير موجود."""
    try:
        return await org_spend_today_usd(org_id) >= AI_DAILY_BUDGET_USD
    except Exception:
        # فشل الاستعلام لا يجوز أن يمنع المستخدم الشرعي: نفشل مفتوحاً.
        log.warning("budget check failed for org %s", org_id)
        return False


async def budget_reserve(org_id) -> bool:
    """يحجز حصّة ويفحص السقف ذرّياً. True = مسموح بالمتابعة، False = تجاوز.

    الجملة الواحدة ترفع المنفَق بمقدار الحجز فقط إذا كان المنفَق الحالي تحت
    السقف؛ الطلبات المتزامنة تتسلسل على قفل صفّ (org_id, day) فلا تمرّ كلها.
    """
    if AI_DAILY_BUDGET_USD <= 0:
        return True
    try:
        row = await db.fetchrow(
            f"""insert into ai_budget_day(org_id, day, spent_usd)
                values($1, {_AMMAN_DAY}, $2)
                on conflict (org_id, day) do update
                  set spent_usd = ai_budget_day.spent_usd + $2, updated_at = now()
                  where ai_budget_day.spent_usd < $3
                returning spent_usd""",
            org_id, AI_RESERVE_USD, AI_DAILY_BUDGET_USD)
        return row is not None
    except Exception:
        # جدول العدّاد غير موجود (migration لم تُطبَّق بعد) أو خطأ DB:
        # نرجع للفحص التقريبي حتى لا يُعطَّل الحدّ ولا نمنع مستخدماً شرعياً.
        return not await _over_budget_legacy(org_id)


async def budget_release(org_id) -> None:
    """يحرّر الحجز بعد انتهاء الطلب (التكلفة الفعلية سُجّلت عبر track)."""
    if AI_DAILY_BUDGET_USD <= 0:
        return
    try:
        await db.execute(
            f"""update ai_budget_day set spent_usd = greatest(0, spent_usd - $2)
                where org_id=$1 and day = {_AMMAN_DAY}""",
            org_id, AI_RESERVE_USD)
    except Exception:
        # تسرّب حجز نادر يجعل الحدّ يُفعَّل أبكر بقليل (اتجاه آمن) ويُصفَّر غداً.
        pass


async def over_daily_budget(org_id) -> bool:
    """هل بلغت المؤسسة سقف اليوم؟ يُقرأ من العدّاد، مع تراجع للمسار القديم."""
    if AI_DAILY_BUDGET_USD <= 0:
        return False
    try:
        v = await db.fetchval(
            f"select spent_usd from ai_budget_day where org_id=$1 and day = {_AMMAN_DAY}",
            org_id)
        if v is None:  # لا صفّ لليوم بعد → لم يُنفَق شيء
            return False
        return float(v) >= AI_DAILY_BUDGET_USD
    except Exception:
        return await _over_budget_legacy(org_id)


def client() -> anthropic.AsyncAnthropic:
    global _client
    if _client is None:
        _client = anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key, max_retries=3, timeout=120)
    return _client


def cost_usd(model: str, usage) -> tuple[int, int, float]:
    if not usage:
        return 0, 0, 0.0
    pin, pout = PRICES.get(model, PRICES["claude-opus-5-5"])
    fresh = getattr(usage, "input_tokens", 0) or 0
    written = getattr(usage, "cache_creation_input_tokens", 0) or 0
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    cost = (fresh * pin + written * pin * 1.25 + read * pin * 0.05 + out * pout) / 1e6
    return fresh + written + read, out, round(cost, 6)


async def track(org_id, user_id, model, kind, usage) -> None:
    try:
        it, ot, cost = cost_usd(model, usage)
        await db.execute("insert into ai_usage(org_id,user_id,model,kind,input_tokens,output_tokens,cost_usd) values($1,$2,$3,$4,$5,$6,$7)",
                         org_id, user_id, model, kind, it, ot, cost)
        if cost and org_id:
            await db.execute(
                f"""insert into ai_budget_day(org_id, day, spent_usd) values($1, {_AMMAN_DAY}, $2)
                    on conflict (org_id, day) do update
                      set spent_usd = ai_budget_day.spent_usd + $2, updated_at = now()""",
                org_id, cost)
    except Exception:
        log.warning("ai usage tracking failed", exc_info=True)


async def generate_json(prompt: str, system: str, schema: dict, org_id=None, user_id=None, kind="json",
                        model: str | None = None, effort: str = "low", max_tokens: int = 8000) -> dict | list | None:
    if not available():
        return None
    model = model or settings.ai_model
    try:
        r = await client().messages.create(
            model=model, max_tokens=max_tokens, system=system,
            messages=[{"role": "user", "content": prompt}],
            output_config={"effort": effort, "format": {"type": "json_schema", "schema": schema}})
        await track(org_id, user_id, model, kind, r.usage)
        if r.stop_reason != "end_turn":
            log.warning("claude %s json stopped: %s", model, r.stop_reason)
            return None
        text = next((b.text for b in r.content if b.type == "text"), None)
        return json.loads(text) if text else None
    except Exception as e:
        log.warning("claude %s failed: %s", model, str(e)[:300])
        return None


def available() -> bool:
    return bool(settings.anthropic_api_key)


MAPPING_SYSTEM = f"""You are the referee for spreadsheet column mapping at Idrak, for Jordanian small businesses
(Arabic, English or mixed headers). Rules already read the column names and values; you judge only the columns in "judge".
For each one, decide which Idrak field it holds from its header AND its sample values (some digits are masked with x).
Allowed fields: {", ".join(FIELDS)}. Use null when no field fits.
"current_guess" is the rules' guess (null = none) and "value_check" says what the values look like. If the current guess is right, return it.
Fields used in "already_mapped" are taken: never return them. Use each field at most once.
confidence: 0.9 or more only when header and values clearly agree; 0.5 or less when unsure.
Return "columns": one entry per judged header with "header", "field" (a field name, or null), "confidence" (0..1) and "reason" (at most 12 words, English)."""

MAPPING_SCHEMA = {
    "type": "object",
    "properties": {"columns": {"type": "array", "items": {
        "type": "object",
        "properties": {"header": {"type": "string"}, "field": {"anyOf": [{"type": "string"}, {"type": "null"}]},
                       "confidence": {"type": "number"}, "reason": {"type": "string"}},
        "required": ["header", "field", "confidence", "reason"], "additionalProperties": False}}},
    "required": ["columns"], "additionalProperties": False,
}


async def map_columns(judge: dict[str, dict], decided: dict[str, str], org_id=None, user_id=None) -> dict | None:
    """Referee the columns in `judge` ({header: {"samples", "current_guess", "value_check"}}).

    `decided` ({header: field}) are settled columns; their fields are off limits.
    Returns {header: {"field", "confidence", "reason"}} or None. The call is
    tracked like every other (track -> ai_usage + ai_budget_day).
    """
    prompt = json.dumps({"judge": judge, "already_mapped": decided}, ensure_ascii=False)
    res = await generate_json(prompt, MAPPING_SYSTEM, MAPPING_SCHEMA, org_id, user_id, "mapping")
    if not isinstance(res, dict) or not isinstance(res.get("columns"), list):
        return None
    out = {}
    for c in res["columns"]:
        h = c.get("header")
        if h in judge:
            out[h] = {"field": c.get("field"), "confidence": c.get("confidence", 0), "reason": c.get("reason", "")}
    return out
