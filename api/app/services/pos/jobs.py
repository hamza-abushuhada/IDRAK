"""Durable Connect sync jobs. One worker invocation processes one cursor window."""

import asyncio
import random
import time

from ... import db
from . import coverage, pipeline
from .adapter import SourceAuthError, SourceTemporaryError


class LostLease(Exception):
    """The connection was cancelled or another worker can now own this window."""


async def reserve_loyverse_request(org_id, account_ref) -> None:
    """Atomically reserve one HTTP request across all jobs for a merchant.

    ON CONFLICT serializes contenders. The 301st request can replace the oldest
    timestamp only when it leaves the rolling window. Never sleep inside a worker.
    """
    reserved = await db.fetchval(
        """insert into pos_loyverse_budget as b(org_id, account_ref, requests)
           select $1, $2, array[clock_timestamp()]
           where exists (select 1 from pos_connections
                         where org_id=$1 and provider_code='loyverse' and account_ref=$2
                           and status <> 'disconnected')
           on conflict (account_ref) do update set
               requests = array_append(case when cardinality(b.requests) < 300 then b.requests
                                            else b.requests[2:300] end, clock_timestamp())
           where b.org_id=excluded.org_id and (cardinality(b.requests) < 300
                 or b.requests[1] <= clock_timestamp() - interval '300 seconds')
           returning true""", org_id, account_ref)
    if not reserved:
        raise SourceTemporaryError("Loyverse request budget unavailable")


# More records than this named by notifications and still waiting means the shop
# changed something in bulk; the ordinary read by date is the better way to see it.
MAX_NAMED = 100

# Add what a notification names to what an open job already carries, each once.
_MERGE_NAMED = """payload = pos_jobs.payload || jsonb_build_object('named', (
                   select coalesce(jsonb_agg(v), '[]'::jsonb) from (
                       select distinct v from jsonb_array_elements(
                           coalesce(pos_jobs.payload->'named','[]'::jsonb)
                           || coalesce(excluded.payload->'named','[]'::jsonb)) v limit 200) n))"""


async def enqueue(org_id, connection_id, *, kind="incremental", trigger="manual", user_id=None, conn=None,
                  named=()):
    """Return the open job ID, or None for an unavailable connection.

    A webhook arriving during a pull requires another pass. While already
    queued, coalescing must preserve backoff and the current attempt count.
    `named` are the source's own ids a notification was about, read by number as
    well as by date, so a store whose clock runs ahead is not missed.
    """
    if kind not in ("initial_import", "incremental") or trigger not in ("manual", "scheduled", "webhook", "initial"):
        raise ValueError("Unsupported sync job")
    from .pipeline import sales_blocked
    provider = await (conn or db).fetchval(
        "select provider_code from pos_connections where org_id=$1 and id=$2", org_id, connection_id)
    if provider and sales_blocked(provider):
        # A source whose sales may not be written yet gets no sync job at all,
        # so nothing is left queued waiting for a policy decision.
        return None
    payload = {"trigger": "initial" if kind == "initial_import" else trigger,
               "user_id": str(user_id) if user_id else None,
               **({"named": [str(n) for n in named]} if named else {})}
    job_id = await (conn or db).fetchval(
        f"""with live as (
               select org_id, id from pos_connections where org_id=$1 and id=$2
                 and (status='connected' or (status='error' and $5 and last_error is distinct from 'reconnect_required'))
               for update
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select org_id, id, $3, $4 from live
           on conflict (org_id, connection_id)
               where kind in ('initial_import','incremental') and state in ('queued','leased')
           do update set rerun = pos_jobs.state='leased', updated_at=now(), {_MERGE_NAMED}
           returning id""", org_id, connection_id, kind, payload, trigger == "manual")
    return str(job_id) if job_id else None


MAINTENANCE_KINDS = ("reconcile", "webhook_health")
# Catalogue and inventory: their own kinds, so a long catalogue pass never blocks
# a sale window and vice versa.
STREAM_KINDS = ("catalog", "inventory")
# The providers whose sales the durable queue schedules and works. One list, so
# the in-process fallback loop in main.py can stand aside for exactly these and
# no connection is ever driven by two schedulers at once.
QUEUED_PROVIDERS = ("loyverse", "woocommerce")
BACKGROUND_KINDS = MAINTENANCE_KINDS + STREAM_KINDS
# A parked connection is re-admitted by maintenance at most this often. Bounded by
# the daily schedule as well, so a faulting worker cannot spin.
READMIT_AFTER = "6 hours"
# How stale a connection must be before a scheduler tick queues it again. It has
# to be clearly shorter than the time between ticks: at fifteen minutes, equal to
# the tick itself, a shop synced ten seconds after one tick was "not due yet" at
# the next, and every shop was in fact read only every second tick.
DUE_AFTER = "4 minutes"
# While somebody is looking at the app, how old the data may be before it asks.
OPEN_APP_AFTER = "2 minutes"

# What a spent retry budget leaves on the connection, by cause. Neither value is
# a reconnect reason: the credentials are still good, so the merchant is told
# what broke, not sent back through an authorisation they do not need.
STOPPED_BY = {"temporarily_unavailable": coverage.SOURCE_UNREACHABLE,
              "worker_error": coverage.SYNC_FAILED,
              "lease_expired": coverage.SYNC_FAILED}


async def enqueue_maintenance(org_id, connection_id, kind, *, conn=None) -> str | None:
    """Queue one reconcile or webhook_health pass. Never duplicates an open one.

    Maintenance must still reach a connection parked by our own fault, so a
    non-reconnect error does not disqualify it; revoked access does.
    """
    if kind not in MAINTENANCE_KINDS:
        raise ValueError("Unsupported maintenance job")
    job_id = await (conn or db).fetchval(
        """with live as (
               select org_id, id from pos_connections where org_id=$1 and id=$2
                 and (status='connected' or (status='error' and last_error is distinct from 'reconnect_required'))
               for update
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select org_id, id, $3, '{"trigger":"scheduled"}'::jsonb from live
           on conflict (org_id, connection_id, kind)
               where kind in ('reconcile','webhook_health') and state in ('queued','leased')
           do nothing
           returning id""", org_id, connection_id, kind)
    return str(job_id) if job_id else None


async def enqueue_stream(org_id, connection_id, kind, *, trigger="scheduled", named=(), conn=None) -> str | None:
    """Queue one catalogue or inventory pass. Never duplicates an open one, so a
    burst of items.update webhooks costs one pass, not one per notification.

    A notification that lands while a pass is running asks for one more after it:
    the running pass may already have read past the thing that changed.
    """
    if kind not in STREAM_KINDS:
        raise ValueError("Unsupported stream job")
    job_id = await (conn or db).fetchval(
        f"""with live as (
               select org_id, id from pos_connections where org_id=$1 and id=$2
                 and (status='connected' or (status='error' and last_error is distinct from 'reconnect_required'))
               for update
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select org_id, id, $3, $4 from live
           on conflict (org_id, connection_id, kind)
               where kind in ('catalog','inventory') and state in ('queued','leased')
           do update set rerun = pos_jobs.state='leased', updated_at=now(), {_MERGE_NAMED}
           returning id""", org_id, connection_id, kind,
        {"trigger": trigger, **({"named": [str(n) for n in named]} if named else {})})
    return str(job_id) if job_id else None


async def schedule_streams_due(kind, *, every="24 hours", limit=50) -> int:
    """Queue the connections whose last pass of this stream is older than `every`.

    The stream records its own completion in the connection cursor, so this needs
    no extra table and cannot be confused with a sale checkpoint.

    A WooCommerce store belongs here even though its sales are held back: a
    product carries no cost and a balance is a quantity, so the catalogue and the
    stock are safe to keep current while the cost policy is decided.
    """
    if kind not in STREAM_KINDS:
        raise ValueError("Unsupported stream job")
    checked = f"{kind}_checked_at"
    return await db.fetchval(
        """with due as (
               select p.org_id, p.id
               from pos_connections p
               where p.provider_code in ('loyverse','woocommerce')
                 and (p.status='connected' or (p.status='error' and p.last_error is distinct from 'reconnect_required'))
                 and (p.cursor->>$1 is null
                      or (p.cursor->>$1)::timestamptz < now()-($2::text)::interval)
               order by p.cursor->>$1 nulls first, p.id
               for update of p skip locked limit $3
           ), inserted as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, $4, '{"trigger":"scheduled"}'::jsonb from due
               on conflict do nothing returning id
           )
           select count(*) from inserted""", checked, every, limit, kind)


async def schedule_maintenance_due(kind, *, every="24 hours", limit=50) -> int:
    """Queue the connections whose last pass of this kind is older than `every`."""
    if kind not in MAINTENANCE_KINDS:
        raise ValueError("Unsupported maintenance job")
    return await db.fetchval(
        """with due as (
               select p.org_id, p.id
               from pos_connections p
               left join lateral (
                   select checked_at from pos_reconcile_runs
                   where org_id=p.org_id and connection_id=p.id and kind=$1
                   order by checked_at desc limit 1
               ) last_run on true
               where p.provider_code = any($4::text[])
                 and (p.status='connected' or (p.status='error' and p.last_error is distinct from 'reconnect_required'))
                 and (last_run.checked_at is null or last_run.checked_at < now()-($2::text)::interval)
               order by last_run.checked_at nulls first, p.id
               for update of p skip locked limit $3
           ), inserted as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, $1, '{"trigger":"scheduled"}'::jsonb from due
               on conflict do nothing returning id
           )
           select count(*) from inserted""", kind, every, limit, list(QUEUED_PROVIDERS))


async def readmit_parked(org_id, connection_id) -> bool:
    """Give a connection parked by our own fault one more chance, at most every
    READMIT_AFTER. Revoked access and a live or queued job are never touched, and
    an exhausted source outage already returns through schedule_due.
    """
    job_id = await db.fetchval(
        f"""with latest as (
               select j.id, j.state, j.last_error, j.updated_at
               from pos_jobs j join pos_connections p on (p.org_id,p.id)=(j.org_id,j.connection_id)
               where j.org_id=$1 and j.connection_id=$2 and j.kind in ('initial_import','incremental')
                 and p.status <> 'disconnected' and p.last_error is distinct from 'reconnect_required'
               order by j.created_at desc limit 1
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select $1, $2, 'incremental', '{{"trigger":"scheduled"}}'::jsonb from latest
           where state='failed' and last_error in ('lease_expired','worker_error')
             and updated_at < now()-interval '{READMIT_AFTER}'
           on conflict do nothing
           returning id""", org_id, connection_id)
    return job_id is not None


async def schedule_readmissions(limit: int = 50) -> int:
    """Readmit every connection parked by a transport failure, not just Loyverse.

    `readmit_parked` has always known how to give a parked link another chance,
    but its only caller is the reconcile pass, and reconcile is scheduled for
    Loyverse alone. So a WooCommerce store that went unreachable spent its eight
    attempts, was excluded from `schedule_due` by the very error that parked it,
    and then had nothing left in the system that would ever try it again —
    permanently stuck, with no merchant action that could help short of
    reconnecting. This applies the mechanism that already exists to every
    provider that uses the queue, on the same six-hour gate, so a store that
    comes back on the air is picked up by itself.
    """
    return await db.fetchval(
        f"""with parked as (
               select p.org_id, p.id
               from pos_connections p
               join lateral (
                   select j.state, j.last_error, j.updated_at from pos_jobs j
                   where j.org_id=p.org_id and j.connection_id=p.id
                     and j.kind in ('initial_import','incremental')
                   order by j.created_at desc limit 1
               ) latest on true
               where p.provider_code = any($1::text[]) and p.status <> 'disconnected'
                 and p.last_error is distinct from 'reconnect_required'
                 and p.config @> '{{"auto_sync":true}}'::jsonb
                 and latest.state='failed' and latest.last_error in ('lease_expired','worker_error')
                 and latest.updated_at < now()-interval '{READMIT_AFTER}'
               order by latest.updated_at
               for update of p skip locked limit $2
           ), inserted as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, 'incremental', '{{"trigger":"scheduled"}}'::jsonb from parked
               on conflict do nothing returning id
           )
           select count(*) from inserted""", list(QUEUED_PROVIDERS), limit)


async def schedule_due() -> int:
    """Fill gaps between notifications without resetting a retry or a live lease."""
    return await db.fetchval(
        """with due as (
               select p.org_id, p.id
               from pos_connections p
               left join lateral (
                   select state, last_error from pos_jobs
                   where org_id=p.org_id and connection_id=p.id and kind in ('initial_import','incremental')
                   order by created_at desc limit 1
               ) latest on true
               where p.provider_code = any($1::text[]) and p.status='connected'
                 and p.config @> '{"auto_sync":true}'::jsonb
                 and (p.last_sync_at is null or p.last_sync_at < now()-$2::text::interval)
                 and coalesce(latest.state,'') not in ('queued','leased')
                 and (latest.state='failed' and latest.last_error in ('lease_expired','worker_error')) is not true
               order by p.last_sync_at nulls first, p.id
               for update of p skip locked limit 50
           ), inserted as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, 'incremental', '{"trigger":"scheduled"}'::jsonb from due
               on conflict do nothing returning id
           )
           select count(*) from inserted""", list(QUEUED_PROVIDERS), DUE_AFTER)


async def enqueue_stale(org_id, *, older_than=OPEN_APP_AFTER) -> list[str]:
    """Queue this business's own connections that have not been read lately.

    Asked for by an open app, so a merchant looking at the dashboard is not
    waiting for the platform's next tick. A connection already queued, running,
    backing off or waiting for its owner is left exactly as it is.
    """
    rows = await db.fetch(
        """with due as (
               select p.org_id, p.id from pos_connections p
               where p.org_id=$1 and p.provider_code = any($2::text[]) and p.status='connected'
                 and p.config @> '{"auto_sync":true}'::jsonb
                 and (p.last_sync_at is null or p.last_sync_at < now()-$3::text::interval)
                 and not exists (
                     select 1 from pos_jobs j where j.org_id=p.org_id and j.connection_id=p.id
                       and j.kind in ('initial_import','incremental')
                       and (j.state in ('queued','leased')
                            or (j.state='failed' and j.updated_at > now()-interval '10 minutes')))
               order by p.last_sync_at nulls first
               for update of p skip locked limit 5
           ), streams as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, k, '{"trigger":"scheduled"}'::jsonb
                 from due cross join unnest(array['catalog','inventory']) k
               on conflict do nothing
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select org_id, id, 'incremental', '{"trigger":"scheduled"}'::jsonb from due
           on conflict do nothing returning connection_id""", org_id, list(QUEUED_PROVIDERS), older_than)
    return [r["connection_id"] for r in rows]


async def request_sync(org_id, connection_id, user_id=None) -> dict | None:
    """A person asks for this connection to be read now.

    While it is already being read, that is the answer: nothing is queued and no
    second worker is started beside the first, which is how a manual sync once
    collided with a first import. Otherwise the whole connection is queued once,
    however many people press at the same moment, and anything waiting out a
    backoff is brought forward, because somebody asking is a reason to try now.
    """
    async with db.transaction() as c:
        alive = await c.fetchval(
            """select id from pos_connections where org_id=$1 and id=$2
                 and (status='connected' or (status='error' and last_error is distinct from 'reconnect_required'))
               for update""", org_id, connection_id)
        if not alive:
            return None
        running = await c.fetchval(
            """select id from pos_jobs where org_id=$1 and connection_id=$2 and state='leased'
                 and kind in ('initial_import','incremental','catalog','inventory')
                 and lease_until > clock_timestamp() limit 1""", org_id, connection_id)
        if running:
            return {"status": "already_running", "job_id": str(running)}
        job_id = await enqueue(org_id, connection_id, user_id=user_id, conn=c)
        for stream in STREAM_KINDS:
            await enqueue_stream(org_id, connection_id, stream, trigger="manual", conn=c)
        await c.execute(
            """update pos_jobs set run_after=now(), updated_at=now()
               where org_id=$1 and connection_id=$2 and state='queued' and run_after > now()""",
            org_id, connection_id)
    return {"status": "queued", "job_id": job_id}


async def _due_now(org_id, connection_id) -> bool:
    return bool(await db.fetchval(
        """select 1 from pos_jobs j join pos_connections p on (p.org_id,p.id)=(j.org_id,j.connection_id)
           where j.org_id=$1 and j.connection_id=$2 and j.state='queued' and j.run_after<=now()
             and j.kind in ('initial_import','incremental','catalog','inventory')
             and (p.status='connected' or (p.status='error' and p.last_error is distinct from 'reconnect_required'))
           limit 1""", org_id, connection_id))


async def refresh(org_id, connection_id, *, budget_seconds: float = 170) -> dict:
    """Work everything queued for one connection now, in the order it depends on.

    The catalogue first, because a sale can only be filed under a product that
    exists. Then the sales, window after window, until the history the owner asked
    for is in: a first import used to stop at one window and leave the rest to the
    scheduler, a few weeks of history every quarter of an hour. The stock last,
    so what is shown is the balance after those sales.

    Then again, for as long as something new was asked for meanwhile. A sale rung
    up while the last one was being read only marks the running job, and with
    nobody to come back for it that sale used to wait for the next schedule.
    """
    started = time.monotonic()
    windows, outcome = 0, {"status": "idle"}
    while True:
        worked = (await run_maintenance(1, 60, ("catalog",), org_id, connection_id))["processed"]
        while time.monotonic() - started < budget_seconds:
            latest = await run_one(org_id, connection_id)
            if latest["status"] != "idle":
                outcome, worked = latest, worked + 1
            if latest["status"] != "queued":
                break
            windows += 1
        worked += (await run_maintenance(1, 60, ("inventory",), org_id, connection_id))["processed"]
        if not worked or time.monotonic() - started >= budget_seconds or not await _due_now(org_id, connection_id):
            return {"windows": windows, "status": outcome["status"]}


async def drain(budget_seconds: float = 200, workers: int = 3) -> dict:
    """Work the whole queue in one scheduler tick, several connections at a time.

    Almost all of a pass is waiting for a merchant's own server, so taking the
    connections one after another made each shop's freshness depend on how slow
    the others were. The claims are fenced, so two workers never share a job.
    """
    async def together(run):
        return await asyncio.gather(*(run() for _ in range(workers)))

    started = time.monotonic()
    left = lambda: max(0.0, budget_seconds - (time.monotonic() - started))  # noqa: E731
    before = await together(lambda: run_maintenance(20, min(60, left()), ("catalog",)))
    sales = await together(lambda: run_due(20, min(120, left())))
    after = await together(lambda: run_maintenance(20, min(60, left()), ("inventory",)))
    failed = sum(r["failed"] for r in sales)
    states = {r["status"] for r in sales}
    status = next((s for s in ("failed", "success", "retry") if s in states), "idle")
    return {"processed": sum(r["processed"] for r in sales), "failed": failed, "status": status,
            "streams": sum(r["processed"] for r in before + after)}


async def cancel(c, org_id, connection_id):
    """Invalidate pending work inside the disconnect/reconnect transaction."""
    await c.execute(
        """update pos_jobs set state='cancelled', lease_token=null, lease_until=null, updated_at=now()
           where org_id=$1 and connection_id=$2 and state in ('queued','leased')""", org_id, connection_id)


async def claim(org_id=None, connection_id=None, kinds=("incremental", "initial_import")):
    """Commit a fenced lease before doing network I/O. Only cron claims globally.

    Sync and maintenance claim from the same table through disjoint kind sets, so
    neither can take the other's work or block it.
    """
    if (org_id is None) != (connection_id is None):
        raise ValueError("Scoped claims require both organization and connection")
    kinds = list(kinds)
    if not kinds or any(k not in ("incremental", "initial_import", *BACKGROUND_KINDS) for k in kinds):
        raise ValueError("Unsupported job kind")
    async with db.transaction() as c:
        row = await c.fetchrow(
            """select j.id as job_id, j.kind, j.payload, j.attempts, j.max_attempts, j.had_errors,
                      p.id, p.org_id, p.provider_code, p.account_ref, p.config, p.cursor, p.status
               from pos_jobs j join pos_connections p on (p.org_id,p.id)=(j.org_id,j.connection_id)
               where ($1::uuid is null or (j.org_id=$1 and j.connection_id=$2))
                 and j.kind = any($3::text[])
                 and (p.status='connected' or (p.status='error' and p.last_error is distinct from 'reconnect_required'))
                 and ((j.state='queued' and j.run_after<=now())
                      or (j.state='leased' and j.lease_until<=now()))
               order by coalesce(j.lease_until,j.run_after), j.id
               for update of j skip locked limit 1""", org_id, connection_id, kinds)
        if not row:
            return None
        if row["attempts"] >= row["max_attempts"]:
            # A crash on the last attempt must not leave an unclaimable lease.
            # The connection is taken only if it is free: this claim already holds
            # the job, and everyone else takes the connection first.
            if not await c.fetchval("select 1 from pos_connections where org_id=$1 and id=$2 for update skip locked",
                                    row["org_id"], row["id"]):
                return None
            await c.execute(
                """update pos_jobs set state='failed', last_error='lease_expired',
                          lease_until=null, lease_token=null, updated_at=now()
                   where org_id=$1 and id=$2""", row["org_id"], row["job_id"])
            # This is an ending too, and just as silent as the one _finish used
            # to keep to itself: the window dies here and nothing retries it.
            await c.execute(
                """update pos_connections set last_error=$3, updated_at=now()
                   where org_id=$1 and id=$2 and status in ('connected','error')
                     and last_error is distinct from 'reconnect_required'""",
                row["org_id"], row["id"], STOPPED_BY["lease_expired"])
            return None
        # What was named so far becomes what this pass reads. Anything named from
        # here on, the same record again included, is news this pass may miss, so
        # it collects separately for the next one. A pass that failed left its
        # own list behind, and that is read again too.
        leased = await c.fetchrow(
            """update pos_jobs set state='leased', attempts=attempts+1, lease_token=gen_random_uuid(),
                      lease_until=clock_timestamp()+interval '6 minutes', updated_at=now(), rerun=false,
                      payload = case when payload ? 'named' then (payload - 'named') || jsonb_build_object(
                          'reading', coalesce(payload->'reading','[]'::jsonb) || (payload->'named')) else payload end
               where org_id=$1 and id=$2 returning lease_token, payload, clock_timestamp() claimed_at""",
            row["org_id"], row["job_id"])
        token = leased["lease_token"]
    job = db.row(row)
    job["payload"], job["claimed_at"] = leased["payload"], leased["claimed_at"]
    job["attempts"] += 1
    connection = {k: job.pop(k) for k in ("id", "org_id", "provider_code", "account_ref", "config", "cursor", "status")}
    connection["_queue_lease"] = {"id": job["job_id"], "token": str(token)}
    connection["_named"] = (job["payload"] or {}).get("reading") or []
    job["connection"] = connection
    return job


async def check_lease(c, connection):
    """Fence writes inside the same transaction as events and the checkpoint."""
    lease = connection.get("_queue_lease")
    if not lease:
        return
    # Match enqueue/disconnect lock order. A stale worker must never overwrite
    # the new owner's cursor, failure state or imported records.
    active = await c.fetchval(
        """select true from pos_connections where org_id=$1 and id=$2
             and (status='connected' or (status='error' and last_error is distinct from 'reconnect_required'))
           for update""", connection["org_id"], connection["id"])
    if not active:
        raise LostLease()
    rerun = await c.fetchval(
        """select rerun from pos_jobs where org_id=$1 and connection_id=$2 and id=$3
             and state='leased' and lease_token=$4 and lease_until>clock_timestamp() for update""",
        connection["org_id"], connection["id"], lease["id"], lease["token"])
    if rerun is None:
        raise LostLease()
    return rerun


def retry_delay(attempts: int) -> float:
    """Equal jitter, reaching a maximum delay of 30 minutes."""
    ceiling = min(1800, 15 * 2 ** min(attempts, 7))
    return random.uniform(ceiling / 2, ceiling)


async def _finish(job, result):
    connection = job["connection"]
    org_id = connection["org_id"]
    attempts = job["attempts"]
    state = result["status"]
    error = result.get("error")
    delay = 0
    async with db.transaction() as c:
        rerun = await check_lease(c, connection)
        if error == "reconnect_required":
            state = "failed"
            await c.execute(
                """update pos_connections set status='error', last_error='reconnect_required',
                          last_sync_at=now(), updated_at=now()
                   where org_id=$1 and id=$2 and status in ('connected','error')""", org_id, connection["id"])
        elif error in ("temporarily_unavailable", "worker_error"):
            state = "failed"
            if attempts < job["max_attempts"]:
                state = "queued"
                delay = retry_delay(attempts)
            else:
                # The budget is spent: nothing will try again until a readmission
                # window, which can be six hours away. Production showed what the
                # silence costs — a store off the air for seven hours, its job
                # dead after eight attempts, and the screen still a green tick,
                # because this failure lived only on the job row. It is written
                # onto the connection so every surface that reads health sees it.
                # `status` is deliberately left alone: schedule_due only considers
                # a 'connected' row, so flipping it to 'error' here would be the
                # one thing that makes the outage permanent.
                await c.execute(
                    """update pos_connections set last_error=$3, updated_at=now()
                       where org_id=$1 and id=$2 and status in ('connected','error')
                         and last_error is distinct from 'reconnect_required'""",
                    org_id, connection["id"], STOPPED_BY.get(error, coverage.SYNC_FAILED))
        else:
            if state in ("partial", "failed"):
                error = "records_failed"
                job["had_errors"] = True
            if result.get("has_more") or rerun:
                # The cursor has committed. The next window gets its own retry allowance.
                state, attempts = "queued", 0
            elif job["had_errors"] and state == "success":
                state, error = "partial", "records_failed"
        await c.execute(
            """update pos_jobs set state=$3, attempts=$4, last_error=$5, lease_until=null,
                      lease_token=null, rerun=false, had_errors=$6, updated_at=now(),
                      run_after=now()+$7::double precision * interval '1 second',
                      payload = case when $8 then payload else payload - 'reading' end
               where org_id=$1 and id=$2""", org_id, job["job_id"], state, attempts, error, job["had_errors"], delay,
            bool(delay) or state == "failed")
        if not delay and state != "failed":
            # The notifications this pass answered: the ones that had arrived when
            # it began. This is what "how fast does it update" is measured from.
            await c.execute(
                """update pos_webhook_deliveries set processed_at=clock_timestamp()
                   where connection_id=$1 and org_id=$2 and stream=$3 and processed_at is null and received_at <= $4""",
                connection["id"], org_id, "incremental" if job["kind"] == "initial_import" else job["kind"], job["claimed_at"])
    return {"job_id": job["job_id"], "status": "retry" if delay else state}


async def run_one(org_id=None, connection_id=None) -> dict:
    job = await claim(org_id, connection_id)
    if not job:
        return {"status": "idle"}
    connection = job["connection"]
    try:
        async with asyncio.timeout(240):
            # Loyverse imports history via the same cursor-based fetch as incremental pulls.
            result = await pipeline.run_sync(
                connection["org_id"], job["payload"].get("user_id"), connection,
                trigger=job["payload"]["trigger"],
                initial=job["kind"] == "initial_import" and connection["provider_code"] != "loyverse")
    except LostLease:
        return {"status": "lost_lease"}
    except SourceAuthError:
        result = {"status": "failed", "error": "reconnect_required"}
    except SourceTemporaryError:
        result = {"status": "failed", "error": "temporarily_unavailable"}
    except Exception:
        # No upstream text, URLs or credentials in queue metadata or responses.
        result = {"status": "failed", "error": "worker_error"}
    try:
        return await _finish(job, result)
    except LostLease:
        return {"status": "lost_lease"}


async def run_maintenance_one(kinds=BACKGROUND_KINDS, org_id=None, connection_id=None) -> dict:
    """Claim and run one background pass — reconcile, webhook health, catalogue or
    inventory — fenced exactly like a sync window.

    `kinds` narrows which of them this caller is working. The daily pass takes all
    four; the sync route takes the two streams, because a shop's catalogue and
    stock are part of what it means for a shop to be synchronised and should not
    wait a day behind reconciliation.
    """
    from . import reconcile as maintenance

    job = await claim(org_id, connection_id, kinds=kinds)
    if not job:
        return {"status": "idle"}
    connection = job["connection"]
    try:
        async with asyncio.timeout(240):
            if job["kind"] == "reconcile":
                result = await maintenance.run(connection)
            elif job["kind"] == "webhook_health":
                result = await maintenance.check_webhook(connection)
            else:
                result = await pipeline.run_stream(connection["org_id"], connection, job["kind"],
                                     trigger=job["payload"].get("trigger") or "scheduled")
    except LostLease:
        return {"status": "lost_lease"}
    except SourceAuthError:
        result = {"status": "failed", "error": "reconnect_required"}
    except SourceTemporaryError:
        result = {"status": "failed", "error": "temporarily_unavailable"}
    except Exception:
        # No upstream text, URLs or credentials in queue metadata or responses.
        result = {"status": "failed", "error": "worker_error"}
    if result["status"] == "skipped":
        # Nothing was called and nothing is wrong with the queue: a connection that
        # has not re-consented is left alone rather than retried into a backoff.
        result = {"status": "success", "error": None, "report": {"kind": job["kind"], "state": "skipped",
                                                                 "missing": result.get("missing", [])}}
    try:
        outcome = await _finish(job, {"status": result["status"], "error": result.get("error")})
    except LostLease:
        return {"status": "lost_lease"}
    return {**outcome, "kind": job["kind"], "report": result.get("report")}


async def run_due(limit: int = 10, budget_seconds: float = 120) -> dict:
    """Work the sync queue within one invocation's budget.

    One job per invocation was the shape of this route while the queue held one
    connection, and it does not scale. The claim takes the oldest job first, so
    on a fifteen-minute cadence the whole platform drained four connections an
    hour, and a shop that had just connected waited behind every older job in the
    queue — showing "never synchronised", which is exactly what it was. A shop
    with no webhook, which is every WooCommerce shop, since a read-only key
    cannot register one, has nothing else to fall back on.

    Maintenance has always drained its queue this way. Sync now does too, with
    the same fencing: each job is claimed, leased and finished on its own, so a
    longer loop takes no more risk than a single pass repeated.
    """
    started = time.monotonic()
    done = failed = retried = succeeded = 0
    while done < limit and time.monotonic() - started < budget_seconds:
        outcome = await run_one()
        state = outcome["status"]
        if state == "idle":
            break
        done += 1
        if state in ("failed", "partial"):
            failed += 1
        elif state == "retry":
            retried += 1
        elif state in ("success", "queued"):
            succeeded += 1
        if state == "lost_lease":
            # Another worker holds the queue. Stop rather than race it.
            break
    # A window that refused records is never reported as a success, and a window
    # in which every shop only earned a retry is not one either.
    if failed:
        status = "failed"
    elif succeeded:
        status = "success"
    elif retried:
        status = "retry"
    else:
        status = "idle"
    return {"processed": done, "failed": failed, "retried": retried, "status": status}


async def run_maintenance(limit: int = 10, budget_seconds: float = 120,
                          kinds=BACKGROUND_KINDS, org_id=None, connection_id=None) -> dict:
    """Work the maintenance queue within one invocation's budget.

    Scoped to one connection, this is how a shop that has just been connected
    gets its catalogue and stock without waiting for a global caller.
    """
    started = time.monotonic()
    done, reports = 0, []
    while done < limit and time.monotonic() - started < budget_seconds:
        outcome = await run_maintenance_one(kinds, org_id, connection_id)
        if outcome["status"] == "idle":
            break
        done += 1
        if outcome.get("report"):
            reports.append(outcome["report"])
    return {"processed": done, "reports": reports}
