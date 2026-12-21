"""Durable Connect sync jobs. One worker invocation processes one cursor window."""

import asyncio
import random

from ... import db
from . import pipeline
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


async def enqueue(org_id, connection_id, *, kind="incremental", trigger="manual", user_id=None, conn=None):
    """Return the open job ID, or None for an unavailable connection.

    A webhook arriving during a pull requires another pass. While already
    queued, coalescing must preserve backoff and the current attempt count.
    """
    if kind not in ("initial_import", "incremental") or trigger not in ("manual", "scheduled", "webhook", "initial"):
        raise ValueError("Unsupported sync job")
    payload = {"trigger": "initial" if kind == "initial_import" else trigger,
               "user_id": str(user_id) if user_id else None}
    job_id = await (conn or db).fetchval(
        """with live as (
               select org_id, id from pos_connections where org_id=$1 and id=$2
                 and (status='connected' or (status='error' and $5 and last_error is distinct from 'reconnect_required'))
               for update
           )
           insert into pos_jobs(org_id, connection_id, kind, payload)
           select org_id, id, $3, $4 from live
           on conflict (org_id, connection_id)
               where kind in ('initial_import','incremental') and state in ('queued','leased')
           do update set rerun = pos_jobs.state='leased', updated_at=now()
           returning id""", org_id, connection_id, kind, payload, trigger == "manual")
    return str(job_id) if job_id else None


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
               where p.provider_code='loyverse' and p.status='connected'
                 and p.config @> '{"auto_sync":true}'::jsonb
                 and (p.last_sync_at is null or p.last_sync_at < now()-interval '15 minutes')
                 and coalesce(latest.state,'') not in ('queued','leased')
                 and (latest.state='failed' and latest.last_error in ('lease_expired','worker_error')) is not true
               order by p.last_sync_at nulls first, p.id
               for update of p skip locked limit 50
           ), inserted as (
               insert into pos_jobs(org_id, connection_id, kind, payload)
               select org_id, id, 'incremental', '{"trigger":"scheduled"}'::jsonb from due
               on conflict do nothing returning id
           )
           select count(*) from inserted""")


async def cancel(c, org_id, connection_id):
    """Invalidate pending work inside the disconnect/reconnect transaction."""
    await c.execute(
        """update pos_jobs set state='cancelled', lease_token=null, lease_until=null, updated_at=now()
           where org_id=$1 and connection_id=$2 and state in ('queued','leased')""", org_id, connection_id)


async def claim(org_id=None, connection_id=None):
    """Commit a fenced lease before doing network I/O. Only cron claims globally."""
    if (org_id is None) != (connection_id is None):
        raise ValueError("Scoped claims require both organization and connection")
    async with db.transaction() as c:
        row = await c.fetchrow(
            """select j.id as job_id, j.kind, j.payload, j.attempts, j.max_attempts, j.had_errors,
                      p.id, p.org_id, p.provider_code, p.account_ref, p.config, p.cursor, p.status
               from pos_jobs j join pos_connections p on (p.org_id,p.id)=(j.org_id,j.connection_id)
               where ($1::uuid is null or (j.org_id=$1 and j.connection_id=$2))
                 and j.kind in ('incremental','initial_import')
                 and (p.status='connected' or (p.status='error' and p.last_error is distinct from 'reconnect_required'))
                 and ((j.state='queued' and j.run_after<=now())
                      or (j.state='leased' and j.lease_until<=now()))
               order by coalesce(j.lease_until,j.run_after), j.id
               for update of j skip locked limit 1""", org_id, connection_id)
        if not row:
            return None
        if row["attempts"] >= row["max_attempts"]:
            # A crash on the last attempt must not leave an unclaimable lease.
            await c.execute(
                """update pos_jobs set state='failed', last_error='lease_expired',
                          lease_until=null, lease_token=null, updated_at=now()
                   where org_id=$1 and id=$2""", row["org_id"], row["job_id"])
            return None
        token = await c.fetchval(
            """update pos_jobs set state='leased', attempts=attempts+1, lease_token=gen_random_uuid(),
                      lease_until=clock_timestamp()+interval '6 minutes', updated_at=now(), rerun=false
               where org_id=$1 and id=$2 returning lease_token""", row["org_id"], row["job_id"])
    job = db.row(row)
    job["attempts"] += 1
    connection = {k: job.pop(k) for k in ("id", "org_id", "provider_code", "account_ref", "config", "cursor", "status")}
    connection["_queue_lease"] = {"id": job["job_id"], "token": str(token)}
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
                      run_after=now()+$7::double precision * interval '1 second'
               where org_id=$1 and id=$2""", org_id, job["job_id"], state, attempts, error, job["had_errors"], delay)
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
