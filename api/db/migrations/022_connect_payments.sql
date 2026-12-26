create table if not exists pos_sale_payments (
    id uuid primary key default gen_random_uuid(),
    org_id uuid not null,
    connection_id uuid not null,
    sale_id uuid not null references sales(id) on delete cascade,
    seq int not null check (seq >= 0),
    source_type text,
    source_type_id text,
    source_name text,
    method text,
    amount numeric(12,3) not null default 0,
    paid_at timestamptz,
    created_at timestamptz not null default now(),
    unique (sale_id, seq),
    foreign key (org_id, connection_id) references pos_connections(org_id, id) on delete cascade
);

create index if not exists pos_sale_payments_sale_idx on pos_sale_payments(org_id, sale_id);
create index if not exists pos_sale_payments_method_idx on pos_sale_payments(org_id, method);

alter table pos_sale_payments enable row level security;
revoke all on pos_sale_payments from public, anon, authenticated;

alter table inventory_levels add column if not exists snapshot_at timestamptz;
