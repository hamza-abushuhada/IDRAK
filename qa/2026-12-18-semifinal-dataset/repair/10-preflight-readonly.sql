-- 10-preflight-readonly.sql — READ ONLY. Changes nothing, writes nothing.
--
-- Returns the organization UUID to pin into the repair scripts, plus the column
-- types and jsonb shapes those scripts depend on. Paste the whole result back.
-- It deliberately returns no customer, product, invoice or money detail.
select 'org' as part, k, v from (
    select 'org_uuid' k, id::text v from organizations where slug = 'semifinal' or name = 'semifinal'
    union all select 'org_matches', count(*)::text from organizations where slug = 'semifinal' or name = 'semifinal'
) a
union all
-- the types the scripts cast and compare
select 'type', c.table_name || '.' || c.column_name,
       c.data_type || coalesce('(' || c.numeric_precision || ',' || c.numeric_scale || ')', '')
from information_schema.columns c
where c.table_schema = 'public'
  and (c.table_name, c.column_name) in (
      ('sale_items','unit_cost'), ('sale_items','quantity'), ('sale_items','org_id'),
      ('sales','subtotal'), ('sales','discount'), ('sales','status'),
      ('sales','invoice_number'), ('sales','upload_id'), ('sales','pos_connection_id'),
      ('uploads','columns'), ('uploads','mapping'), ('uploads','entity'),
      ('upload_data','raw_rows'), ('products','sku'))
union all
-- raw_rows must be an array of arrays, and columns an array of strings
select 'shape', 'raw_rows_is_array_of_arrays',
       count(*) filter (where jsonb_typeof(d.raw_rows) = 'array'
                          and jsonb_typeof(d.raw_rows -> 0) = 'array')::text
                       || ' of ' || count(*)::text
from upload_data d
where d.org_id in (select id from organizations where slug = 'semifinal' or name = 'semifinal')
union all
select 'shape', 'mapping_keys_are_headers',
       count(*) filter (where u.mapping ? (u.columns ->> 0))::text || ' of ' || count(*)::text
from uploads u
where u.entity = 'sales'
  and u.org_id in (select id from organizations where slug = 'semifinal' or name = 'semifinal')
union all
-- the roles the backup table must be kept away from
select 'role', rolname, 'exists' from pg_roles where rolname in ('anon','authenticated','service_role')
order by 1, 2;
