-- Stage 4 safety (T4.1, T4.2) and the cost-coverage marker. Apply after review.
-- Additive only: one new column with a backfill that states what is already true,
-- three new tables and their indexes. No existing column, constraint, view or row
-- value is altered, and no financial formula reads anything added here.

-- ---------------------------------------------------------------------------
-- 1. Is this line's cost known at all? (the approved §16.4 proposal)
-- ---------------------------------------------------------------------------
-- `unit_cost` is not null and gross profit is computed from it, so a source that
-- states no cost — WooCommerce core keeps none — has nowhere to say so. This
-- column is that place. It changes no arithmetic: nothing in v_sale_lines, the
-- reports, the insights or salesnet reads it to compute money. It is read only
-- to disclose coverage, which IDRAK already does by counting `unit_cost = 0`.
alter table sale_items add column if not exists cost_known boolean not null default true;

-- The default must not promote a cost nobody recorded into a cost we know. Every
-- existing line carrying no cost at all is exactly the population the missing-cost
-- report already counts, so it is marked unknown here too and the report's meaning
-- does not move. A line with a cost — recorded, or estimated at import from the
-- same product elsewhere in the file — keeps `true`: per-row "estimated" is not
-- something IDRAK records today (the importer counts it in its own statistics),
-- so it is not invented here either.
update sale_items set cost_known = false where unit_cost = 0 and cost_known;

-- Only the lines that are not known, which is the minority: the report filters on
-- it beside `unit_cost = 0`, nothing joins on it.
create index if not exists sale_items_cost_unknown_idx on sale_items(org_id)
    where not cost_known;

-- ---------------------------------------------------------------------------
-- 2. One sale, however many platforms reported it (T4.1)
-- ---------------------------------------------------------------------------
-- A web order fulfilled through the till is a WooCommerce order AND a Loyverse
-- receipt. pos_source_records is unique per connection, so both are imported
-- today. This table is the cross-source identity: the first source to claim a
-- fingerprint owns the sale, and a second claim is recorded as a linked duplicate
-- rather than a second sale.
--
-- A fingerprint is only ever built from strong evidence (an explicit
-- cross-reference the owner configured, or an exact match of time, total to the
-- fils, contact and the multiset of SKUs and quantities). A wrong fingerprint
-- hides a real sale, which is the worse failure, so anything short of that goes
-- to review and both sales stand.
create table if not exists pos_sale_identity (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  fingerprint text not null,
  sale_id uuid not null references sales(id) on delete cascade,
  source_connection_id uuid not null,
  evidence jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  unique (org_id, fingerprint),
  foreign key (org_id, source_connection_id) references pos_connections(org_id, id) on delete cascade
);
create index if not exists pos_sale_identity_sale_idx on pos_sale_identity(org_id, sale_id);

-- What the duplicate itself was, so a merchant reviewing one can see both sides
-- without the raw event. Open conflicts already have their own unique index.
alter table pos_conflicts add column if not exists details jsonb;

-- ---------------------------------------------------------------------------
-- 3. One inventory authority per branch (T4.2)
-- ---------------------------------------------------------------------------
-- Two connections reporting stock for the same branch would overwrite each other
-- in turn, and the last to run would look like the truth. The primary key is the
-- rule: at most one authoritative connection per (organization, branch).
--
-- No row means no authority has been declared, which is how every existing
-- connection behaves today and keeps behaving: stock is written as before. Only
-- once an owner names an authority does another source become an observer.
create table if not exists pos_inventory_authority (
  org_id uuid not null references organizations(id) on delete cascade,
  branch_id uuid not null references branches(id) on delete cascade,
  connection_id uuid not null,
  set_by uuid references auth.users(id) on delete set null,
  set_at timestamptz not null default now(),
  primary key (org_id, branch_id),
  foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade
);
create index if not exists pos_inventory_authority_conn_idx
    on pos_inventory_authority(org_id, connection_id);

-- A non-authoritative source's balances are kept for comparison and never written
-- to inventory_levels (rules 5 and 6). This is a reference table: no report, total
-- or formula reads it, and it holds a quantity, never money.
create table if not exists pos_inventory_observed (
  org_id uuid not null references organizations(id) on delete cascade,
  branch_id uuid not null references branches(id) on delete cascade,
  product_id uuid not null references products(id) on delete cascade,
  connection_id uuid not null,
  quantity numeric(12,3) not null,
  snapshot_at timestamptz,
  updated_at timestamptz not null default now(),
  primary key (branch_id, product_id, connection_id),
  foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade
);
create index if not exists pos_inventory_observed_org_idx on pos_inventory_observed(org_id);

-- ---------------------------------------------------------------------------
-- 4. Tenant isolation, exactly as every other Connect table
-- ---------------------------------------------------------------------------
-- Row level security on with no policy, and the API roles revoked: these tables
-- are reachable only through the service role, which is how pos_jobs,
-- pos_entity_map and pos_conflicts are already protected.
alter table pos_sale_identity enable row level security;
alter table pos_inventory_authority enable row level security;
alter table pos_inventory_observed enable row level security;
revoke all on pos_sale_identity, pos_inventory_authority, pos_inventory_observed
    from anon, authenticated;
