-- Payment fidelity and snapshot ordering (T2.3). Apply separately after review.
-- Additive only: one new table and one new nullable column. No existing column,
-- constraint, row or financial value is altered.

-- Every payment a source reports for a sale, kept in full.
-- IDRAK's financial model keeps one payment_method per sale, so a split payment
-- would otherwise lose its parts. This table is the record of what was actually
-- tendered: source type and id as the source states them, the IDRAK method each
-- maps to, and the amount. It is read-only reference data — no total, report or
-- formula reads it — so nothing here can change a sale's figures.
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

-- When the source last stated an absolute balance for this product at this branch,
-- on the source's own clock. A sale that happened before that moment is already
-- inside the balance, so applying its movement again would reduce stock twice.
-- Null means no source has ever stated a balance here (every Excel-owned row, and
-- every connection without inventory permission), and nothing changes for it.
alter table inventory_levels add column if not exists snapshot_at timestamptz;
