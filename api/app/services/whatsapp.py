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
# The only way to write first: free text is allowed for 24 hours after the customer writes, an approved wording always.
FIRST = "idrak_order_message"
FIRST_BODY = {
    "ar": ("مرحباً، معك {{1}} بخصوص طلبك: {{2}} إذا بدك تعدّل أو تسأل عن الطلب، رد على هالرسالة.", ["بقالة النشامى", "2 كيلو بندورة وربطة خبز، المجموع 3 د.أ"]),
    "en": ("Hello, this is {{1}} about your order: {{2}} To change the order or ask about it, reply to this message.", ["Al-Nashama Market", "2 kg tomatoes and bread, total JD 3"]),
}
MOST_FIRST = 600
MAX_BODY = 1_000_000


class Problem(Exception):
    """`fields` names the connect-form boxes that are wrong, each with its own reason."""

    def __init__(self, en: str, ar: str, code: int | None = None, field: str | None = None, fields: dict | None = None):
        super().__init__(en)
        self.detail, self.code = {"en": en, "ar": ar}, code
        self.fields = fields or ({field: self.detail} if field else {})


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


REASONS = {
    131026: ("This phone number can't receive the message. It may not be on WhatsApp, or its WhatsApp is out of date.",
             "رقم التلفون هاد ما بيقدر يستقبل الرسالة. ممكن ما عليه واتساب، أو نسخة واتساب عنده قديمة."),
    131030: ("You are sending from Meta's test number, and this customer is not on its list. Add and verify their number under WhatsApp → API Setup, or connect your shop's own number.",
             "عم تبعث من رقم Meta التجريبي، وهالزبون مش بقائمته. ضيف رقمه وأكّده من WhatsApp ← API Setup، أو اربط رقم محلك الحقيقي."),
    131021: ("The shop's number and the customer's number are the same.", "رقم المحل ورقم الزبون نفس الرقم."),
    131042: ("Meta stopped the message because of the payment method on your WhatsApp account. Check it in WhatsApp Manager.",
             "Meta وقّفت الرسالة بسبب طريقة الدفع بحساب واتساب تبعك. راجعها من WhatsApp Manager."),
    131037: ("Meta hasn't approved your number's name yet, and until it does, a US 555 number can send only 5 messages in 24 hours. Check the name in WhatsApp Manager, under Phone numbers.",
             "Meta لسا ما وافقت على اسم رقمك، ولحد ما توافق، الرقم الأمريكي (555) بيبعث 5 رسائل بس كل 24 ساعة. شوف حالة الاسم بـ WhatsApp Manager، من Phone numbers."),
    130497: ("Meta doesn't let this WhatsApp account message customers in this country.", "Meta ما بتسمح لحساب واتساب هاد يراسل زبائن بهالبلد."),
    130403: ("Your shop has blocked this customer on WhatsApp.", "محلك حاظر هالزبون على واتساب."),
    **dict.fromkeys((368, 131031), ("Meta has restricted this WhatsApp account. Look for the reason in Meta Business Support Home.",
                                    "Meta مقيّدة حساب واتساب هاد. دوّر على السبب بصفحة Meta Business Support Home.")),
    **dict.fromkeys((131045, 133010), ("The shop's number is not registered for sending yet. Register it in your Meta app.",
                                       "رقم المحل لسا مش مسجّل للإرسال. سجّله من تطبيقك بـ Meta.")),
    133006: ("Meta has not verified this phone number yet. Verify it in WhatsApp Manager first.",
             "Meta لسا ما أكدت رقم التلفون هاد. أكّده أول من WhatsApp Manager."),
    **dict.fromkeys((133008, 133009), ("Too many PIN tries. Wait a while before trying again.",
                                       "محاولات كثيرة للرقم السري. استنى شوي قبل ما تجرّب مرة ثانية.")),
    133016: ("Meta allows 10 registrations in 72 hours for a number, and this one reached the limit. Try again in 3 days.",
             "Meta بتسمح بـ10 تسجيلات للرقم كل 72 ساعة، وهالرقم وصل الحد. جرّب بعد 3 أيام."),
    **dict.fromkeys((131000, 131016, 131057), ("WhatsApp had a problem on its side. Try sending again in a few minutes.",
                                               "صار خلل عند واتساب نفسه. جرّب تبعث مرة ثانية بعد كم دقيقة.")),
}


def _refusal(status: int, error: dict) -> Problem:
    code = error.get("code")
    said = str(error.get("message") or "")[:200]
    if code == 190 or status == 401:
        return Problem("WhatsApp no longer accepts the access token. Connect the number again with a new one.",
                       "واتساب ما عاد يقبل رمز الدخول. اربط الرقم من جديد برمز جديد.", 190, field="token")
    if code == 100 and "appsecret_proof" in said:
        return Problem("The app secret doesn't belong to the same Meta app as the access token.",
                       "سر التطبيق مش لنفس تطبيق Meta اللي طلع منه رمز الدخول.", code, field="app_secret")
    if code == 133005:
        return Problem("This is not the number's PIN. You can change the PIN in WhatsApp Manager, under Two-step verification.",
                       "هاد مش الرقم السري لهالرقم. بتقدر تغيّره من WhatsApp Manager، من Two-step verification.", code, field="pin")
    if code == 131047:
        return Problem("More than 24 hours passed since the customer wrote, so WhatsApp only lets you answer from your phone.",
                       "مرّ أكثر من 24 ساعة على رسالة الزبون، فواتساب بيسمح بالرد من تلفونك بس.", code)
    if code in (132000, 132001, 132007, 132015):
        return Problem("WhatsApp has not approved Idrak's notice message for your number yet. This usually takes up to a day.",
                       "واتساب لسا ما وافق على رسالة التنبيه لرقمك. عادةً بتاخد لحد يوم.", code)
    if code in REASONS:
        return Problem(*REASONS[code], code)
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
    return await _offer(waba_id, creds, NOTICE, NOTICE_BODY)


async def _offer_first(waba_id: str, creds: dict) -> str:
    state = await notice_status(waba_id, creds, FIRST)
    return await _offer(waba_id, creds, FIRST, FIRST_BODY) if state == "MISSING" else state


async def _offer(waba_id: str, creds: dict, name: str, bodies: dict) -> str:
    states = []
    for lang, (text, example) in bodies.items():
        try:
            r = await call("POST", f"{waba_id}/message_templates", creds, body={
                "name": name, "language": lang, "category": "UTILITY",
                "components": [{"type": "BODY", "text": text, "example": {"body_text": [example]}}]})
            states.append(str(r.get("status") or "PENDING"))
        except Problem:
            states.append("")
    return next((s for s in states if s), "") or await notice_status(waba_id, creds, name)


async def notice_status(waba_id: str, creds: dict, name: str = NOTICE) -> str:
    try:
        r = await call("GET", f"{waba_id}/message_templates", creds, params={"name": name, "fields": "name,status,language"})
    except Problem:
        return "MISSING"
    found = [str(t.get("status")) for t in r.get("data") or [] if t.get("name") == name]
    return "APPROVED" if "APPROVED" in found else (found[0] if found else "MISSING")


def _wrong_fields(phone_number_id: str, waba_id: str, token: str, app_secret: str) -> dict:
    """What is wrong in each box, judged only by what can't be right whatever Meta says."""
    wrong = {}

    def say(field, en, ar):
        wrong[field] = {"en": en, "ar": ar}

    is_secret = re.compile(r"(?=.*[a-fA-F])[0-9a-fA-F]{32}").fullmatch
    secret_here = ("This looks like the app secret, not an ID. The ID is digits only, under WhatsApp → API Setup.",
                   "هاد شكله سر التطبيق، مش معرّف. المعرّف أرقام بس، وبتلاقيه بـ WhatsApp ← API Setup.")
    if re.fullmatch(r"(\+|0)[\d()\-]*", phone_number_id):
        say("phone_number_id", "This is the phone number itself. We need its ID, a different number shown as “Phone number ID” under WhatsApp → API Setup.",
            "هاد رقم التلفون نفسه. المطلوب المعرّف تبعه، وهو رقم ثاني مكتوب جنبه Phone number ID بـ WhatsApp ← API Setup.")
    elif is_secret(phone_number_id):
        say("phone_number_id", *secret_here)
    elif not re.fullmatch(r"[0-9]{5,32}", phone_number_id):
        say("phone_number_id", "The phone number ID is digits only. Copy it from WhatsApp → API Setup.",
            "معرّف رقم الهاتف أرقام بس. انسخه من WhatsApp ← API Setup.")
    if is_secret(waba_id):
        say("waba_id", *secret_here)
    elif not re.fullmatch(r"[0-9]{5,32}", waba_id):
        say("waba_id", "The WhatsApp Business account ID is digits only. Copy it from WhatsApp → API Setup.",
            "معرّف حساب واتساب للأعمال أرقام بس. انسخه من WhatsApp ← API Setup.")
    elif waba_id == phone_number_id:
        say("waba_id", "This is the same value as the phone number ID. The account ID is a different number.",
            "هاي نفس قيمة معرّف رقم الهاتف. معرّف الحساب رقم ثاني.")
    if re.search(r"\s", token) or not token.isascii():
        say("token", "The access token has a space or a character that doesn't belong. Copy it again.", "رمز الدخول فيه فراغ أو حرف غريب. انسخه مرة ثانية.")
    elif len(token) < 40:
        say("token", f"The access token is much longer than this; only {len(token)} characters are here. Copy all of it.",
            f"رمز الدخول أطول من هيك بكثير، والموجود هون {len(token)} خانة بس. انسخه كامل.")
    if len(app_secret) != 32:
        say("app_secret", f"The app secret is 32 characters; {len(app_secret)} are here. Copy it from App settings → Basic.",
            f"سر التطبيق 32 خانة، والموجود هون {len(app_secret)}. انسخه من App settings ← Basic.")
    elif not re.fullmatch(r"[0-9a-fA-F]{32}", app_secret):
        say("app_secret", "The app secret is only digits and the letters a to f. Copy it again from App settings → Basic.",
            "سر التطبيق أرقام وحروف من a لـ f بس. انسخه مرة ثانية من App settings ← Basic.")
    return wrong


async def _ask_about(field: str, en: str, ar: str, *args, **kw) -> dict:
    """A Graph call that reads one of the pasted IDs: a refusal is reported on the box it is about."""
    try:
        return await call(*args, **kw)
    except Problem as e:
        if e.code == 190:
            raise Problem("Meta doesn't accept this access token. It may have expired or not been copied fully.",
                          "Meta ما قبلت رمز الدخول هاد. ممكن خلصت مدته أو ما انتسخ كامل.", 190, field="token") from None
        if e.code == 10 or 200 <= (e.code or 0) < 300:
            raise Problem("The access token is missing a permission. It needs whatsapp_business_management and whatsapp_business_messaging.",
                          "رمز الدخول ناقصه صلاحية. لازم يكون معه whatsapp_business_management و whatsapp_business_messaging.", e.code, field="token") from None
        if e.code == 100 and not e.fields:
            raise Problem(en, ar, 100, field=field) from None
        raise


async def connect(org_id, user_id, *, phone_number_id: str, waba_id: str, token: str, app_secret: str) -> dict:
    phone_number_id, waba_id = clean_text(phone_number_id).replace(" ", ""), clean_text(waba_id).replace(" ", "")
    creds = {"token": token.strip(), "app_secret": app_secret.strip()}
    wrong = _wrong_fields(phone_number_id, waba_id, **creds)
    if len(wrong) == 1:
        (only,) = wrong.values()
        raise Problem(only["en"], only["ar"], fields=wrong)
    if wrong:
        raise Problem(f"{len(wrong)} boxes need fixing. Each one says what is wrong.",
                      f"في {len(wrong)} خانات بدها تصليح. مكتوب تحت كل وحدة شو الغلط فيها.", fields=wrong)
    sealed = seal(**creds)
    taken = await db.fetchval("select 1 from whatsapp_connections where phone_number_id=$1 and org_id<>$2", phone_number_id, org_id)
    if taken:
        raise Problem("This WhatsApp number is already connected to another business.", "رقم الواتساب هاد مربوط بمشروع ثاني.", field="phone_number_id")
    info = await _ask_about("phone_number_id",
                            "Meta has no phone number with this ID that your access token can see. Check the ID, and that the token is from the same app.",
                            "Meta ما لقت رقم هاتف بهالمعرّف بيقدر رمز الدخول يشوفه. تأكد من المعرّف، وإن الرمز من نفس التطبيق.",
                            "GET", phone_number_id, creds, params={"fields": "display_phone_number,verified_name"})
    await _ask_about("waba_id",
                     "Meta has no WhatsApp account with this ID that your access token can see. Check the ID, and that the token is from the same app.",
                     "Meta ما لقت حساب واتساب بهالمعرّف بيقدر رمز الدخول يشوفه. تأكد من المعرّف، وإن الرمز من نفس التطبيق.",
                     "POST", f"{waba_id}/subscribed_apps", creds)
    notice = await _offer_notice(waba_id, creds)
    await _offer_first(waba_id, creds)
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


BLOCKED_AT = {"PHONE_NUMBER": ("the phone number", "رقم واتساب"), "WABA": ("the WhatsApp account", "حساب واتساب"),
              "BUSINESS": ("the whole Meta business", "البزنس كله عند Meta"), "APP": ("the Meta app", "تطبيق Meta")}


async def _blocked(conn: dict, creds: dict) -> Problem | None:
    """Meta can read the number and still refuse to send from it. Its own health report says so, where, and why.

    The same report covers calls (SIP), and a part that sends fine can still list an error about them."""
    try:
        health = _dict((await call("GET", conn["phone_number_id"], creds, params={"fields": "health_status"})).get("health_status"))
    except Problem:
        return None
    if health.get("can_send_message") != "BLOCKED":
        return None
    en, ar, first = [], [], None
    for part in _dicts(health.get("entities")):
        if part.get("can_send_message") != "BLOCKED":
            continue
        where = BLOCKED_AT.get(part.get("entity_type"), ("the account", "الحساب"))
        en.append(f"Meta is blocking messages at {where[0]}.")
        ar.append(f"Meta مانعة الرسائل من {where[1]}.")
        for e in _dicts(part.get("errors")):
            said = " ".join(str(e.get(k) or "") for k in ("error_description", "possible_solution")).strip()[:400]
            if re.search(r"\bSIP\b", said):
                continue
            code = e.get("error_code")
            first = first or code
            known = REASONS.get(code, ("", ""))
            en.append(f"{known[0]} Meta says: {said} ({code})".strip())
            ar.append(f"{known[1]} Meta بتقول: {said} ({code})".strip())
    return Problem(" ".join(en) or "Meta is not letting this number send messages, and didn't say why.",
                   " ".join(ar) or "Meta ما عم تسمح لهالرقم يبعث رسائل، وما حكت السبب.", first)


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
    await _offer_first(conn["waba_id"], creds)
    blocked = await _blocked(conn, creds)
    row = await db.fetchrow(
        """update whatsapp_connections set display_phone=$2, verified_name=$3, notice_status=$4, last_error=null,
             status=case when webhook_verified_at is null then 'waiting' else 'active' end, updated_at=now() where id=$1 returning *""",
        conn["id"], str(info.get("display_phone_number") or "")[:40], str(info.get("verified_name") or "")[:120], notice)
    if blocked:
        raise blocked
    return row


async def name_state(conn: dict) -> dict:
    """The name customers see and how Meta's review of a change stands. `stage` is None when Meta doesn't say."""
    creds = unseal(conn)

    async def ask(fields):
        return await call("GET", conn["phone_number_id"], creds, params={"fields": fields})
    try:
        try:
            info = await ask("verified_name,name_status,new_display_name,new_name_status")
        except Problem as e:
            if e.code != 100:
                raise
            info = await ask("verified_name")  # Meta doesn't give the review fields to every app.
    except Problem as e:
        if e.code == 190:
            await _broken(conn["id"], e)
        raise
    new = str(info.get("new_display_name") or "")[:120]
    status = info.get("new_name_status") if new else info.get("name_status")
    stage = {"PENDING_REVIEW": "pending", "DECLINED": "declined", "APPROVED": "approved", "AVAILABLE_WITHOUT_REVIEW": "approved"}.get(status)
    return {"name": str(info.get("verified_name") or "")[:120], "new_name": new, "stage": stage}


async def activate_name(conn: dict, pin: str) -> dict:
    """Meta shows an approved new name only after the number is registered again, with its two-step PIN."""
    pin = clean_text(pin).replace(" ", "")
    if not re.fullmatch(r"[0-9]{6}", pin):
        raise Problem("The PIN is 6 digits.", "الرقم السري 6 أرقام.", field="pin")
    stage = (await name_state(conn))["stage"]
    if stage == "pending":
        raise Problem("Meta is still reviewing the new name. Try again after it is approved.", "Meta لسا بتراجع الاسم الجديد. جرّب بعد ما توافق عليه.")
    if stage == "declined":
        raise Problem("Meta declined this name. Change it in WhatsApp Manager and wait for approval.",
                      "Meta رفضت هالاسم. غيّره من WhatsApp Manager واستنى الموافقة.")
    await call("POST", f"{conn['phone_number_id']}/register", unseal(conn), body={"messaging_product": "whatsapp", "pin": pin})
    try:
        name = (await name_state(conn))["name"]
    except Problem:
        name = ""  # The registration went through; the name is read again at the next check.
    return await db.fetchrow("update whatsapp_connections set verified_name=coalesce(nullif($2,''),verified_name), updated_at=now() where id=$1 returning *",
                             conn["id"], name)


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


def first_words(shop: dict) -> dict:
    """What a customer who hasn't written reads, with {{2}} left where the shop's own words go."""
    names = {"ar": shop["name_ar"] or shop["name"], "en": shop["name"]}
    return {lang: text.replace("{{1}}", " ".join(str(names[lang]).split())[:100]) for lang, (text, _) in FIRST_BODY.items()}


async def send_first(conn: dict, phone, shop: dict, text: str) -> tuple[str | None, str]:
    """Writes to a customer first. Returns Meta's id for the message and the words the customer got."""
    to, said = number(phone), " ".join(text.split())
    if not to:
        raise Problem("The phone number is not complete.", "رقم التلفون مش كامل.")
    if len(said) > MOST_FIRST:
        raise Problem(f"A first message can hold {MOST_FIRST} characters. Shorten it.", f"أول رسالة بتوسع {MOST_FIRST} حرف. اختصرها شوي.")
    lang = "ar" if re.search(r"[\u0600-\u06FF]", said) else "en"
    name = " ".join(str((shop["name_ar"] if lang == "ar" else None) or shop["name"]).split())[:100]
    try:
        wa_id = await _send(conn, {"to": to, "type": "template", "template": {
            "name": FIRST, "language": {"code": lang},
            "components": [{"type": "body", "parameters": [{"type": "text", "text": v} for v in (name, said)]}]}})
    except Problem as e:
        if e.code not in (132001, 132015):
            raise
        state = await _offer_first(conn["waba_id"], unseal(conn))
        if state == "REJECTED":
            raise Problem("Meta declined the wording Idrak uses to write first. Ask the customer to write to your number, then answer here.",
                          "Meta رفضت صيغة أول رسالة تبع إدراك. خلّي الزبون يراسل رقمك، وبعدها رد عليه من هون.", e.code) from None
        if e.code == 132015:
            raise Problem("Meta paused first messages from your number for now. Ask the customer to write to your number, then answer here.",
                          "Meta موقّفة أول رسالة من رقمك مؤقتاً. خلّي الزبون يراسل رقمك، وبعدها رد عليه من هون.", e.code) from None
        raise Problem("Not sent. Meta must approve the first-message wording once for your number, usually within a day. Try again after that.",
                      "ما انبعثت. لازم Meta توافق مرة وحدة على صيغة أول رسالة لرقمك، عادةً خلال يوم. جرّب بعدها.", e.code) from None
    return wa_id, first_words(shop)[lang].replace("{{2}}", said)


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


def _values(payload: dict, phone_number_id: str):
    for entry in _dicts(payload.get("entry")):
        for change in _dicts(entry.get("changes")):
            v = _dict(change.get("value"))
            if change.get("field") == "messages" and str(_dict(v.get("metadata")).get("phone_number_id")) == phone_number_id:
                yield v


def news(payload: dict, phone_number_id: str) -> list[dict]:
    """What became of the messages we sent. Meta accepts a message first and only says here whether it arrived."""
    out = []
    for v in _values(payload, phone_number_id):
        for s in _dicts(v.get("statuses")):
            state = {"played": "read"}.get(s.get("status"), s.get("status"))
            if not s.get("id") or state not in ("sent", "delivered", "read", "failed"):
                continue
            e = next(iter(_dicts(s.get("errors"))), {}) if state == "failed" else {}
            said = str(_dict(e.get("error_data")).get("details") or e.get("title") or e.get("message") or "")
            out.append({"wa_id": str(s["id"])[:200], "state": state, "code": e.get("code") if isinstance(e.get("code"), int) else None,
                        "note": said[:300] or None})
    return out


async def note_news(org_id, n: dict) -> None:
    """News can come late, twice, or before the answer itself is saved, so it only ever moves forward.
    A message that arrived stays arrived: Meta says a failure is sometimes reported next to a success."""
    await db.execute(
        """insert into whatsapp_messages(org_id,wa_id,direction,delivery,delivery_code,delivery_note) values($1,$2,'out',$3,$4,$5)
           on conflict (org_id,wa_id) do update set delivery=excluded.delivery, delivery_code=excluded.delivery_code, delivery_note=excluded.delivery_note
           where whatsapp_messages.direction='out'
             and array_position(array['accepted','sent','failed','delivered','read'], excluded.delivery)
               > coalesce(array_position(array['accepted','sent','failed','delivered','read'], whatsapp_messages.delivery), 0)""",
        org_id, n["wa_id"], n["state"], n["code"], n["note"])


def why_failed(code: int | None, note: str | None) -> dict:
    if not code and not note:
        return {"en": "WhatsApp didn't say why.", "ar": "واتساب ما حكى السبب."}
    why = _refusal(0, {"code": code, "message": note}).detail
    said = note if note and note not in why["en"] else ""
    if said:
        why = {"en": f"{why['en']} Meta says: {said}", "ar": f"{why['ar']} Meta بتقول: {said}"}
    return {k: f"{v} ({code})" for k, v in why.items()} if code else why


def incoming(payload: dict, phone_number_id: str) -> list[dict]:
    out = []
    for v in _values(payload, phone_number_id):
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
