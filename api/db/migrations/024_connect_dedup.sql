alter table sale_items add column if not exists cost_known boolean not null default true;

update sale_items set cost_known = false where unit_cost = 0 and cost_known;

create index if not exists sale_items_cost_unknown_idx on sale_items(org_id)
    where not cost_known;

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

alter table pos_conflicts add column if not exists details jsonb;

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

alter table pos_sale_identity enable row level security;
alter table pos_inventory_authority enable row level security;
alter table pos_inventory_observed enable row level security;
revoke all on pos_sale_identity, pos_inventory_authority, pos_inventory_observed
    from anon, authenticated;
