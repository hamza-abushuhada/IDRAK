-- Tax, delivery and store identity, for every organization.
--
-- 1. What a customer paid beyond the goods now has somewhere to live. Delivery,
--    fees and the tax on them were checked against the order's total and then
--    dropped, so an order's full amount could not be shown.
-- 2. A place to keep any row a repair takes out of the books, whole, so taking
--    it out can be undone.
--
-- Additive and idempotent: safe under the release before it. Nothing is deleted
-- and no figure changes here. 031 has the sales read again, and must follow the
-- release that reads tax correctly.

alter table sales add column if not exists shipping    numeric(12,3) not null default 0;
alter table sales add column if not exists fees        numeric(12,3) not null default 0;
alter table sales add column if not exists charges_tax numeric(12,3) not null default 0;

create table if not exists pos_repair_archive (
  id          uuid primary key default gen_random_uuid(),
  repair      text not null,
  org_id      uuid not null,
  source_table text not null,
  row_id      text not null,
  data        jsonb not null,
  created_at  timestamptz not null default now(),
  unique (repair, source_table, row_id)
);
alter table pos_repair_archive enable row level security;
revoke all on pos_repair_archive from anon, authenticated;

-- An address can pass from one store to another. The second one is filed under
-- the address and the start of its own id, so the first one's books stay its own.
alter table pos_wc_credentials drop constraint if exists pos_wc_credentials_account_ref_check;
alter table pos_wc_credentials add constraint pos_wc_credentials_account_ref_check
  check (account_ref ~ '^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?(~[0-9a-f]{8})?$');

create index if not exists pos_connections_wc_identity_idx
  on pos_connections ((config->>'store_uuid')) where provider_code = 'woocommerce';
