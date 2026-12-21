-- Reconciliation and webhook health. Apply separately after review, never at API startup.
-- Additive only: no existing table, column, constraint or row is altered.

-- What a reconciliation pass found, so "healthy" is distinguishable from "never checked".
-- Counts are per window: missing = absent from pos_source_records, stale = present but
-- behind the source version, conflicted = already awaiting merchant review.
create table if not exists pos_reconcile_runs (
    id uuid primary key default gen_random_uuid(),
    org_id uuid not null,
    connection_id uuid not null,
    kind text not null default 'reconcile' check (kind in ('reconcile', 'webhook_health')),
    window_start timestamptz,
    window_end timestamptz,
    expected int not null default 0 check (expected >= 0),
    present int not null default 0 check (present >= 0),
    missing int not null default 0 check (missing >= 0),
    stale int not null default 0 check (stale >= 0),
    conflicted int not null default 0 check (conflicted >= 0),
    recovered int not null default 0 check (recovered >= 0),
    readmitted boolean not null default false,
    status text not null check (status in ('healthy', 'recovered', 'gap', 'skipped', 'failed')),
    detail text,
    checked_at timestamptz not null default now(),
    foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade,
    check (window_end is null or window_start is null or window_end >= window_start)
);

create index if not exists pos_reconcile_runs_connection_idx
    on pos_reconcile_runs(org_id, connection_id, kind, checked_at desc);
-- The scheduler reads the newest run per connection to decide what is due.
create index if not exists pos_reconcile_runs_due_idx on pos_reconcile_runs(kind, checked_at desc);

-- Duplicate suppression for maintenance work. pos_jobs_active_sync_idx deliberately
-- covers only the two sync kinds, so without this a daily schedule would pile up
-- a second reconcile while yesterday's is still queued.
create unique index if not exists pos_jobs_active_maintenance_idx on pos_jobs(org_id, connection_id, kind)
    where kind in ('reconcile', 'webhook_health') and state in ('queued', 'leased');

alter table pos_reconcile_runs enable row level security;
revoke all on pos_reconcile_runs from public, anon, authenticated;
