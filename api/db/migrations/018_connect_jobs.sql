-- Server-side sync work. Apply separately after review, never at API startup.
-- The composite foreign key prevents attaching work to another tenant's connection.
create unique index if not exists pos_connections_org_id_id_key on pos_connections(org_id, id);

create table if not exists pos_jobs (
    id uuid primary key default gen_random_uuid(),
    org_id uuid not null,
    connection_id uuid not null,
    foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade,
    kind text not null check (kind in (
        'initial_import', 'incremental', 'catalog', 'inventory', 'reconcile', 'webhook_health'
    )),
    state text not null default 'queued'
        check (state in ('queued', 'leased', 'success', 'partial', 'failed', 'cancelled')),
    run_after timestamptz not null default now(),
    attempts int not null default 0 check (attempts >= 0),
    max_attempts int not null default 8 check (max_attempts > 0),
    lease_until timestamptz,
    lease_token uuid,
    check ((state = 'leased') = (lease_until is not null)),
    check ((state = 'leased') = (lease_token is not null)),
    payload jsonb not null default '{}'::jsonb,
    rerun boolean not null default false,
    had_errors boolean not null default false,
    last_error text,
    created_at timestamptz not null default now(),
    updated_at timestamptz not null default now()
);

-- Both sync kinds advance the same cursor. A notification during a lease sets
-- rerun on that row instead of creating work that could overtake it.
create unique index if not exists pos_jobs_active_sync_idx on pos_jobs(org_id, connection_id)
    where kind in ('initial_import','incremental') and state in ('queued','leased');
create index if not exists pos_jobs_due_idx on pos_jobs(run_after, id) where state = 'queued';
create index if not exists pos_jobs_expired_idx on pos_jobs(lease_until, id) where state = 'leased';
create index if not exists pos_jobs_connection_idx on pos_jobs(org_id, connection_id, created_at desc);
create index if not exists pos_connections_loyverse_due_idx on pos_connections(last_sync_at, id)
    where provider_code='loyverse' and status='connected' and config @> '{"auto_sync":true}'::jsonb;

-- A Loyverse account is globally bound to one organization (migration 013).
-- Keep only its last 300 reservations, including failed network requests.
create table if not exists pos_loyverse_budget (
    account_ref text primary key,
    org_id uuid not null references organizations(id) on delete cascade,
    requests timestamptz[] not null check (cardinality(requests) between 1 and 300)
);

alter table pos_jobs enable row level security;
alter table pos_loyverse_budget enable row level security;
revoke all on pos_jobs, pos_loyverse_budget from public, anon, authenticated;
