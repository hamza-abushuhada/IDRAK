create table if not exists pos_repair_journal (
  id            uuid primary key default gen_random_uuid(),
  migration     text not null,
  org_id        uuid not null,
  connection_id uuid not null,
  before        jsonb not null,
  created_at    timestamptz not null default now(),
  unique (migration, connection_id)
);

alter table pos_repair_journal enable row level security;
revoke all on pos_repair_journal from anon, authenticated;

with affected as (
  select c.id, c.org_id, c.cursor, c.config
    from pos_connections c
   where c.provider_code = 'woocommerce'
     and (
       exists (select 1 from sales s
                where s.pos_connection_id = c.id and s.status = 'returned' and s.subtotal < 0)
       or exists (select 1 from sales s
                   where s.pos_connection_id = c.id and s.status = 'returned'
                     and not exists (select 1 from sales t
                                      where t.pos_connection_id = s.pos_connection_id
                                        and t.org_id = s.org_id and t.status = 'completed'
                                        and t.invoice_number = split_part(s.invoice_number, '-R', 1)))
       or exists (select 1 from pos_sync_errors e
                   where e.connection_id = c.id and e.status = 'open'
                     and e.error = 'refund_without_lines')
     )
), journalled as (
  insert into pos_repair_journal (migration, org_id, connection_id, before)
  select '029_woocommerce_refund_repair.sql', a.org_id, a.id,
         jsonb_build_object(
           'cursor', a.cursor,
           'books', (select jsonb_build_object(
                'gross', coalesce(sum(case when s.status='completed'
                                           then (s.subtotal - s.discount) + s.tax end), 0),
                'returns', coalesce(sum(case when s.status='returned'
                                             then (s.subtotal - s.discount) + s.tax end), 0),
                'completed', count(*) filter (where s.status='completed'),
                'returned', count(*) filter (where s.status='returned'))
              from sales s where s.pos_connection_id = a.id),
           'open_refund_errors', (select count(*) from pos_sync_errors e
                                   where e.connection_id = a.id and e.status='open'
                                     and e.error = 'refund_without_lines'))
    from affected a
   where not exists (select 1 from pos_repair_journal j
                      where j.migration = '029_woocommerce_refund_repair.sql'
                        and j.connection_id = a.id)
  returning connection_id
)
update pos_connections c
   set cursor = coalesce(c.cursor, '{}'::jsonb)
                || jsonb_build_object('updated_at_min',
                     coalesce(
                       to_char((c.config->>'import_since')::timestamptz at time zone 'UTC',
                               'YYYY-MM-DD"T"HH24:MI:SS'),
                       to_char(c.created_at at time zone 'UTC', 'YYYY-MM-DD"T"HH24:MI:SS'))),
       updated_at = now()
  from journalled j
 where c.id = j.connection_id;
