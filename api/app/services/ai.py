import asyncio
import json
import logging
import os
import re

import httpx

from .. import db
from ..cleaning.fields import FIELDS
from ..config import settings

log = logging.getLogger("idrak.ai")
_client: httpx.AsyncClient | None = None

API = "https://generativelanguage.googleapis.com/v1beta/models"
PRICES = {
    "gemini-3.8-flash": (1.50, 7.50),
    "gemini-3-flash-preview": (0.50, 3.00),
    "gemini-3.5-flash-lite": (0.30, 2.50),
    "gemini-3.1-flash-lite": (0.25, 1.50),
}
THINKING = {"gemini-3-flash-preview": "low", "gemini-3.8-flash": "low"}
FIRST_WORD_S = {"gemini-3-flash-preview": 15, "gemini-3.8-flash": 20}
UNSIGNED = "skip_thought_signature_validator"
BLOCKED = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION"}

try:
    FLASH_QUESTIONS = int(os.getenv("AI_FLASH_QUESTIONS", "5") or 0)
except ValueError:
    FLASH_QUESTIONS = 5

try:
    AI_DAILY_BUDGET_USD = float(os.getenv("AI_DAILY_BUDGET_USD", "3.0") or 0)
except ValueError:
    log.warning("AI_DAILY_BUDGET_USD is not a number; falling back to 3.0")
    AI_DAILY_BUDGET_USD = 3.0

try:
    AI_RESERVE_USD = float(os.getenv("AI_RESERVE_USD", "0.05") or 0)
except ValueError:
    AI_RESERVE_USD = 0.05

_AMMAN_DAY = "(now() at time zone 'Asia/Amman')::date"


async def org_spend_today_usd(org_id) -> float:
    v = await db.fetchval(
        "select coalesce(sum(cost_usd), 0) from ai_usage"
        " where org_id=$1 and created_at > now() - interval '1 day'",
        org_id)
    return float(v or 0)


async def _over_budget_legacy(org_id) -> bool:
    try:
        return await org_spend_today_usd(org_id) >= AI_DAILY_BUDGET_USD
    except Exception:
        log.warning("budget check failed for org %s", org_id)
        return False


async def budget_reserve(org_id) -> bool:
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
        return not await _over_budget_legacy(org_id)


async def budget_release(org_id) -> None:
    if AI_DAILY_BUDGET_USD <= 0:
        return
    try:
        await db.execute(
            f"""update ai_budget_day set spent_usd = greatest(0, spent_usd - $2)
                where org_id=$1 and day = {_AMMAN_DAY}""",
            org_id, AI_RESERVE_USD)
    except Exception:
        pass


async def over_daily_budget(org_id) -> bool:
    if AI_DAILY_BUDGET_USD <= 0:
        return False
    try:
        v = await db.fetchval(
            f"select spent_usd from ai_budget_day where org_id=$1 and day = {_AMMAN_DAY}",
            org_id)
        if v is None:
            return False
        return float(v) >= AI_DAILY_BUDGET_USD
    except Exception:
        return await _over_budget_legacy(org_id)


class AiError(Exception):
    def __init__(self, code: int, detail: str = "", daily: bool = False):
        self.code, self.daily = code, daily
        super().__init__(f"{code} {detail}"[:300])


class Reply:
    def __init__(self, model: str):
        self.model, self.parts, self.finish, self.usage = model, [], "", None

    @property
    def text(self) -> str:
        return "".join(p["text"] for p in self.parts if p.get("text") and not p.get("thought"))

    @property
    def calls(self) -> list[dict]:
        return [p["functionCall"] for p in self.parts if "functionCall" in p]


def client() -> httpx.AsyncClient:
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=10))
    return _client


def lite_models() -> list[str]:
    return [settings.gemini_lite_model, settings.gemini_backup_model]


async def chat_models(org_id=None, user_id=None) -> list[str]:
    try:
        mine = await db.fetchval(
            """insert into ai_usage(org_id, user_id, model, kind, input_tokens, output_tokens, cost_usd)
               select $1, $2, $3, 'flash', 0, 0, 0 where (select count(*) from ai_usage where kind='flash'
                 and created_at >= date_trunc('day', now() at time zone 'America/Los_Angeles') at time zone 'America/Los_Angeles') < $4
               returning true""", org_id, user_id, settings.gemini_flash_model, FLASH_QUESTIONS)
    except Exception:
        log.warning("flash count failed", exc_info=True)
        mine = False
    return [settings.gemini_flash_model, *lite_models()] if mine else lite_models()


def _contents(model: str, contents: list[dict]) -> list[dict]:
    out = []
    for c in contents:
        parts = c["parts"]
        if c.get("model") not in (None, model):
            parts = [{**{k: v for k, v in p.items() if k != "thoughtSignature"},
                      **({"thoughtSignature": UNSIGNED} if "functionCall" in p else {})} for p in parts if not p.get("thought")]
        out.append({"role": c["role"], "parts": parts})
    return out


def _error(code: int, body: str) -> AiError:
    try:
        detail = json.loads(body)["error"]["message"]
    except (ValueError, KeyError, TypeError):
        detail = body
    return AiError(code, re.sub(r"\s+", " ", str(detail)), code == 429 and "PerDay" in body)


def _headers() -> dict:
    return {"x-goog-api-key": settings.gemini_api_key}


async def _stream(model: str, body: dict, on_text) -> Reply:
    reply = Reply(model)
    async with client().stream("POST", f"{API}/{model}:streamGenerateContent", params={"alt": "sse"}, headers=_headers(), json=body) as r:
        if r.status_code != 200:
            raise _error(r.status_code, (await r.aread()).decode("utf-8", "replace"))
        async for line in r.aiter_lines():
            if not line.startswith("data:"):
                continue
            chunk = json.loads(line[5:])
            if "error" in chunk:
                raise AiError(chunk["error"].get("code") or 500, str(chunk["error"].get("message")))
            reply.usage = chunk.get("usageMetadata") or reply.usage
            if (chunk.get("promptFeedback") or {}).get("blockReason"):
                reply.finish = "SAFETY"
            for cand in (chunk.get("candidates") or [])[:1]:
                reply.finish = cand.get("finishReason") or reply.finish
                for part in (cand.get("content") or {}).get("parts") or []:
                    reply.parts.append(part)
                    await on_text("" if part.get("thought") else part.get("text", ""))
    if not reply.finish:
        raise AiError(502, "the answer was cut off")
    if not reply.text and not reply.calls and reply.finish not in BLOCKED:
        raise AiError(502, f"empty answer: {reply.finish}")
    return reply


async def _first_word(model: str, body: dict, on_text) -> Reply:
    limit = FIRST_WORD_S.get(model)
    if not limit:
        return await _stream(model, body, on_text)
    begun = asyncio.Event()

    async def heard(t: str):
        begun.set()
        await on_text(t)
    task = asyncio.create_task(_stream(model, body, heard))
    waiter = asyncio.create_task(begun.wait())
    try:
        await asyncio.wait({task, waiter}, timeout=limit, return_when=asyncio.FIRST_COMPLETED)
        if not task.done() and not begun.is_set():
            raise AiError(504, f"no answer in {limit}s")
        return await task
    finally:
        waiter.cancel()
        if not task.done():
            task.cancel()


async def ask(models: list[str], system: str, contents: list[dict], tools: list[dict], on_text) -> Reply:
    shown = False

    async def heard(t: str):
        nonlocal shown
        if t:
            shown = True
            await on_text(t)
    error: AiError | None = None
    waiting = list(models)
    for turn in range(2):
        again = []
        for model in waiting:
            body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": _contents(model, contents),
                    "generationConfig": {"maxOutputTokens": 16000, "thinkingConfig": {"thinkingLevel": THINKING.get(model, "medium")}}}
            if tools:
                body["tools"] = [{"functionDeclarations": tools}]
            try:
                return await _first_word(model, body, heard)
            except AiError as e:
                error = e
            except (httpx.HTTPError, ValueError) as e:
                error = AiError(503, f"{type(e).__name__} {e}")
            log.warning("gemini %s: %s", model, error)
            if shown:
                raise error
            if (error.code == 429 or error.code >= 500) and not error.daily and model not in FIRST_WORD_S:
                again.append(model)
        waiting = again
        if not waiting or turn:
            break
        await asyncio.sleep(3)
    raise error or AiError(503, "no model")


async def count_tokens(contents: list[dict]) -> int:
    try:
        model = settings.gemini_lite_model
        r = await client().post(f"{API}/{model}:countTokens", headers=_headers(), json={"contents": _contents(model, contents)})
        if r.status_code != 200:
            raise _error(r.status_code, r.text)
        return int(r.json().get("totalTokens") or 0)
    except (AiError, httpx.HTTPError, ValueError) as e:
        log.warning("token count failed: %s", str(e)[:300])
        return 0


def cost_usd(model: str, usage) -> tuple[int, int, float]:
    if not usage:
        return 0, 0, 0.0
    pin, pout = PRICES.get(model, PRICES["gemini-3.8-flash"])
    prompt = usage.get("promptTokenCount") or 0
    cached = usage.get("cachedContentTokenCount") or 0
    out = (usage.get("candidatesTokenCount") or 0) + (usage.get("thoughtsTokenCount") or 0)
    return prompt, out, round(((prompt - cached) * pin + cached * pin * 0.1 + out * pout) / 1e6, 6)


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


async def generate_json(prompt: str, system: str, schema: dict, org_id=None, user_id=None, kind="json", thinking: str = "low", parts=()) -> dict | list | None:
    if not available():
        return None
    body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": [{"role": "user", "parts": [*parts, {"text": prompt}]}],
            "generationConfig": {"maxOutputTokens": 8000, "responseMimeType": "application/json", "responseJsonSchema": schema,
                                 "thinkingConfig": {"thinkingLevel": thinking}}}
    for model in lite_models():
        try:
            r = await client().post(f"{API}/{model}:generateContent", headers=_headers(), json=body)
            if r.status_code != 200:
                raise _error(r.status_code, r.text)
            d = r.json()
            await track(org_id, user_id, model, kind, d.get("usageMetadata"))
            cand = (d.get("candidates") or [{}])[0]
            text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts") or [] if not p.get("thought"))
            if cand.get("finishReason") != "STOP" or not text:
                raise AiError(502, f"json stopped: {cand.get('finishReason')}")
            return json.loads(text)
        except (AiError, httpx.HTTPError, ValueError) as e:
            log.warning("gemini %s failed: %s", model, str(e)[:300])
    return None


def available() -> bool:
    return bool(settings.gemini_api_key)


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
