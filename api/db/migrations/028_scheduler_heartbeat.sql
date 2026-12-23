-- The merchant-facing promise of automatic synchronization, made honest.
--
-- auto_sync_active() has always refused to claim an external scheduler exists:
-- holding a CRON_SECRET proves only that such a caller *could* get in, never
-- that one runs. On a serverless host that meant every connection was shown as
-- manual-only, even while a scheduler was in fact driving it — and, worse, it
-- would have gone on saying so if a scheduler had been silently dead, which is
-- what production turned out to be.
--
-- This table is the observation the comment in that function asked for: the
-- last time a scheduled run of /integrations/cron/connect-sync actually
-- happened, and who made the call. One row, platform-wide — it is a fact about
-- the deployment, not about any organization, so it carries no org_id and is
-- never read by a tenant query. Nothing financial reads it; it decides only
-- what the connection screen is allowed to promise.
create table if not exists pos_scheduler_heartbeat (
  id          boolean primary key default true check (id),
  observed_at timestamptz not null default now(),
  caller      text
);

alter table pos_scheduler_heartbeat enable row level security;
revoke all on pos_scheduler_heartbeat from anon, authenticated;
