import html
import logging

from .. import db
from ..config import settings
from . import email, whatsapp
from . import insights as I
from . import salesnet as N

log = logging.getLogger("idrak.alerts")

EVERY = "1 hour"
REMIND_AFTER = "7 days"
UNITS = {"daily_sales_drop_pct": ("{}%", "{}%"), "discount_rate_pct": ("{}%", "{}%"), "revenue_below": ("JD {}", "{} د.أ"),
         "stock_below_reorder": ("{} products", "{} صنف"), "expiring_items": ("{} batches", "{} دفعة")}


async def evaluate(org_id: str, rule: dict) -> dict:
    end = await I.data_end(org_id)
    m, val = rule["metric"], None
    if m == "stock_below_reorder":
        val = await db.fetchval(f"select count(distinct p.id) from inventory_levels il join products p on p.id=il.product_id where il.org_id=$1 and p.is_active and {N.AT_REORDER_LEVEL}", org_id)
    elif m == "daily_sales_drop_pct":
        r = await db.fetchrow(f"""select sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at)=$2) y,
            sum({N.NET_SALE}*{N.SIGN}) filter (where amman_date(s.sold_at) between $2::date - 28 and $2::date - 1)/28.0 avg
            from sales s where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at) >= $2::date - 28""", org_id, end)
        val = round(100 * (r["avg"] - (r["y"] or 0)) / r["avg"], 1) if r["avg"] else 0
    elif m == "discount_rate_pct":
        val = await db.fetchval(f"""select round(sum({N.SALE_DISCOUNT})/nullif(sum({N.NET_SALE}+{N.SALE_DISCOUNT}),0)*100, 2) from sales s where s.org_id=$1 and s.status='completed' and amman_date(s.sold_at) > $2::date - 7""", org_id, end) or 0
    elif m == "expiring_items":
        val = await db.fetchval(f"select count(*) from inventory_batches ib where ib.org_id=$1 and {N.BATCH_LEFT}>0 and ib.expiry_date <= $2::date + 7", org_id, I.today())
    elif m == "revenue_below":
        val = await db.fetchval(f"select coalesce(sum({N.NET_SALE}*{N.SIGN}),0) from sales s where s.org_id=$1 and {N.COUNTED} and amman_date(s.sold_at)=$2", org_id, end)
    thr = rule["threshold"]
    trig = val is not None and ((val > thr) if rule["operator"] == ">" else (val < thr))
    return {**rule, "current": val, "triggered": trig}


def reading(rule: dict, value, locale: str) -> str:
    en, ar = UNITS.get(rule["metric"], ("{}", "{}"))
    shown = f"{round(float(value), 3):,.3f}".rstrip("0").rstrip(".")
    return (ar if locale == "ar" else en).format(shown)


async def _tell(org_id: str, rule: dict, locale: str) -> dict:
    await db.execute("insert into notifications(org_id,kind,title,link) values($1,'alert',$2,'/app/notifications?tab=rules')", org_id, f"{rule['name']}: {rule['current']}")
    await db.execute("update alert_rules set last_triggered_at=now(), is_firing=true where id=$1", rule["id"])
    ways, sent, ar = str(rule["channel"]).split(","), {}, locale == "ar"
    now, limit = (reading(rule, rule[k], locale) for k in ("current", "threshold"))
    if "email" in ways:
        to = await db.fetchval("""select u.email from auth.users u join memberships m on m.user_id=u.id and m.org_id=$2
                                  where u.id=$1 and m.role in ('accountant','manager','owner') and u.email not like '%.example.com'""", rule["created_by"], org_id) if rule["created_by"] else None
        if to:
            res = await email.send(to, f"{'تنبيه إدراك' if ar else 'Idrak alert'}: {rule['name']}", email.layout(
                html.escape(rule["name"]), f"<p>{'القيمة هلأ' if ar else 'Now'}: <b>{html.escape(now)}</b></p><p>{'الحد اللي حطيته' if ar else 'Your limit'}: {html.escape(limit)}</p>",
                locale, ("افتح التنبيهات" if ar else "Open alerts", f"{settings.web_url}/{locale}/app/notifications?tab=rules")))
            sent["email"] = bool(res.get("ok"))
    if "whatsapp" in ways:
        shop = await db.fetchrow("select name, name_ar from organizations where id=$1", org_id)
        try:
            await whatsapp.send_notice(org_id, rule["phone"], (shop["name_ar"] if ar else None) or shop["name"], f"{rule['name']}: {now}", locale)
            sent["whatsapp"] = True
        except whatsapp.Problem as e:
            sent["whatsapp"], sent["whatsapp_error"] = False, e.detail
        except Exception:
            log.exception("alert by whatsapp failed")
            sent["whatsapp"] = False
    return {**rule, "sent": sent}


async def run_now(org_id: str, locale: str) -> list[dict]:
    fired = []
    for rule in await db.fetch("select * from alert_rules where org_id=$1 and is_active", org_id):
        seen = await evaluate(org_id, rule)
        await db.execute("update alert_rules set checked_at=now(), is_firing=$2 where id=$1", rule["id"], bool(seen["triggered"]))
        if seen["triggered"]:
            fired.append(await _tell(org_id, seen, locale))
    return fired


async def run_due(limit: int = 60) -> int:
    rules = await db.fetch(f"""update alert_rules set checked_at=now() where id in (
            select r.id from alert_rules r where r.is_active and (r.checked_at is null or r.checked_at < now() - interval '{EVERY}')
            order by r.checked_at nulls first limit $1 for update skip locked)
        returning *, coalesce(last_triggered_at < now() - interval '{REMIND_AFTER}', true) as remind,
          (select o.locale from organizations o where o.id=alert_rules.org_id) as shop_locale""", limit)
    told = 0
    for rule in rules:
        try:
            seen = await evaluate(rule["org_id"], rule)
            if not seen["triggered"]:
                if rule["is_firing"]:
                    await db.execute("update alert_rules set is_firing=false where id=$1", rule["id"])
            elif not rule["is_firing"] or rule["remind"]:
                await _tell(rule["org_id"], seen, "en" if rule["shop_locale"] == "en" else "ar")
                told += 1
        except Exception:
            log.exception("checking an alert failed")
    return told
