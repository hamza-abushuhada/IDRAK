-- 027 — connections that were importing fine stop refusing every sale.
--
-- Before 054aab5 a connection resolved a source store to a branch by matching
-- their names. That commit made config.branch_map authoritative and, where a
-- store has no entry, raises unmapped_store instead of guessing — which is
-- right, and which silently broke every connection made before it. branch_map
-- is written while connecting, and connecting deliberately skips a store that
-- already has history under the older scheme so as not to split it, so no
-- existing connection had one. On production the Loyverse connection in
-- "central" had imported eight receipts into the branch named central and then
-- refused the next two with unmapped_store, and the owner had no way to fix it:
-- the mapping endpoint's jsonb_set could not create the missing object.
--
-- For a connection that reports exactly one store and whose entire imported
-- history sits in exactly one branch, the answer is not a guess. It is what the
-- shop's own books already say, and it is the same answer the owner would give.
-- So it is recorded, once, here.
--
-- Deliberately narrow. A connection reporting two or more stores is left alone,
-- because one branch of history cannot say which store belongs to it. A
-- connection whose history spans several branches is left alone. A connection
-- with no sales is left alone — there is nothing to read — and its owner is
-- asked through the mapping screen, as intended. A store that already has an
-- entry keeps it. Nothing writes to sales, sale_items, products,
-- inventory_levels or any financial column: this only records where sales were
-- already going.

create schema if not exists connect_repair;
revoke all on schema connect_repair from public, anon, authenticated;

create table if not exists connect_repair.branch_map_backfill_027 (
  connection_id uuid primary key,
  org_id uuid not null,
  provider_code text not null,
  store_id text not null,
  branch_id uuid not null,
  sales_seen bigint not null,
  config_before jsonb not null,
  applied_at timestamptz not null default now()
);
alter table connect_repair.branch_map_backfill_027 enable row level security;
revoke all on connect_repair.branch_map_backfill_027 from public, anon, authenticated;

with candidate as (
  select c.id, c.org_id, c.provider_code, c.config,
         (select min(k) from jsonb_object_keys(coalesce(c.config->'store_names', '{}'::jsonb)) k) as store_id,
         (select count(*) from jsonb_object_keys(coalesce(c.config->'store_names', '{}'::jsonb)) k) as stores
    from pos_connections c
   where c.removed_at is null
     and coalesce(jsonb_typeof(c.config->'branch_map'), 'null') = 'null'
), history as (
  select n.id, n.org_id, n.provider_code, n.config, n.store_id,
         (select count(distinct s.branch_id) from sales s
           where s.pos_connection_id = n.id and s.branch_id is not null) as branches,
         (select s.branch_id from sales s
           where s.pos_connection_id = n.id and s.branch_id is not null limit 1) as branch_id,
         (select count(*) from sales s where s.pos_connection_id = n.id) as sales_seen
    from candidate n
   where n.stores = 1 and n.store_id is not null
), settled as (
  select * from history where branches = 1 and branch_id is not null and sales_seen > 0
), recorded as (
  insert into connect_repair.branch_map_backfill_027
         (connection_id, org_id, provider_code, store_id, branch_id, sales_seen, config_before)
  select id, org_id, provider_code, store_id, branch_id, sales_seen, config from settled
  on conflict (connection_id) do nothing
  returning connection_id
)
update pos_connections c
   set config = coalesce(c.config, '{}'::jsonb)
                || jsonb_build_object('branch_map',
                     jsonb_build_object(s.store_id, s.branch_id::text)),
       updated_at = now()
  from settled s
 where c.id = s.id
   and c.id in (select connection_id from recorded);

-- The conflicts and the recorded errors those refusals raised can close: the
-- store they complained about now has an answer, and the next pass over the
-- same receipts will find them already imported rather than import them twice.
update pos_conflicts k
   set status = 'resolved', resolved_at = now()
  from connect_repair.branch_map_backfill_027 b
 where k.connection_id = b.connection_id
   and k.reason = 'unmapped_store'
   and k.status = 'open'
   and k.reference_id = b.store_id;
