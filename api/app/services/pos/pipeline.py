"""خطّ مزامنة POS — الطبقة التي تلمس قاعدة البيانات.

يأخذ أحداث الموصّل (model.Event)، يطبّعها إلى جداول الأعمال القانونية
(sales / sale_items / products / inventory_levels) بشكل idempotent، ضمن
معاملة واحدة لكل مهمّة، مع تسجيل كامل في pos_sync_jobs / pos_source_records /
pos_sync_errors.

مبادئ لا تُخرَق:
- عزل المستأجر: كل استعلام مقيّد بـ org_id المأخوذ من الاتصال فقط.
- idempotency: الحدث نفسه (بصمة متطابقة) لا يُنتج بيعاً/حركة مكرّرة.
- سلامة المعاملة: ترويسة الفاتورة وبنودها تُكتب معاً أو لا تُكتب.
- خارج الترتيب: الحدث الأقدم من المخزَّن يُتجاهَل (آخر إصدار يفوز).
- فشل آمن: الحدث الفاسد يُسجَّل في pos_sync_errors ويُعاد، والباقي يكمل.

ملاحظة المخزون: حركات المخزون تُطبَّق مرّة واحدة لكل external_id (idempotent)؛
تحديث حركة مخزون سابقة يُسجَّل كـ skipped بدل إعادة تطبيق الفرق — اختيار
محافظ يتفادى أي ازدواج في حسابات المخزون القائمة (موثَّق في docs).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import os
import uuid
from dataclasses import replace
from decimal import Decimal

import asyncpg

from ... import db
from ...cleaning.arabic import match_key
from .. import branches
from . import adapter, dedup, identity, model, sync_logic, registry

AMMAN = model.AMMAN
# Seconds a queued pass may spend reading before it hands back a checkpoint. Well
# inside the worker's lease, with the rest left for writing what was read.
READ_BUDGET = 45

# قناة البيع الافتراضية لكل مزوّد (تُكتب في sales.channel للتحليلات الموحّدة).
_DEFAULT_CHANNEL = {"demo": "in_store", "lab_pos": "in_store", "lab_web": "online"}


def _default_channel(provider_code: str) -> str:
    return _DEFAULT_CHANNEL.get(provider_code, "other")


def _seed_for(identity: str) -> int:
    """بذرة حتميّة لهوية المصدر (مؤسسة+حساب) — لا للـ connection_id — حتى تبقى
    بيانات الموصّل التجريبي ثابتة تماماً عبر قطع الاتصال وإعادته."""
    digest = hashlib.sha256((identity or "0").encode("utf-8")).hexdigest()
    return int(digest[:12], 16)


def build_adapter(connection: dict, org_id: str, now: dt.datetime | None = None):
    """يُنشئ موصّلاً منفَّذاً للاتصال، أو يرفع ValueError إن كان المزوّد غير منفَّذ.
    البذرة التجريبية مشتقّة من (org_id + account_ref) لا من connection_id، فتبقى
    البيانات ثابتة عند إعادة الربط."""
    code = connection["provider_code"]
    cls = registry.get_adapter_class(code)
    if cls is None:
        raise ValueError(f"provider '{code}' is supported architecturally but not implemented yet")
    if code == "demo":
        account_ref = connection.get("account_ref") or "default"
        return cls(seed=_seed_for(f"{org_id}:{account_ref}"), now=now or dt.datetime.now(AMMAN))
    if code in ("lab_pos", "lab_web"):
        cfg = connection.get("config") or {}
        from . import lab
        if cfg.get('paired_lab'):
            from .pairing import lab_origin
            credentials = connection.get('_lab_credentials')
            if not credentials or credentials['org_id'] != str(org_id) or credentials['shop_id'] != connection['account_ref']:
                raise ValueError('Paired Lab credentials unavailable')
            try:
                origin = lab_origin()
            except ValueError:
                raise ValueError('Lab origin is not configured') from None
            # Credentials are only ever sent to the Lab that issued them. If the
            # configured origin changed since pairing, stop and require re-pairing.
            if cfg.get('base_url') != origin:
                raise ValueError('Paired Lab origin changed; pair the shop again')
            return cls(base_url=origin, secret=credentials['webhook_secret'],
                       account_ref=connection['account_ref'], authorization='Bearer ' + credentials['token'],
                       branch=cfg.get('branch_name') or ('Lab ' + connection['account_ref']))
        # السرّ يُقرأ من البيئة (لا يُخزَّن في config/قاعدة): نفس سرّ المختبر المحلّي.
        secret = os.environ.get("IDRAK_LAB_WEBHOOK_SECRET") or lab.DEFAULT_SECRET
        authorization = None
        if os.environ.get("IDRAK_ENVIRONMENT") == "staging":
            user = os.environ.get("IDRAK_LAB_ACCESS_USER", "lab")
            password = os.environ.get("IDRAK_LAB_ACCESS_PASSWORD")
            if password:
                import base64
                authorization = "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()
        # Server-side allowlist for unpaired Lab connections: never trust the
        # stored URL (SSRF). Only loopback (local dev) or the active Lab origin.
        from .pairing import legacy_lab_base_url
        base_url = legacy_lab_base_url(cfg.get("base_url"))
        return cls(base_url=base_url,
                   secret=secret, branch=cfg.get("branch_name") or lab.DEFAULT_BRANCH,
                   authorization=authorization)
    return cls()


async def _adapter_for(connection, org_id):
    if connection['provider_code'] == 'loyverse':
        import anyio
        import time
        from . import jobs, loyverse, loyverse_oauth

        deadline = time.monotonic() + 200

        def reserve_request():
            if time.monotonic() >= deadline:
                raise loyverse.SourceTemporaryError("Loyverse window timed out")
            anyio.from_thread.run(jobs.reserve_loyverse_request, org_id, connection['account_ref'])

        token = await loyverse_oauth.access_token(connection, org_id)
        return loyverse.LoyverseAdapter(token, connection.get('config') or {},
                                        before_request=reserve_request,
                                        budget_seconds=READ_BUDGET if connection.get('_queue_lease') else None)
    if connection['provider_code'] == 'woocommerce':
        from . import woocommerce, woocommerce_auth
        creds = await woocommerce_auth.credentials(connection, org_id)
        cfg = connection.get('config') or {}
        # The address is where the store is today; account_ref is who it is.
        return woocommerce.WooCommerceAdapter(cfg.get('origin') or creds['origin'],
                                             creds['consumer_key'], creds['consumer_secret'], cfg,
                                             store_id=connection['account_ref'],
                                             budget_seconds=READ_BUDGET if connection.get('_queue_lease') else None)
    if connection['provider_code'] == 'lab_web' and (connection.get('config') or {}).get('store_api_key'):
        from . import store_key
        from .adapter import SourceTemporaryError
        if not store_key.available_for(org_id):
            # Kill switch: nothing is fetched or changed; the cursor stays where it is.
            raise SourceTemporaryError('Online store syncing is paused for this business')
        creds = await store_key.load_credentials(connection, org_id)
        return store_key.LabStoreKeyAdapter(creds, branch=(connection.get('config') or {}).get('branch_name') or ('Lab ' + connection['account_ref']))
    if connection['provider_code'] in ('lab_pos', 'lab_web') and (connection.get('config') or {}).get('paired_lab'):
        from .pairing import load_credentials
        connection = {**connection, '_lab_credentials': await load_credentials(connection, org_id)}
    return build_adapter(connection, org_id)


def _lab_shop(cfg) -> bool:
    """A Lab shop linked with its owner's consent: by approval (paired) or by store API key."""
    return bool(cfg.get('paired_lab') or cfg.get('store_api_key'))


async def _lock_paired_source(c, connection, org_id):
    # A worker, a webhook and a manual pull can overlap. Serialize the
    # read/decide/write sequence even when a source record does not exist yet.
    #
    # The business first, then the source. Two systems of one business write the
    # same products and the same shelves, each in the order its own source lists
    # them, and two passes locking the same rows in opposite orders is a deadlock:
    # PostgreSQL cancels one of them. Reading from the source happens before this
    # and stays parallel; only the short write takes turns.
    await c.execute('SELECT pg_advisory_xact_lock(hashtext($1))', f"pos-books:{org_id}")
    if _lab_shop(connection.get('config') or {}):
        lock_key = f"lab-events:{org_id}"
    else:
        account = connection.get('account_ref') or 'default'
        lock_key = f"pos-events:{org_id}:{connection['provider_code']}:{account}"
    await c.execute('SELECT pg_advisory_xact_lock(hashtext($1))', lock_key)


async def _resolve_employee(c, org_id: str, branch_id, name: str | None, cache: dict) -> str | None:
    if not name:
        return None
    k = ("employee", branch_id, match_key(name))
    if k in cache:
        return cache[k]
    row = await c.fetchrow(
        "select id from employees where org_id=$1 and lower(full_name)=lower($2) and branch_id=$3 limit 1",
        org_id, name, branch_id)
    eid = row["id"] if row else await c.fetchval(
        "insert into employees(org_id,branch_id,full_name,full_name_ar,job_title) values($1,$2,$3,$3,'cashier') returning id",
        org_id, branch_id, name)
    cache[k] = eid
    return eid


# --------------------------------------------------------------------------
# حركة المخزون: مصدر واحد للتحريك (upsert آمن على inventory_levels).
# البيع المكتمل يُنقِص المخزون، المرتجع يزيده. عند تحديث فاتورة سابقة يُعكَس
# أثرها القديم أولاً ثم يُطبَّق الجديد — فلا ازدواج. التكرار الحرفيّ لا يصل هنا
# (يُتخطّى كـ idempotent قبلها)، فيبقى الحساب صحيحاً عبر إعادة المزامنة.
# --------------------------------------------------------------------------
def _sale_sign(status: str) -> Decimal:
    if status == "completed":
        return Decimal("-1")   # بيع: يخرج من المخزون
    if status == "returned":
        return Decimal("1")    # مرتجع: يعود للمخزون
    return Decimal("0")        # void: لا أثر مباشر (يُعالَج بالعكس عند الإلغاء)


async def _move_inventory(c, org_id: str, branch_id, product_id, delta: Decimal):
    """يحرّك رصيد صنف في فرع بالدلتا (upsert آمن) ويُعيد معرّف صفّ
    inventory_levels — معرّف داخليّ صالح لخريطة المصدر."""
    if not branch_id or not product_id or delta == 0:
        return None
    return await c.fetchval(
        """insert into inventory_levels(org_id,branch_id,product_id,quantity,updated_at)
           values($1,$2,$3,$4,now())
           on conflict (branch_id,product_id)
           do update set quantity = inventory_levels.quantity + excluded.quantity, updated_at=now()
           returning id""",
        org_id, branch_id, product_id, delta)


async def inventory_authority(c, org_id: str, branch_id) -> str | None:
    """Which connection, if any, owns this branch's stock (T4.2).

    None means no owner has been declared, which is how every connection has
    always behaved and keeps behaving: it writes. Once an owner names an
    authority, every other source becomes an observer for that branch.
    """
    if not branch_id:
        return None
    row = await c.fetchval(
        "select connection_id from pos_inventory_authority where org_id=$1 and branch_id=$2",
        org_id, branch_id)
    return str(row) if row else None


async def _observe_inventory(c, org_id: str, connection_id: str, branch_id, product_id,
                             quantity: Decimal, snapshot_at=None) -> None:
    """Keep a non-authoritative balance for comparison, out of the stock of record.

    The owner can see what the other system thinks without it moving a number any
    report reads: nothing joins this table to money, and it holds a quantity only.
    """
    await c.execute(
        """insert into pos_inventory_observed(org_id,branch_id,product_id,connection_id,
                                              quantity,snapshot_at,updated_at)
           values($1,$2,$3,$4,$5,$6,now())
           on conflict (branch_id,product_id,connection_id)
           do update set quantity=excluded.quantity, updated_at=now(),
                         snapshot_at=greatest(pos_inventory_observed.snapshot_at, excluded.snapshot_at)""",
        org_id, branch_id, product_id, connection_id, quantity, snapshot_at)


async def _set_inventory(c, org_id: str, branch_id, product_id, quantity: Decimal,
                        snapshot_at=None):
    """يضبط رصيد صنف إلى قيمة مطلقة (للمصادر التي ترسل on_hand مطلقاً، كالمختبر).
    يُعيد معرّف صفّ inventory_levels.

    snapshot_at is the moment the source states the balance was true, on its own
    clock. It only moves forward, so a late-arriving older balance cannot make the
    level look fresher than it is.
    """
    if not branch_id or not product_id:
        return None
    return await c.fetchval(
        """insert into inventory_levels(org_id,branch_id,product_id,quantity,updated_at,snapshot_at)
           values($1,$2,$3,$4,now(),$5)
           on conflict (branch_id,product_id)
           do update set quantity = excluded.quantity, updated_at=now(),
                         snapshot_at = greatest(inventory_levels.snapshot_at, excluded.snapshot_at)
           returning id""",
        org_id, branch_id, product_id, quantity, snapshot_at)


async def _superseded_by_snapshot(c, org_id: str, branch_id, product_id, sold_at) -> bool:
    """Is this sale already inside the balance the source last stated?

    A source that reports balances (Loyverse `in_stock`) states the stock as it
    stood at a given moment. A receipt that happened at or before that moment is
    already counted in it, so moving the level again would reduce stock twice. Both
    timestamps are the source's own and documented as UTC, so the comparison is a
    real ordering, not an assumption — but it is only as good as the source's
    clock, and it says nothing about a sale that happened after the balance.
    """
    if not branch_id or not product_id or sold_at is None:
        return False
    return bool(await c.fetchval(
        """select 1 from inventory_levels
           where org_id=$1 and branch_id=$2 and product_id=$3
             and snapshot_at is not null and snapshot_at >= $4""",
        org_id, branch_id, product_id, sold_at))


async def _apply_sale_inventory(c, org_id: str, branch_id, status: str,
                                lines: list[tuple], sold_at=None) -> None:
    sign = _sale_sign(status)
    if sign == 0:
        return
    for product_id, qty in lines:
        if await _superseded_by_snapshot(c, org_id, branch_id, product_id, sold_at):
            continue
        await _move_inventory(c, org_id, branch_id, product_id, sign * Decimal(qty))


async def _reverse_prior_sale_inventory(c, org_id: str, sale_id: str) -> None:
    """يعكس أثر فاتورة سابقة على المخزون قبل حذفها/تحديثها/إلغائها."""
    prior = await c.fetchrow(
        "select branch_id, status, sold_at, pos_connection_id from sales where id=$1 and org_id=$2",
        sale_id, org_id)
    if not prior:
        return
    owner = await inventory_authority(c, org_id, prior["branch_id"])
    if owner and str(prior["pos_connection_id"] or "") != owner:
        # This sale never moved the stock, so there is nothing to give back.
        return
    sign = _sale_sign(prior["status"])
    if sign == 0:
        return
    items = await c.fetch("select product_id, quantity from sale_items where sale_id=$1 and org_id=$2", sale_id, org_id)
    for it in items:
        # The same rule in reverse: a balance stated after this sale replaced the
        # level outright, so there is nothing of this sale's left to give back.
        if await _superseded_by_snapshot(c, org_id, prior["branch_id"], it["product_id"], prior["sold_at"]):
            continue
        await _move_inventory(c, org_id, prior["branch_id"], it["product_id"], -sign * Decimal(it["quantity"]))


# --------------------------------------------------------------------------
# apply: كتابة السجلّ القانوني لحدث واحد (داخل المعاملة).
# --------------------------------------------------------------------------
async def _apply_sale(c, org_id: str, connection_id: str, ev: "model.Event",
                      prev_internal_id: str | None, resolver: identity.Resolver,
                      channel: str | None = None, adjust_inventory: bool = True) -> str:
    """يُدرج/يعيد إدراج فاتورة وبنودها ذرّيّاً. عند التحديث يعكس أثر المخزون
    القديم ويحذف النسخة السابقة (cascade على البنود) ثم يعيد البناء ويطبّق أثر
    المخزون الجديد — فلا بنود قديمة ولا ازدواج في المخزون.

    channel: قناة البيع (in_store/online/other) تُكتب في sales.channel للتحليلات.
    adjust_inventory: إذا كان المصدر يرسل أرصدة مخزون صريحة (كالمختبر) نضبطه False
    فلا يُحتسب نقص المخزون مرّتين."""
    sale: model.Sale = ev.payload
    if prev_internal_id:
        if adjust_inventory:
            await _reverse_prior_sale_inventory(c, org_id, prev_internal_id)
        removed = await c.execute(
            "delete from sales where id=$1 and org_id=$2 and pos_connection_id is not null",
            prev_internal_id, org_id)
        if removed == "DELETE 0":
            # The row is Excel-owned or already gone. Replacing it is refused
            # rather than inserting a second sale beside it (rules 8 and 15).
            raise identity.Conflict("sale", "excel_owned_sale", ev.external_id)
    branch_id = await resolver.branch(c, sale)
    # Attribution follows the cashier name the source gives, scoped to this
    # organization and the resolved branch. A source that names nobody leaves
    # the sale unattributed rather than guessing.
    emp_id = await _resolve_employee(c, org_id, branch_id, sale.cashier, resolver.cache)
    cust_id = await resolver.customer(c, sale)
    sold_at = model._to_utc(sale.occurred_at)
    status = "returned" if ev.type == model.EVENT_REFUND else ("void" if ev.type == model.EVENT_SALE_VOID else "completed")
    sid = uuid.uuid4()
    await c.execute(
        """insert into sales(id,org_id,branch_id,employee_id,customer_id,invoice_number,sold_at,
                             subtotal,discount,tax,total,payment_method,status,pos_connection_id,channel,
                             shipping,fees,charges_tax)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,$12,$13,$14,$15,$16,$17,$18)""",
        sid, org_id, branch_id, emp_id, cust_id, sale.invoice_number, sold_at,
        sale.subtotal(), sale.discount, sale.tax, sale.total(), sale.payment_method, status, connection_id, channel,
        model.q3(sale.shipping), model.q3(sale.fees), model.q3(sale.charges_tax))
    item_recs, inv_lines = [], []
    for line in sale.lines:
        # A source that states no cost states none for the catalogue either: passing
        # this line's placeholder zero as the product's cost would write a cost the
        # merchant never gave, which is the one thing the policy forbids outright.
        line_cost = line.unit_cost if getattr(line, "cost_known", True) else None
        pid = await resolver.product(c, line.product, price=line.unit_price, cost=line_cost)
        item_recs.append((uuid.uuid4(), org_id, sid, pid, line.quantity, line.unit_price,
                          line.unit_cost, line.discount, line.line_total(),
                          # What the source actually told us. A cost of zero beside
                          # cost_known=false is a placeholder for a column that
                          # cannot be null — never a claim that the goods were free.
                          bool(getattr(line, "cost_known", True))))
        inv_lines.append((pid, line.quantity))
    if item_recs:
        await c.executemany(
            """insert into sale_items(id,org_id,sale_id,product_id,quantity,unit_price,discount,
                                      line_total,unit_cost,cost_known)
               values($1,$2,$3,$4,$5,$6,$8,$9,$7,$10)""", item_recs)
    await _record_payments(c, org_id, connection_id, sid, sale)
    if adjust_inventory:
        owner = await inventory_authority(c, org_id, branch_id)
        if not owner or owner == str(connection_id):
            await _apply_sale_inventory(c, org_id, branch_id, status, inv_lines, sold_at)
        # Otherwise the sale is recorded in full and the stock is left to the
        # branch's authority: its next balance states the truth, and a delta from
        # here would fight it. Revenue, taxes and quantities are unaffected.
    return str(sid)


async def _record_payments(c, org_id: str, connection_id: str, sale_id, sale: "model.Sale") -> None:
    """Keep every tender the source reported for this sale (T2.3).

    The sale row keeps one payment_method, as the financial model always has; this
    is the record of the parts, so a split payment is not reduced to its largest
    half. Rows belong to the sale and go with it, so a replacement cannot leave a
    second set behind and no amount is ever counted twice. Reference only: no
    total, report or formula reads this table.
    """
    if not sale.payments:
        return
    await c.executemany(
        """insert into pos_sale_payments(org_id, connection_id, sale_id, seq, source_type,
                                         source_type_id, source_name, method, amount, paid_at)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10)""",
        [(org_id, connection_id, sale_id, i, p.get("source_type"), p.get("source_type_id"),
          p.get("source_name"), p.get("method"), model.q3(p.get("amount") or 0),
          model._to_utc(p["paid_at"]) if p.get("paid_at") else None)
         for i, p in enumerate(sale.payments)])


async def _apply_product(c, org_id: str, connection_id: str, ev: "model.Event", resolver: identity.Resolver,
                         prior_hash: str | None = None):
    pu: model.ProductUpdate = ev.payload
    pid = await resolver.product(c, pu.product, product_id=pu.external_id, price=pu.price, cost=pu.cost)
    if pu.cost is not None or pu.price is not None:
        # A match may link to an Excel product or another source's catalogue.
        # Only the owning connection may edit price or cost.
        await c.execute(
            """update products set cost=coalesce($4,cost), price=coalesce($5,price)
               where id=$1 and org_id=$2 and pos_connection_id=$3""",
            pid, org_id, connection_id, pu.cost, pu.price)

    def filed_as(names) -> bool:
        """Was the last message this one, but for the category being one of these?"""
        return any(replace(ev, payload=replace(pu, product=replace(pu.product, category=n, also_in=()))).content_hash()
                   == prior_hash for n in names)

    # The message names the product even where the reference does not.
    ref = pu.product if pu.product.external_id else replace(pu.product, external_id=pu.external_id)
    await resolver.categorize(c, pid, ref, filed_as=filed_as if prior_hash else None)
    return pid


async def _apply_inventory(c, org_id: str, ev: "model.Event", resolver: identity.Resolver,
                           connection_id: str | None = None) -> str:
    """حركة مخزون صريحة (رصيد افتتاحي أو تسوية). تحرّك الكمية بالدلتا على
    inventory_levels الموجود؛ كل حركة لها external_id فريد فتُطبَّق مرّة واحدة
    (idempotent عبر خريطة المصدر)."""
    mv: model.InventoryMovement = ev.payload
    branch_id = await resolver.branch(c, mv)
    pid = await resolver.product(c, mv.product)
    if connection_id:
        owner = await inventory_authority(c, org_id, branch_id)
        if owner and owner != str(connection_id):
            # Not this branch's stock of record: kept for comparison, and the
            # authoritative balance is left exactly as it stands (rules 5 and 6).
            await _observe_inventory(c, org_id, connection_id, branch_id, pid,
                                     Decimal(mv.delta), model._to_utc(mv.occurred_at))
            return ""
    if getattr(mv, "absolute", False):
        inv_id = await _set_inventory(c, org_id, branch_id, pid, Decimal(mv.delta),
                                      model._to_utc(mv.occurred_at))
    else:
        inv_id = await _move_inventory(c, org_id, branch_id, pid, Decimal(mv.delta))
    return str(inv_id) if inv_id else ""


# What the database says when it could not do the work now, whatever the work was.
TRANSIENT = (asyncpg.DeadlockDetectedError, asyncpg.SerializationError, asyncpg.LockNotAvailableError,
             asyncpg.QueryCanceledError, asyncpg.PostgresConnectionError,
             asyncpg.InsufficientResourcesError, asyncpg.OperatorInterventionError, TimeoutError, OSError)


# --------------------------------------------------------------------------
# معالجة حدث واحد (داخل المعاملة) — مشتركة بين المزامنة بالسحب والـ webhook.
# --------------------------------------------------------------------------
async def _process_event(c, p: dict, ev: "model.Event", counts, job_id) -> None:
    org_id, connection_id = p["org_id"], p["connection_id"]
    if ev.type == model.EVENT_SALE and sales_blocked(p["provider_code"]):
        # Counted as skipped and left in no table: nothing financial is written,
        # and no source record is kept either, so once the policy is settled the
        # same order imports as new rather than as an unexplained duplicate.
        counts.record(sync_logic.SKIP_DUPLICATE)
        return
    if p.get('paired_lab') and ev.type == model.EVENT_INVENTORY:
        # POS/web inventory share the Lab's global source_sequence. One identity
        # per shop/SKU prevents an older channel from overwriting newer stock.
        p = {**p, 'provider_code': 'lab_inventory'}
    try:
        ev.validate()
        # A failed line must roll back the whole receipt, including any
        # earlier links, sale replacement and associated inventory reversal.
        async with c.transaction():
            action = await _persist_event(c, p, ev)
        counts.record(action)
    except TRANSIENT:
        # The database was busy; the record is fine. Filing this as the record's
        # own failure moved the checkpoint past stock and sales that were never
        # written. The whole window rolls back instead, and the queue retries it.
        raise
    except Exception as exc:
        p["resolver"].cache.clear()
        message = str(exc) if isinstance(exc, (identity.Conflict, model.InvalidEvent)) else "event apply failed"
        if await _already_answered(c, p, ev, message):
            counts.record(sync_logic.SKIP_DUPLICATE)
            return
        if await _already_reported(c, p, ev, message):
            # Tried again and still waiting for the same answer. The shop has been
            # told once; the pass that asked again did not fail because of it.
            counts.record(sync_logic.SKIP_DUPLICATE)
        else:
            counts.failed += 1
        error_id = await _record_error(c, org_id, connection_id, job_id, ev, message)
        if isinstance(exc, identity.Conflict):
            await c.execute(
                """insert into pos_conflicts(org_id,connection_id,event_type,external_id,kind,reference_id,reason,sync_error_id)
                   values($1,$2,$3,$4,$5,$6,$7,$8)
                   on conflict (connection_id,event_type,external_id) where status='open'
                   do update set kind=excluded.kind, reference_id=excluded.reference_id,
                                 reason=excluded.reason, sync_error_id=excluded.sync_error_id""",
                org_id, connection_id, ev.type, ev.external_id, exc.kind, exc.reference_id, message, error_id)


async def _already_reported(c, p: dict, ev: "model.Event", message: str) -> bool:
    return bool(await c.fetchval(
        """select 1 from pos_sync_errors where org_id=$1 and connection_id=$2 and event_type=$3
             and external_id=$4 and error=$5 and status='open' limit 1""",
        p["org_id"], p["connection_id"], ev.type, ev.external_id, message))


async def _already_answered(c, p: dict, ev: "model.Event", reason: str) -> bool:
    """Did the owner already look at this very question and set it aside?

    The last few minutes are re-read on every pass, so without this a record the
    owner chose to leave out came back as a fresh question minutes later.
    """
    return bool(await c.fetchval(
        """select 1 from pos_conflicts where org_id=$1 and connection_id=$2 and event_type=$3
             and external_id=$4 and reason=$5 and status='dismissed' limit 1""",
        p["org_id"], p["connection_id"], ev.type, ev.external_id, reason))


# --------------------------------------------------------------------------
# Sources whose sales may not be written.
# --------------------------------------------------------------------------
# A WooCommerce shop may state no cost of goods. Between Batch 6 and Batch 7 that held
# its sales back entirely, because `sale_items.unit_cost` is not null and gross
# profit is computed from it, so there was nowhere to say "we were not told".
# There is now: `sale_items.cost_known` (migration 024), written from the line
# itself. An online sale therefore imports with its revenue, quantities and taxes
# intact and its cost marked unknown, and every report that shows profit says how
# much of it is uncovered — rather than a sale being withheld from the owner
# altogether, which served nobody.
#
# The list stays, empty, because it is the chokepoint: it sits where pull, webhook
# and reconciliation recovery all meet, so holding a future source back is one
# line here rather than a guard at every caller.
SALES_BLOCKED: tuple[str, ...] = ()
SALES_BLOCKED_REASON = "cost_policy_pending"


def sales_blocked(provider_code: str) -> bool:
    return provider_code in SALES_BLOCKED


async def _retire_settled_error(c, org_id, connection_id, event_type, external_id) -> None:
    """Retire an error for a record this pass just found already correct.

    An error asks a merchant to act. Once the record it was raised against is
    stored and byte-for-byte current, there is nothing left to act on, and an
    error nobody can clear is not harmless: open_errors holds the whole
    connection at "update delayed", so the screen reports a fault the shop
    cannot find. The apply path clears the error it wrote, but a record that is
    already correct is skipped before it ever reaches that line -- which is how
    two Loyverse receipts sat in error for a day after being imported correctly,
    once each, into the right branch.

    A conflict is deliberately not cleared, and its presence stops the error
    clearing too: a conflict is a question for a person, and answering it
    quietly would be worse than leaving it open.
    """
    await c.execute(
        """update pos_sync_errors e set status='resolved', resolved_at=now()
            where e.org_id=$1 and e.connection_id=$2 and e.event_type=$3
              and e.external_id=$4 and e.status='open'
              and not exists (select 1 from pos_conflicts x
                               where x.org_id=e.org_id and x.connection_id=e.connection_id
                                 and x.external_id=e.external_id and x.status='open')""",
        org_id, connection_id, event_type, external_id)


async def _persist_event(c, p: dict, ev: model.Event) -> str:
    org_id, connection_id = p["org_id"], p["connection_id"]
    chash = ev.content_hash()
    # The source account and entity are stable across reconnects and voids.
    ent = ev.entity()
    existing = await c.fetchrow(
        "select id, connection_id, entity, internal_id, content_hash, source_version"
        " from pos_source_records"
        " where org_id=$1 and provider_code=$2 and account_ref=$3 and entity=$4 and external_id=$5",
        org_id, p["provider_code"], p["account_ref"], ent, ev.external_id)
    prior = sync_logic.ExistingRecord(existing["content_hash"], existing["source_version"] or "") if existing else None
    action = sync_logic.decide(prior, chash, ev.version_key())
    if (action == sync_logic.UPDATE and p["provider_code"] == "loyverse"
            and prior.content_hash == ev.content_hash(legacy_receipt=True)):
        # Do not rewrite previously imported sales just because the adapter
        # now carries identifiers that the original receipt hash omitted.
        action = sync_logic.SKIP_DUPLICATE
    if action in (sync_logic.SKIP_DUPLICATE, sync_logic.SKIP_STALE):
        if existing and str(existing["connection_id"]) != connection_id:
            await _adopt(c, org_id, connection_id, existing)
        if action == sync_logic.SKIP_DUPLICATE and existing:
            await _retire_settled_error(c, org_id, connection_id, ev.type, ev.external_id)
        return action
    prev_internal = existing["internal_id"] if existing else None
    if prev_internal and ent == "sales":
        owner = await c.fetchval(
            "select pos_connection_id from sales where id=$1 and org_id=$2 for update", prev_internal, org_id)
        # Data-safety rules 8 and 15: an Excel-imported sale has no owning
        # connection, and a sale owned by another connection is not ours to
        # rewrite. Either way the event is reviewed, never applied.
        if owner is None:
            raise identity.Conflict("sale", "excel_owned_sale", ev.external_id)
        if owner != existing["connection_id"]:
            raise identity.Conflict("sale", "invalid_sale_owner", ev.external_id)
    near_match = ""
    if ev.type in (model.EVENT_SALE, model.EVENT_REFUND):
        # Cross-source identity (T4.1), and only where the owner has declared that
        # these systems share orders. Asked BEFORE the sale is written, so a proven
        # duplicate links to the sale that already exists rather than creating a
        # second one and taking it back.
        if ev.type == model.EVENT_SALE and not prev_internal and dedup.enabled(p.get("config")):
            linked = await _linked_duplicate(c, p, ev)
            if linked:
                await _upsert_source_record(c, org_id, connection_id, p["provider_code"],
                                            p["account_ref"], ev, linked, chash)
                return sync_logic.SKIP_DUPLICATE
        internal_id = await _apply_sale(c, org_id, connection_id, ev, prev_internal, p["resolver"],
                                        channel=p["channel"], adjust_inventory=p["adjust_inv"])
        if ev.type == model.EVENT_SALE and dedup.enabled(p.get("config")):
            await _claim_identity(c, p, ev, internal_id)
            near_match = internal_id
    elif ev.type == model.EVENT_SALE_VOID:
        if prev_internal:
            if p["adjust_inv"]:
                await _reverse_prior_sale_inventory(c, org_id, prev_internal)
            # Voiding is a write to sales too: only a connection-owned sale.
            await c.execute(
                """update sales set status='void', pos_connection_id=$3
                   where id=$1 and org_id=$2 and pos_connection_id is not null""",
                prev_internal, org_id, connection_id)
        internal_id = prev_internal or ""
    elif ev.type == model.EVENT_PRODUCT:
        internal_id = await _apply_product(c, org_id, connection_id, ev, p["resolver"],
                                           prior.content_hash if prior else None)
    elif ev.type == model.EVENT_INVENTORY:
        internal_id = await _apply_inventory(c, org_id, ev, p["resolver"], connection_id)
    else:
        raise model.InvalidEvent("unknown event type")
    await _upsert_source_record(c, org_id, connection_id, p["provider_code"], p["account_ref"], ev, internal_id, chash)
    await c.execute(
        """update pos_conflicts set status='resolved', resolved_at=now()
           where org_id=$1 and connection_id=$2 and event_type=$3 and external_id=$4 and status='open'""",
        org_id, connection_id, ev.type, ev.external_id)
    # And the error it was recorded under. The two are written together when an
    # event fails, so they have to clear together when it stops failing: a stock
    # balance that arrived before its product left an unmatched-product error
    # behind, and an error nobody can act on any more held the whole shop at
    # "update delayed" for good, long after the next pass had put it right.
    await c.execute(
        """update pos_sync_errors set status='resolved', resolved_at=now()
           where org_id=$1 and connection_id=$2 and event_type=$3 and external_id=$4 and status='open'""",
        org_id, connection_id, ev.type, ev.external_id)
    # After the clearing above, not before it: this event imported cleanly, so the
    # question it raises is not "did this fail" but "are these two the same sale",
    # and that one stays open until a human answers it.
    if near_match:
        await _flag_near_match(c, p, ev, near_match)
    return action


async def _linked_duplicate(c, p: dict, ev: "model.Event") -> str | None:
    """Has another source already claimed this sale? Then it is theirs.

    The first source to claim a fingerprint owns the sale. This one is recorded as
    a linked duplicate — its source record points at the existing sale, so the
    event is accounted for, is idempotent on replay, and adds no revenue. The link
    is written to the conflict log as already resolved, so the owner can see what
    was joined and to what rather than having to trust that nothing was lost.
    """
    sale: model.Sale = ev.payload
    org_id, connection_id = p["org_id"], p["connection_id"]
    for fingerprint, strength, evidence in dedup.fingerprints(sale, p.get("config")):
        existing = await c.fetchrow(
            """select sale_id, source_connection_id from pos_sale_identity
               where org_id=$1 and fingerprint=$2 for update""", org_id, fingerprint)
        if not existing or str(existing["source_connection_id"]) == connection_id:
            continue
        sale_id = str(existing["sale_id"])
        still_there = await c.fetchval(
            "select invoice_number from sales where id=$1 and org_id=$2", sale_id, org_id)
        if still_there is None:
            continue        # the sale it pointed at is gone; this one is not a duplicate
        await c.execute(
            """insert into pos_conflicts(org_id, connection_id, event_type, external_id, kind,
                                         reference_id, reason, details, status, resolved_at)
               values($1,$2,$3,$4,'sale',$5,'cross_source_duplicate_linked',$6,'resolved',now())""",
            org_id, connection_id, ev.type, ev.external_id, sale_id,
            {"linked_to": sale_id, "invoice_number": still_there, "strength": strength,
             "evidence": evidence, "total": str(sale.total())})
        return sale_id
    return None


async def _claim_identity(c, p: dict, ev: "model.Event", sale_id: str) -> None:
    """Record this sale's cross-source identity, or refuse the sale as a duplicate.

    Called only once the owner has declared that these systems share orders. The
    first source to claim a fingerprint owns the sale; a second claim is a linked
    duplicate and is not a sale at all. A near match is never merged — it is put
    in front of a human and both sales stand.
    """
    sale: model.Sale = ev.payload
    org_id, connection_id = p["org_id"], p["connection_id"]
    cfg = p.get("config") or {}
    for fingerprint, strength, evidence in dedup.fingerprints(sale, cfg):
        existing = await c.fetchrow(
            """select sale_id, source_connection_id from pos_sale_identity
               where org_id=$1 and fingerprint=$2 for update""", org_id, fingerprint)
        if existing:
            # Either our own earlier claim re-read in a later window, or another
            # source's — and another source's was already linked above, before any
            # sale was written, so there is nothing to take back here.
            continue
        await c.execute(
            """insert into pos_sale_identity(org_id,fingerprint,sale_id,source_connection_id,evidence)
               values($1,$2,$3,$4,$5) on conflict (org_id, fingerprint) do nothing""",
            org_id, fingerprint, sale_id, connection_id, {"strength": strength, **evidence})


async def _flag_near_match(c, p: dict, ev: "model.Event", sale_id: str) -> None:
    """Bring a pair that looks related but is not provably one sale to review.

    Same money, same moment, another source — and anything but the same items or
    the same customer. That is not evidence enough to merge, so both sales are
    kept and the owner is asked. Written after the sale, so the conflict points at
    something they can open.
    """
    sale: model.Sale = ev.payload
    org_id, connection_id = p["org_id"], p["connection_id"]
    rows = await c.fetch(
        """select s.id, s.invoice_number, s.pos_connection_id, s.total
           from sales s
           where s.org_id=$1 and s.id <> $2 and s.status=$3
             and s.total=$4 and s.pos_connection_id is not null
             and s.pos_connection_id <> $5
             and s.sold_at between $6::timestamptz - make_interval(mins => $7)
                              and $6::timestamptz + make_interval(mins => $7)
           limit 3""",
        org_id, sale_id, "completed", sale.total(), connection_id,
        model._to_utc(sale.occurred_at), dedup.TOLERANCE_MINUTES)
    if not rows:
        return
    await c.execute(
        """insert into pos_conflicts(org_id, connection_id, event_type, external_id, kind,
                                     reference_id, reason, details)
           values($1,$2,$3,$4,'sale',$5,'possible_cross_source_duplicate',$6)
           on conflict (connection_id, event_type, external_id) where status = 'open'
           do nothing""",
        org_id, connection_id, ev.type, ev.external_id, str(rows[0]["id"]),
        {"this_sale": sale_id, "total": str(sale.total()),
         "tolerance_minutes": dedup.TOLERANCE_MINUTES,
         "candidates": [{"sale_id": str(r["id"]), "invoice_number": r["invoice_number"]}
                        for r in rows]})


def _proc_ctx(connection: dict, org_id: str, *, catalogue: bool = False) -> dict:
    provider_code = connection["provider_code"]
    cfg = connection.get("config") or {}
    return {"org_id": org_id, "connection_id": str(connection["id"]), "provider_code": provider_code,
            "account_ref": connection.get("account_ref") or "default",
            "config": cfg,
            "paired_lab": _lab_shop(cfg),
            "channel": cfg.get("channel") or _default_channel(provider_code),
            "adjust_inv": bool(cfg.get("sales_adjust_inventory", True)),
            "resolver": identity.Resolver(org_id, connection, catalogue=catalogue)}


# --------------------------------------------------------------------------
# المنسّق: تشغيل مزامنة كاملة لاتصال واحد.
# --------------------------------------------------------------------------
async def _retryable(org_id: str, connection: dict) -> list[str]:
    """The sales of this connection that failed and that nobody has set aside.

    A record that fails is reported and the checkpoint moves on, so a sale naming
    a product IDRAK had not read yet stayed out for good once the product arrived.
    """
    if connection["provider_code"] not in ("woocommerce", "loyverse"):
        return []
    rows = await db.fetch(
        """select e.external_id, max(e.created_at) latest from pos_sync_errors e
           where e.org_id=$1 and e.connection_id=$2 and e.status='open'
             and e.event_type in ('sale','refund') and e.external_id is not null
             and not exists (select 1 from pos_conflicts k where k.connection_id=e.connection_id
                               and k.external_id=e.external_id and k.event_type=e.event_type
                               and k.status='dismissed')
           group by 1 order by 2 desc limit 50""", org_id, connection["id"])
    return [r["external_id"] for r in rows]


async def run_sync(org_id: str, user_id: str | None, connection: dict,
                   trigger: str = "manual", initial: bool = False) -> dict:
    connection_id = str(connection["id"])
    if sales_blocked(connection["provider_code"]):
        # Refused before a single request is made, so a blocked source spends
        # neither the merchant's bandwidth nor a worker's lease.
        return {"job_id": None, "status": "skipped", "imported": 0, "updated": 0,
                "skipped": 0, "failed": 0, "error": SALES_BLOCKED_REASON}
    pctx = _proc_ctx(connection, org_id)
    ctx_cursor = connection.get("cursor") or {}

    import anyio
    from . import jobs
    from .adapter import AdapterContext, SourceAuthError, SourceTemporaryError
    queued = bool(connection.get("_queue_lease"))
    try:
        adp = await _adapter_for(connection, org_id)
        if initial:
            events = list(await anyio.to_thread.run_sync(adp.initial_events))
            next_cursor = {"initial_done": True, "round": 0}
        else:
            ac = AdapterContext(org_id=org_id, config=connection.get("config") or {}, cursor=ctx_cursor,
                                retry=[*(connection.get("_named") or []), *await _retryable(org_id, connection)])
            events, next_cursor = await anyio.to_thread.run_sync(lambda: adp.fetch_changes(ac))
    except (SourceAuthError, SourceTemporaryError) as exc:
        # Source refused or was unavailable: nothing imported, cursor NOT advanced.
        # Revoked/expired access needs the owner to reconnect; temporary errors retry next run.
        revoked = isinstance(exc, SourceAuthError)
        error = "reconnect_required" if revoked else "temporarily_unavailable"
        # The job row keeps the source's own words, which is what support needs to
        # read. The connection keeps the canonical code, because that is what the
        # client-facing state is derived from: a revoked key has to reach
        # coverage.RECONNECT_ERRORS and offer the owner a way back in, whether the
        # pass came off the durable queue or ran in process. Writing the sentence
        # there instead left a dead connection reading merely "update delayed".
        message = error if queued else str(exc)[:200]
        async with db.transaction() as c:
            await jobs.check_lease(c, connection)
            job_id = await c.fetchval(
                """insert into pos_sync_jobs(org_id,connection_id,trigger,status,cursor_before,error,finished_at)
                   values($1,$2,$3,'failed',$4,$5,now()) returning id""",
                org_id, connection_id, "initial" if initial else trigger, ctx_cursor, message)
            # The worker marks a revoked account and terminates its lease atomically.
            if not (queued and revoked):
                await c.execute(
                    """update pos_connections set
                         status = case when status='disconnected' then 'disconnected' when $3 then 'error' else status end,
                         last_sync_at=now(), last_error=$2, updated_at=now()
                       where id=$1 and org_id=$4""", connection_id, error, revoked, org_id)
        return {"job_id": str(job_id), "status": "failed", "imported": 0, "updated": 0, "skipped": 0, "failed": 0,
                "error": error}

    # استطلاع تلقائي بلا جديد: نلمس آخر مزامنة ونخرج بلا مهمّة فارغة في السجلّ.
    if not events and trigger in ("scheduled", "webhook") and not initial and not queued:
        await db.execute(
            "update pos_connections set last_sync_at=now(), last_success_at=now(), last_error=null, "
            "cursor = coalesce(cursor,'{}'::jsonb) || $2::jsonb, updated_at=now() "
            "where id=$1 and org_id=$3 and status<>'disconnected'",
            connection_id, next_cursor, org_id)
        return {"job_id": None, "status": "success", "imported": 0, "updated": 0, "skipped": 0, "failed": 0}

    if connection["provider_code"] == "woocommerce":
        events = await _changed_balances(org_id, connection, await known_withdrawals(org_id, connection, events))
    counts = sync_logic.SyncCounts()
    # A window, its attempt history and its checkpoint commit or roll back together.
    async with db.transaction() as c:
        await jobs.check_lease(c, connection)
        await _lock_paired_source(c, connection, org_id)
        job_id = await c.fetchval(
            """insert into pos_sync_jobs(org_id,connection_id,trigger,status,cursor_before)
               values($1,$2,$3,'running',$4) returning id""",
            org_id, connection_id, "initial" if initial else trigger, ctx_cursor)
        for ev in events:
            await _process_event(c, pctx, ev, counts, job_id)

        status = counts.status()
        now = dt.datetime.now(dt.timezone.utc)
        await c.execute(
            """update pos_sync_jobs set status=$2, counts=$3, cursor_after=$4, finished_at=now()
               where id=$1 and org_id=$5""", job_id, status, counts.as_dict(), next_cursor, org_id)
        await c.execute(
            """update pos_connections set
                 status = case when status='disconnected' then 'disconnected'
                               when $2='failed' and not $7 then 'error' else 'connected' end,
                 cursor = coalesce(cursor,'{}'::jsonb) || $3::jsonb, last_sync_at=$4,
                 last_success_at = case when $2 <> 'failed' then $4 else last_success_at end,
                 last_error = $5, sync_count = sync_count + 1, updated_at=now()
               where id=$1 and org_id=$6""",
            connection_id, status, next_cursor, now,
            (f"{counts.failed} record(s) failed" if counts.failed else None), org_id, queued)
    await db.audit(org_id, user_id, "pos.sync", "pos_connection", connection_id,
                   {"job": str(job_id), "trigger": trigger, "initial": initial, **counts.as_dict()})
    db.cache_clear()  # اللوحة/التقارير مخبّأة؛ البيع الجديد يجب أن يظهر فوراً
    result = {"job_id": str(job_id), "status": status, **counts.as_dict()}
    if queued:
        result["has_more"] = getattr(adp, "has_more", False)
    return result


async def apply_events(org_id: str, connection: dict, events: list, *,
                       cursor_patch: dict | None = None, catalogue: bool = False,
                       audit: str = "pos.reconcile_recovery",
                       trigger: str = "scheduled") -> dict:
    """Re-apply already-fetched events without moving the incremental cursor.

    Reconciliation recovers a gap through exactly the sync path — the same lock,
    the same identity resolver, the same source records — so a receipt that is
    already stored and current is skipped rather than imported twice, and a stale
    one is replaced rather than duplicated. The cursor belongs to the incremental
    window alone and is never rewound here.
    """
    connection_id = connection["id"]
    counts = sync_logic.SyncCounts()
    if not events and not cursor_patch:
        return {"job_id": None, "status": "success", **counts.as_dict()}
    from . import jobs
    if not events and trigger == "scheduled":
        # Looked, and nothing had changed. Note when, without filling the shop's
        # history with a line that says so every few minutes.
        async with db.transaction() as c:
            await jobs.check_lease(c, connection)
            await c.execute(
                """update pos_connections set cursor = coalesce(cursor,'{}'::jsonb) || $2::jsonb, updated_at=now()
                   where id=$1 and org_id=$3 and status<>'disconnected'""",
                connection_id, cursor_patch, org_id)
        return {"job_id": None, "status": "success", **counts.as_dict()}
    pctx = _proc_ctx(connection, org_id, catalogue=catalogue)
    cursor = connection.get("cursor") or {}
    async with db.transaction() as c:
        await jobs.check_lease(c, connection)
        await _lock_paired_source(c, connection, org_id)
        job_id = await c.fetchval(
            """insert into pos_sync_jobs(org_id,connection_id,trigger,status,cursor_before)
               values($1,$2,$4,'running',$3) returning id""",
            org_id, connection_id, cursor, trigger)
        for ev in events:
            await _process_event(c, pctx, ev, counts, job_id)
        status = counts.status()
        if cursor_patch:
            # Only this stream's keys move; the receipt checkpoint is untouched.
            await c.execute(
                """update pos_connections set cursor = coalesce(cursor,'{}'::jsonb) || $2::jsonb,
                          updated_at=now()
                   where id=$1 and org_id=$3 and status<>'disconnected'""",
                connection_id, cursor_patch, org_id)
        await c.execute(
            """update pos_sync_jobs set status=$2, counts=$3, cursor_after=$4, finished_at=now()
               where id=$1 and org_id=$5""", job_id, status, counts.as_dict(),
            {**cursor, **(cursor_patch or {})}, org_id)
    await db.audit(org_id, None, audit, "pos_connection", connection_id,
                   {"job": str(job_id), **counts.as_dict()})
    db.cache_clear()
    return {"job_id": str(job_id), "status": status, **counts.as_dict()}


# --------------------------------------------------------------------------
# استقبال webhook موقّع: تحقّق التوقيع + حماية إعادة التشغيل (replay) +
# idempotency ثم تطبيق الحدث الواحد عبر نفس المنطق المعزول بالمؤسسة.
# --------------------------------------------------------------------------
class WebhookRejected(Exception):
    """توقيع webhook غير صالح — يُترجَم إلى 401 في الراوتر."""


async def run_webhook(org_id: str, user_id: str | None, connection: dict,
                      headers: dict, body: bytes) -> dict:
    adp = await _adapter_for(connection, org_id)
    verify = getattr(adp, "verify_webhook", None)
    if verify is None or not verify(headers, body):
        raise WebhookRejected("invalid webhook signature")
    connection_id = str(connection["id"])
    event_id = getattr(adp, "event_id_of", lambda b: "")(body)
    # حماية إعادة التشغيل/التكرار على مستوى النقل: نفس event_id لا يُعالَج مرّتين.
    if event_id:
        seen = await db.fetchval(
            "select 1 from pos_webhook_deliveries where connection_id=$1 and event_id=$2", connection_id, event_id)
        if seen:
            return {"status": "duplicate_skipped", "event_id": event_id}
    ev = adp.normalize_webhook(body) if hasattr(adp, "normalize_webhook") else None
    pctx = _proc_ctx(connection, org_id)
    counts = sync_logic.SyncCounts()
    job_id = await db.fetchval(
        """insert into pos_sync_jobs(org_id,connection_id,trigger,status,cursor_before)
           values($1,$2,'webhook','running','{}'::jsonb) returning id""", org_id, connection_id)
    async with db.transaction() as c:
        await _lock_paired_source(c, connection, org_id)
        if event_id and (connection.get('config') or {}).get('paired_lab'):
            seen = await c.fetchval('SELECT 1 FROM pos_webhook_deliveries WHERE connection_id=$1 AND event_id=$2', connection_id, event_id)
            if seen:
                await c.execute("UPDATE pos_sync_jobs SET status='success',counts=$2,finished_at=now() WHERE id=$1", job_id, {'imported': 0, 'updated': 0, 'skipped': 1, 'failed': 0})
                return {'status': 'duplicate_skipped', 'event_id': event_id}
        if ev is not None:
            await _process_event(c, pctx, ev, counts, job_id)
        if event_id:
            await c.execute(
                """insert into pos_webhook_deliveries(org_id,connection_id,event_id,received_at)
                   values($1,$2,$3,now()) on conflict (connection_id,event_id) do nothing""",
                org_id, connection_id, event_id)
    status = counts.status()
    now = dt.datetime.now(dt.timezone.utc)
    await db.execute(
        "update pos_sync_jobs set status=$2, counts=$3, finished_at=now() where id=$1",
        job_id, status, counts.as_dict())
    await db.execute(
        """update pos_connections set last_sync_at=$2,
             last_success_at = case when $3 <> 'failed' then $2 else last_success_at end,
             sync_count = sync_count + 1, updated_at=now()
           where id=$1 and org_id=$4""", connection_id, now, status, org_id)
    db.cache_clear()
    return {"status": "accepted" if status != "failed" else "error", "event_id": event_id, **counts.as_dict()}


# --------------------------------------------------------------------------
# فحص اتصال حقيقي (قراءة فقط): الوصول، جلب عيّنة، صحّة التحويل، دعم webhook.
# --------------------------------------------------------------------------
async def test_connection(connection: dict, org_id: str) -> dict:
    checks: list[dict] = []
    if connection.get("status") == "disconnected":
        # Never contact a source for a connection the owner disconnected.
        return {"ok": False, "checks": [{"name": "connection", "ok": False, "detail": "Connection is disconnected"}]}
    from .adapter import SourceAuthError, SourceTemporaryError
    try:
        adp = await _adapter_for(connection, org_id)
    except (ValueError, SourceAuthError, SourceTemporaryError) as exc:
        return {"ok": False, "checks": [{"name": "adapter", "ok": False, "detail": str(exc)[:200]}]}
    caps = getattr(adp, "capabilities", None)
    sample = []
    try:
        from .adapter import AdapterContext
        import anyio
        ctx = AdapterContext(org_id=org_id, config=connection.get("config") or {}, cursor={})
        # الجلب متزامن (urllib) — ننفّذه في خيط حتى لا نحجب حلقة الأحداث.
        if hasattr(adp, "probe"):
            sample = await anyio.to_thread.run_sync(adp.probe)
        else:
            sample, _ = await anyio.to_thread.run_sync(lambda: adp.fetch_changes(ctx))
        checks.append({"name": "reachable", "ok": True,
                       "detail": f"fetched {len(sample)} event(s) from source"})
    except Exception as exc:  # شبكة/مصادقة/شكل بيانات
        checks.append({"name": "reachable", "ok": False, "detail": str(exc)[:200]})
    if any(ch["name"] == "reachable" and ch["ok"] for ch in checks):
        bad = 0
        for ev in sample[:50]:
            try:
                ev.validate()
            except Exception:
                bad += 1
        checks.append({"name": "transform", "ok": bad == 0,
                       "detail": f"{len(sample[:50]) - bad}/{len(sample[:50])} sample events valid"})
    checks.append({"name": "webhook", "ok": bool(caps and caps.webhook),
                   "detail": "signed webhook supported" if (caps and caps.webhook) else "pull-only"})
    core_ok = all(ch["ok"] for ch in checks if ch["name"] in ("reachable", "transform"))
    return {"ok": core_ok, "checks": checks, "capabilities": caps.as_dict() if caps else {}}


async def _record_error(c, org_id, connection_id, job_id, ev: "model.Event", message: str):
    try:
        payload = {"type": ev.type, "external_id": ev.external_id,
                   "payload": ev.payload.canonical() if hasattr(ev.payload, "canonical") else None}
    except Exception:
        payload = {"type": getattr(ev, "type", None), "external_id": getattr(ev, "external_id", None)}
    # One record, one open error: a retry that fails again is the same problem
    # seen again, and counting it twice told the shop it had more than it does.
    again = await c.fetchval(
        """update pos_sync_errors set payload=$5, error=$6, job_id=$7
           where id = (select id from pos_sync_errors
                        where org_id=$1 and connection_id=$2 and event_type is not distinct from $3
                          and external_id is not distinct from $4 and status='open'
                        order by created_at limit 1)
           returning id""",
        org_id, connection_id, getattr(ev, "type", None), getattr(ev, "external_id", None), payload, message, job_id)
    if again:
        return again
    return await c.fetchval(
        """insert into pos_sync_errors(org_id,connection_id,job_id,event_type,external_id,payload,error)
           values($1,$2,$3,$4,$5,$6,$7) returning id""",
        org_id, connection_id, job_id, getattr(ev, "type", None), getattr(ev, "external_id", None), payload, message)


async def _adopt(c, org_id: str, connection_id: str, existing) -> None:
    """تبنّي سجلّ مصدر قائم للاتصال الحالي: يعيد توجيه السجلّ والسطر الداخلي
    إلى connection_id الجديد دون أي استيراد مكرّر (يُستخدم عند إعادة الربط أو
    عند وجود اتصال ثانٍ لنفس الحساب)."""
    await c.execute("update pos_source_records set connection_id=$1 where id=$2 and org_id=$3",
                    connection_id, existing["id"], org_id)
    iid, ent = existing["internal_id"], existing["entity"]
    if iid and ent == "sales":
        await c.execute("update sales set pos_connection_id=$1 where id=$2 and org_id=$3 and pos_connection_id=$4",
                        connection_id, iid, org_id, existing["connection_id"])
    elif iid and ent == "products":
        await c.execute("update products set pos_connection_id=$1 where id=$2 and org_id=$3 and pos_connection_id=$4",
                        connection_id, iid, org_id, existing["connection_id"])


async def _upsert_source_record(c, org_id, connection_id, provider_code, account_ref,
                                ev: "model.Event", internal_id: str, chash: str) -> None:
    occurred = None
    try:
        occurred = model._to_utc(ev.occurred_at)
    except model.InvalidEvent:
        pass
    await c.execute(
        """insert into pos_source_records(org_id,connection_id,provider_code,account_ref,event_type,external_id,
                                          entity,internal_id,content_hash,source_version,occurred_at,updated_at)
           values($1,$2,$3,$4,$5,$6,$7,$8,$9,$10,$11,now())
           on conflict (org_id,provider_code,account_ref,entity,external_id)
           do update set connection_id=excluded.connection_id, event_type=excluded.event_type,
                         internal_id=excluded.internal_id, content_hash=excluded.content_hash,
                         source_version=excluded.source_version, occurred_at=excluded.occurred_at, updated_at=now()""",
        org_id, connection_id, provider_code, account_ref, ev.type, ev.external_id, ev.entity(),
        (internal_id or None), chash, ev.version_key(), occurred)

async def run_stream(org_id: str, connection: dict, stream: str,
                     trigger: str = "scheduled") -> dict:
    """One catalogue or inventory pass (T2.2).

    Permissions are read from the consent that was actually granted: a connection
    authorized before the scopes widened is reported as needing re-consent and is
    **not** called, so it keeps importing sales and spends none of the merchant's
    request budget earning a 403. Events go through the ordinary event path, so a
    replayed balance is a duplicate and a changed one an update — never a second
    stock adjustment — and a catalogue change can only touch a product this
    connection owns.
    """
    import anyio

    from . import jobs, loyverse_oauth  # noqa: F401 - jobs is imported by apply_events
    if stream not in ("catalog", "inventory"):
        raise ValueError("Unsupported stream")
    if connection["provider_code"] == "woocommerce":
        # A product event carries a cost only when the shop keeps one, and only the
        # connection that created the product may write it; a balance is a quantity.
        adp = await _adapter_for(connection, org_id)
        ctx = adapter.AdapterContext(org_id=org_id, config=connection.get("config") or {},
                                     cursor=connection.get("cursor") or {}, retry=connection.get("_named") or [])
        fetch = adp.fetch_catalog if stream == "catalog" else adp.fetch_inventory
        events, cursor_patch = await anyio.to_thread.run_sync(lambda: fetch(ctx))
        fetched = len(events)
        if stream == "inventory":
            events = await _changed_balances(org_id, connection, events)
        else:
            await _remember_store(org_id, connection, adp)
        result = await apply_events(org_id, connection, list(events), cursor_patch=cursor_patch,
                                    trigger=trigger,
                                    catalogue=(stream == "catalog"), audit=f"pos.{stream}_sync")
        return {**result, "fetched": fetched}
    if connection["provider_code"] != "loyverse":
        return {"status": "skipped", "error": "unsupported_provider"}
    granted = await loyverse_oauth.granted_for(connection["account_ref"], str(connection["org_id"]))
    missing = loyverse_oauth.missing_scopes(granted, stream)
    if missing:
        return {"status": "skipped", "error": "reconsent_required", "missing": list(missing)}
    adp = await _adapter_for(connection, org_id)
    cursor = dict(connection.get("cursor") or {})
    if stream == "inventory" and await _balances_now_known(org_id, connection):
        # Loyverse serves only balances that changed since the checkpoint, so one
        # that failed is never offered again. Read them all once.
        cursor.pop("inventory_updated_at_min", None)
    ctx = adapter.AdapterContext(org_id=org_id, config=connection.get("config") or {}, cursor=cursor)
    fetch = adp.fetch_catalog if stream == "catalog" else adp.fetch_inventory
    events, cursor_patch = await anyio.to_thread.run_sync(lambda: fetch(ctx))
    if stream == "catalog":
        # STORES_READ is a core scope, so the store list is always readable.
        await refresh_stores(org_id, connection, adp)
        if loyverse_oauth.capability_available(granted, "employees"):
            await _refresh_employees(org_id, connection, adp)
    result = await apply_events(org_id, connection, list(events), cursor_patch=cursor_patch,
                                trigger=trigger,
                                catalogue=(stream == "catalog"), audit=f"pos.{stream}_sync")
    return {**result, "fetched": len(events)}


async def _balances_now_known(org_id: str, connection: dict) -> bool:
    """Is there a balance that failed for want of a product IDRAK now has?"""
    return bool(await db.fetchval(
        """select 1 from pos_sync_errors e
           join pos_entity_map m on m.org_id=e.org_id and m.connection_id=e.connection_id
                and m.kind='product' and m.external_id=split_part(e.external_id, ':', 1)
           where e.org_id=$1 and e.connection_id=$2 and e.event_type='inventory' and e.status='open'
           limit 1""", org_id, connection["id"]))


async def known_withdrawals(org_id: str, connection: dict, events: list) -> list:
    """Leave out orders that stopped being a sale before IDRAK ever held one.

    A store lists every unpaid basket the same way it lists a sale put back on
    hold. Only the second takes something out of the books.
    """
    from . import woocommerce
    gone = [ev.external_id for ev in events if isinstance(ev, woocommerce.Withdrawn)]
    if not gone:
        return events
    held = {r["external_id"] for r in await db.fetch(
        """select external_id from pos_source_records where org_id=$1 and provider_code=$2 and account_ref=$3
             and entity='sales' and external_id = any($4::text[])""",
        org_id, connection["provider_code"], connection["account_ref"], gone)}
    return [ev for ev in events if not isinstance(ev, woocommerce.Withdrawn) or ev.external_id in held]


async def _changed_balances(org_id: str, connection: dict, events: list) -> list:
    """Only the balances that differ from what IDRAK shows for that product.

    A store states every balance on every pass, stamped with the moment it was
    read, so each one looked new and was written again. Comparing with the level
    itself costs one query, writes nothing when nothing moved, and puts right a
    level that drifted, which comparing with the last message would not.
    """
    if not events:
        return []
    rows = await db.fetch(
        """select r.external_id, il.quantity::text quantity from pos_source_records r
           join inventory_levels il on il.org_id=r.org_id and il.id=nullif(r.internal_id::text,'')::uuid
           where r.org_id=$1 and r.provider_code=$2 and r.account_ref=$3 and r.entity='inventory_levels'
             and r.connection_id=$4
             and not exists (select 1 from pos_sync_errors e where e.connection_id=$4
                               and e.external_id=r.external_id and e.status='open')""",
        org_id, connection["provider_code"], connection["account_ref"], connection["id"])
    held = {r["external_id"]: Decimal(r["quantity"]) for r in rows}
    return [ev for ev in events
            if ev.type != model.EVENT_INVENTORY or held.get(ev.external_id) != model.q3(ev.payload.delta)]


async def _remember_store(org_id: str, connection: dict, adp) -> None:
    """Note who the store is, for connections made before IDRAK asked."""
    if (connection.get("config") or {}).get("store_uuid"):
        return
    import anyio
    from .adapter import SourceAuthError, SourceTemporaryError
    try:
        who = await anyio.to_thread.run_sync(adp.client.identity)
    except (SourceAuthError, SourceTemporaryError):
        return
    if who.get("store_uuid"):
        await db.execute(
            """update pos_connections set config = coalesce(config,'{}'::jsonb) || $3::jsonb
               where id=$1 and org_id=$2""", connection["id"], org_id,
            {k: v for k, v in who.items() if v})


async def refresh_stores(org_id: str, connection: dict, adp) -> dict:
    """Keep the store list and the branch map current (T2.3).

    A store the merchant adds later gets a branch of its own, so its receipts stop
    raising unmapped-store conflicts. A store that is merely renamed keeps the
    branch and the mapping it already has: the mapping is by store id, never by
    name, and IDRAK's own branch name is the owner's to choose. An existing
    mapping is never reassigned, and a store with sales already imported under a
    branch chosen before mapping existed is left for review rather than split.
    """
    import anyio

    names = await anyio.to_thread.run_sync(adp.fetch_stores)
    if not names:
        return {"added": 0, "mapped": 0}
    added = mapped = 0
    async with db.transaction() as c:
        row = await c.fetchrow(
            """select config from pos_connections where id=$1 and org_id=$2
               and status<>'disconnected' for update""", connection["id"], org_id)
        if not row:
            return {"added": 0, "mapped": 0}
        cfg = dict(row["config"] or {})
        known = dict(cfg.get("store_names") or {})
        branch_map = dict(cfg.get("branch_map") or {})
        legacy = set(cfg.get("allowed_store_ids") or []) - set(branch_map)
        renamed = 0
        for store_id, name in sorted(names.items()):
            if store_id not in known:
                added += 1
            elif known[store_id] != name:
                # Recorded, so the connection shows what the merchant calls it now.
                # The branch it maps to does not move, and IDRAK's own branch name
                # is left exactly as the owner set it.
                renamed += 1
        fresh = await branches.map_stores(c, org_id, {s: n for s, n in names.items() if s not in legacy}, branch_map)
        branch_map |= fresh
        mapped = len(fresh)
        if not (added or mapped or renamed):
            return {"added": 0, "mapped": 0}
        cfg["store_names"] = {**known, **names}
        cfg["branch_map"] = branch_map
        cfg["allowed_store_ids"] = sorted(set(cfg.get("allowed_store_ids") or []) | set(names))
        await c.execute(
            """update pos_connections set config = coalesce(config,'{}'::jsonb) || $2::jsonb,
                      updated_at=now()
               where id=$1 and org_id=$3""", connection["id"],
            {"store_names": cfg["store_names"], "branch_map": cfg["branch_map"],
             "allowed_store_ids": cfg["allowed_store_ids"]}, org_id)
    if mapped:
        await db.audit(org_id, None, "pos.stores_mapped", "pos_connection", str(connection["id"]),
                       {"added": added, "mapped": mapped})
    return {"added": added, "mapped": mapped, "renamed": renamed}


async def _refresh_employees(org_id: str, connection: dict, adp) -> int:
    """Store employee_id -> name for attribution. Names come from /employees only;
    a receipt naming an id we have never seen stays unattributed."""
    import anyio

    names = await anyio.to_thread.run_sync(adp.fetch_employees)
    if not names:
        return 0
    await db.execute(
        """update pos_connections set config = coalesce(config,'{}'::jsonb) || $2::jsonb, updated_at=now()
           where id=$1 and org_id=$3""", connection["id"], {"employee_names": names}, org_id)
    return len(names)
