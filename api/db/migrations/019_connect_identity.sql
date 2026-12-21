-- Source identifiers belong to one connection. The target table depends on
-- kind, so the resolver checks target existence and organization on every use.
create table if not exists pos_entity_map (
  org_id uuid not null,
  connection_id uuid not null,
  kind text not null check (kind in ('product', 'customer', 'branch')),
  external_id text not null check (btrim(external_id) <> ''),
  internal_id uuid not null,
  created_at timestamptz not null default now(),
  primary key (connection_id, kind, external_id),
  foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade
);

-- One outstanding review per failed source event. Keep the replay payload
-- in pos_sync_errors only. Retrying a conflict must not multiply reviews.
create table if not exists pos_conflicts (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null,
  connection_id uuid not null,
  event_type text not null,
  external_id text not null,
  kind text not null,
  reference_id text,
  reason text not null,
  sync_error_id uuid references pos_sync_errors(id) on delete set null,
  status text not null default 'open' check (status in ('open', 'resolved', 'dismissed')),
  created_at timestamptz not null default now(),
  resolved_at timestamptz,
  foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade
);
create unique index if not exists pos_conflicts_open_event_idx
  on pos_conflicts (connection_id, event_type, external_id) where status = 'open';
create index if not exists products_org_barcode_idx on products(org_id, barcode) where barcode is not null;
create index if not exists products_org_lower_sku_idx on products(org_id, lower(sku));

alter table pos_entity_map enable row level security;
alter table pos_conflicts enable row level security;
revoke all on pos_entity_map, pos_conflicts from anon, authenticated;
