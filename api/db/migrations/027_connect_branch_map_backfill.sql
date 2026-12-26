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

update pos_conflicts k
   set status = 'resolved', resolved_at = now()
  from connect_repair.branch_map_backfill_027 b
 where k.connection_id = b.connection_id
   and k.reason = 'unmapped_store'
   and k.status = 'open'
   and k.reference_id = b.store_id;
