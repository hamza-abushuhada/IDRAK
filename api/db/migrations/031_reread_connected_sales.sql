-- Read every connected store's sales again, with the tax told apart.
--
-- RUN AFTER the release that ships 030 is live. The release before it stored a
-- tax-inclusive order with the tax inside the price and a tax of zero; if it did
-- this reading it would store the same thing again and move the checkpoint past.
--
-- As in 029, no figure is corrected by hand: the checkpoint of each connection
-- goes back to the date its owner chose, the source is read again, and the
-- pipeline replaces exactly the documents that come out different. Everything
-- else is skipped by its fingerprint. The prior checkpoint and a summary of the
-- books are journaled first, so this can be put back with one UPDATE.

with journalled as (
  insert into pos_repair_journal (migration, org_id, connection_id, before)
  select '031_reread_connected_sales.sql', c.org_id, c.id,
         jsonb_build_object('cursor', c.cursor, 'books',
           (select jsonb_build_object(
                'completed', count(*) filter (where s.status='completed'),
                'returned', count(*) filter (where s.status='returned'),
                'total', coalesce(sum(s.total * case s.status when 'returned' then -1 when 'completed' then 1 else 0 end), 0),
                'tax', coalesce(sum(s.tax * case s.status when 'returned' then -1 when 'completed' then 1 else 0 end), 0))
              from sales s where s.pos_connection_id = c.id))
    from pos_connections c
   where c.provider_code in ('woocommerce', 'loyverse')
  on conflict (migration, connection_id) do nothing
  returning connection_id
)
update pos_connections c
   set cursor = (coalesce(c.cursor, '{}'::jsonb) - 'window_seconds')
                || jsonb_build_object('updated_at_min',
                     case c.provider_code
                       when 'loyverse' then to_char(floor.at, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"')
                       else to_char(floor.at, 'YYYY-MM-DD"T"HH24:MI:SS') end),
       updated_at = now()
  from journalled j
  join lateral (select coalesce((p.config->>'import_since')::timestamptz, p.created_at) at time zone 'UTC' as at
                  from pos_connections p where p.id = j.connection_id) floor on true
 where c.id = j.connection_id;
