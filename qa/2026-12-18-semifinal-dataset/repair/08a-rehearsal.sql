-- 08a-rehearsal.sql — a full dress run on the real database that keeps nothing.
--
-- Identical to 08-backfill.sql in every statement, and it ends by raising, so the
-- transaction rolls back and the database is left exactly as it was. This is how
-- the types, the joins, the jsonb casts and all ten assertions get exercised on
-- the real PostgreSQL before anything is committed. Run this FIRST.
--
-- Writes ONE business column: sale_items.unit_cost, inside the semifinal
-- organization only. No sale, customer, product, inventory, branch or supplier
-- row is written, and no other organization is in scope. Identifiers and
-- relationships are untouched.
--
-- Everything that matters runs inside ONE statement — the DO block — so it is a
-- single transaction: the backup, the update and the verification either all
-- hold or none of them happened. Any failed condition raises and rolls the whole
-- thing back.
--
-- Run the whole file as one script.

-- The backup lives in its own schema, outside PostgREST's reach, with RLS on and
-- no policy, so no ordinary user and no API role can read it.
-- ONE EXPLICIT TRANSACTION. The schema, the tables, the grants, the backup, the
-- update and every check live inside it, so an abort leaves nothing at all
-- behind -- not even an empty table. If the editor ever reports "current
-- transaction is aborted", run `rollback;` once on its own and nothing is kept.
begin;

create schema if not exists repair_a2;
revoke all on schema repair_a2 from public;

create table if not exists repair_a2.sale_items_unit_cost_backup (
    item_id      uuid primary key,
    org_id       uuid        not null,
    old_cost     numeric(12,3) not null,
    new_cost     numeric(12,3) not null,
    run_id       uuid        not null,
    backed_up_at timestamptz not null default now()
);
alter table repair_a2.sale_items_unit_cost_backup enable row level security;
revoke all on repair_a2.sale_items_unit_cost_backup from public;

create table if not exists repair_a2.run_log (
    run_id      uuid primary key,
    org_id      uuid not null,
    action      text not null,
    rows_backed integer,
    rows_written integer,
    net_sales   numeric(14,3),
    gp_before   numeric(14,3),
    gp_net      numeric(14,3),
    ran_at      timestamptz not null default now()
);
alter table repair_a2.run_log enable row level security;
revoke all on repair_a2.run_log from public;

do $grants$
begin
    if exists (select 1 from pg_roles where rolname = 'anon') then
        execute 'revoke all on schema repair_a2 from anon';
        execute 'revoke all on all tables in schema repair_a2 from anon';
    end if;
    if exists (select 1 from pg_roles where rolname = 'authenticated') then
        execute 'revoke all on schema repair_a2 from authenticated';
        execute 'revoke all on all tables in schema repair_a2 from authenticated';
    end if;
end
$grants$;

do $repair$
declare
    -- Set once, never derived from anything the data says.
    v_rehearsal  constant boolean := true;
    v_action     constant text    := 'rehearsal';
    -- Pin the real UUID here from 10-preflight-readonly.sql. Left null, the
    -- script resolves it and still refuses to act unless the organization's own
    -- shape matches; pinned, it must also be that exact organization.
    v_pinned_org constant uuid    := null;
    v_rows_exp   constant integer := 3854;
    v_uploads_exp constant integer := 9;
    v_lines_exp  constant integer := 77768;
    v_net_exp    constant numeric := 483400.550;
    v_gpb_exp    constant numeric := 118667.158;
    v_gpn_exp    constant numeric := 117348.015;

    v_org uuid;
    v_run uuid := gen_random_uuid();
    n integer;
    v_backed integer := 0;
    v_written integer := 0;
    v_left integer;
    rev_c numeric; rev_r numeric; cogs_c numeric; cogs_r numeric;
    v_net numeric; v_gpb numeric; v_gpn numeric;
begin
    ---------------------------------------------------------------- identity
    select count(*) into n from organizations where slug = 'semifinal' or name = 'semifinal';
    if n <> 1 then
        raise exception 'A2/org: expected exactly one organization named semifinal, found %', n;
    end if;
    select id into v_org from organizations where slug = 'semifinal' or name = 'semifinal';
    if v_pinned_org is not null and v_org <> v_pinned_org then
        raise exception 'A2/org: the pinned uuid % is not semifinal (%)', v_pinned_org, v_org;
    end if;

    -- The name is not trusted on its own: the organization must also have the
    -- shape this repair was computed against.
    select count(*) into n from uploads u where u.org_id = v_org and u.entity = 'sales';
    if n <> v_uploads_exp then
        raise exception 'A2/shape: expected % sales uploads, found % — this is not the dataset the repair was computed from', v_uploads_exp, n;
    end if;
    select count(*) into n
      from sale_items si join sales s on s.id = si.sale_id
     where si.org_id = v_org and s.org_id = v_org and s.upload_id is not null;
    if n <> v_lines_exp then
        raise exception 'A2/shape: expected % file-imported sale lines, found %', v_lines_exp, n;
    end if;

    ------------------------------------------------------- already applied?
    select count(*) into n from repair_a2.sale_items_unit_cost_backup where org_id = v_org;
    if n <> 0 then
        raise exception 'A2/already: the backup already holds % rows for this organization — the repair has already been applied', n;
    end if;

    ---------------------------------------------- the file rows, as imported
    drop table if exists pg_temp._a2_file;
    create temp table _a2_file (upload_id uuid, invoice_number text, sku text,
                                file_cost numeric(12,3), n_costs integer) on commit drop;

    insert into _a2_file
    with up as (
        select u.id, u.columns, u.mapping from uploads u
         where u.org_id = v_org and u.entity = 'sales'
    ),
    colidx as (
        -- jsonb is indexed by integer, and `with ordinality` counts in bigint,
        -- so every position is cast down explicitly.
        select up.id as upload_id,
               max(case when (up.mapping -> c.col) ->> 'field' = 'invoice_number' then (c.ord - 1)::integer end)::integer as i_inv,
               max(case when (up.mapping -> c.col) ->> 'field' = 'sku'            then (c.ord - 1)::integer end)::integer as i_sku,
               max(case when (up.mapping -> c.col) ->> 'field' = 'cost'           then (c.ord - 1)::integer end)::integer as i_cost
          from up cross join lateral jsonb_array_elements_text(up.columns) with ordinality as c(col, ord)
         group by up.id
    ),
    fr as (
        select d.upload_id,
               btrim(r.jr ->> ci.i_inv)  as invoice_number,
               btrim(r.jr ->> ci.i_sku)  as sku,
               btrim(r.jr ->> ci.i_cost) as cost_text
          from upload_data d
          join colidx ci on ci.upload_id = d.upload_id
          cross join lateral jsonb_array_elements(d.raw_rows) with ordinality as r(jr, ord)
         where d.org_id = v_org
           and ci.i_cost is not null and ci.i_inv is not null and ci.i_sku is not null
    ),
    frv as (
        -- A2's own rule: a readable, non-negative row cost wins; anything else
        -- is left alone rather than guessed at.
        select upload_id, invoice_number, sku, round(cost_text::numeric, 3) as file_cost
          from fr
         where cost_text is not null and cost_text <> ''
           and cost_text ~ '^[0-9]+(\.[0-9]+)?$'
    )
    select upload_id, invoice_number, sku, min(file_cost), count(distinct file_cost)::integer
      from frv group by 1, 2, 3;

    ------------------------------------------------------------------ guards
    select count(*) into n
      from cleaning_changes cc
      join cleaning_runs cr on cr.id = cc.run_id
      join uploads u on u.id = cr.upload_id
     where u.org_id = v_org and u.entity = 'sales' and cc.status <> 'rejected';
    if n <> 0 then
        raise exception 'A2/guard-10: % accepted cleaning changes — the stored rows are not the raw rows', n;
    end if;

    select count(*) into n from sales s
     where s.org_id = v_org and s.pos_connection_id is not null;
    if n <> 0 then
        raise exception 'A2/guard-11: % POS sales in scope — their cost does not come from a file', n;
    end if;

    select count(*) into n from (
        select s.upload_id, s.invoice_number from sales s
         where s.org_id = v_org and s.upload_id is not null
         group by 1, 2 having count(*) > 1) d;
    if n <> 0 then
        raise exception 'A2/guard-12: % invoice numbers name more than one sale in their upload', n;
    end if;

    select count(*) into n from _a2_file where n_costs > 1;
    if n <> 0 then
        raise exception 'A2/guard-13: % file keys carry two different costs in one invoice', n;
    end if;

    select count(*) into n
      from sale_items si
      join sales s on s.id = si.sale_id
      left join products p on p.id = si.product_id
      left join _a2_file f on f.upload_id = s.upload_id
                          and f.invoice_number = s.invoice_number
                          and f.sku = p.sku
     where si.org_id = v_org and s.upload_id is not null and f.sku is null;
    if n <> 0 then
        raise exception 'A2/guard-14: % stored lines have no file row behind them', n;
    end if;

    select count(*) into n from (
        select si.sale_id, si.product_id from sale_items si
          join sales s on s.id = si.sale_id
         where si.org_id = v_org and s.upload_id is not null
         group by 1, 2 having count(*) > 1) d;
    if n <> 0 then
        raise exception 'A2/guard-15: % stored match keys repeat (same product twice in one sale)', n;
    end if;

    ---------------------------------------------------------- the repair set
    drop table if exists pg_temp._a2_target;
    create temp table _a2_target (item_id uuid, old_cost numeric(12,3),
                                  new_cost numeric(12,3)) on commit drop;

    insert into _a2_target
    select si.id, si.unit_cost, f.file_cost
      from sale_items si
      join sales s on s.id = si.sale_id
      join products p on p.id = si.product_id
      join _a2_file f on f.upload_id = s.upload_id
                     and f.invoice_number = s.invoice_number
                     and f.sku = p.sku
     where si.org_id = v_org and s.org_id = v_org and f.n_costs = 1
       and si.unit_cost is distinct from f.file_cost;

    select count(*) into n from _a2_target;
    if n <> v_rows_exp then
        raise exception 'A2/count: expected % rows to repair, found %', v_rows_exp, n;
    end if;

    -- Hold the rows for the rest of the transaction, so nothing can write them
    -- between the backup and the update.
    perform 1 from sale_items si
      where si.id in (select item_id from _a2_target) for update;

    -- Both halves of the scope, re-checked after the lock.
    select count(*) into n from _a2_target t join sale_items si on si.id = t.item_id
     where si.org_id <> v_org;
    if n <> 0 then
        raise exception 'A2/scope: % target rows are outside semifinal', n;
    end if;
    select count(*) into n from _a2_target t join sale_items si on si.id = t.item_id
     where si.unit_cost is distinct from t.old_cost;
    if n <> 0 then
        raise exception 'A2/concurrent: % rows changed while the repair was preparing', n;
    end if;

    ------------------------------------------------------------- the backup
    insert into repair_a2.sale_items_unit_cost_backup (item_id, org_id, old_cost, new_cost, run_id)
    select t.item_id, v_org, t.old_cost, t.new_cost, v_run from _a2_target t;
    get diagnostics v_backed = row_count;
    if v_backed <> v_rows_exp then
        raise exception 'A2/backup: recorded % rows, expected %', v_backed, v_rows_exp;
    end if;

    ------------------------------------------------------------- the repair
    -- Reads only the backup, and only where the row still carries exactly the
    -- value that was recorded: it cannot write a cost that was not saved first.
    update sale_items si
       set unit_cost = b.new_cost
      from repair_a2.sale_items_unit_cost_backup b
     where b.run_id = v_run
       and b.item_id = si.id
       and si.org_id = b.org_id
       and si.unit_cost = b.old_cost;
    get diagnostics v_written = row_count;
    if v_written <> v_rows_exp then
        raise exception 'A2/update: wrote % rows, expected %', v_written, v_rows_exp;
    end if;

    ------------------------------------------------------------ verification
    select count(*) into v_left
      from sale_items si
      join sales s on s.id = si.sale_id
      join products p on p.id = si.product_id
      join _a2_file f on f.upload_id = s.upload_id
                     and f.invoice_number = s.invoice_number
                     and f.sku = p.sku
     where si.org_id = v_org and f.n_costs = 1
       and si.unit_cost is distinct from f.file_cost;
    if v_left <> 0 then
        raise exception 'A2/verify: expected % rows still differing from the file, found %', 0, v_left;
    end if;

    select sum(case when s.status = 'completed' then s.subtotal - s.discount else 0 end),
           sum(case when s.status = 'returned'  then s.subtotal - s.discount else 0 end)
      into rev_c, rev_r
      from sales s
     where s.org_id = v_org and s.status in ('completed', 'returned');

    select sum(case when s.status = 'completed' then si.unit_cost * si.quantity else 0 end),
           sum(case when s.status = 'returned'  then si.unit_cost * si.quantity else 0 end)
      into cogs_c, cogs_r
      from sale_items si join sales s on s.id = si.sale_id
     where si.org_id = v_org and s.status in ('completed', 'returned');

    v_net := rev_c - rev_r;
    v_gpb := rev_c - cogs_c;
    v_gpn := v_gpb - (rev_r - cogs_r);

    -- Revenue must not move: this writes a cost column, and no revenue
    -- expression reads it. Any movement means something unintended was written.
    if round(v_net, 3) <> v_net_exp then
        raise exception 'A2/verify: net sales moved — expected %, got %', v_net_exp, round(v_net, 3);
    end if;
    if round(v_gpb, 3) <> v_gpb_exp then
        raise exception 'A2/verify: gross profit before returns is %, expected %', round(v_gpb, 3), v_gpb_exp;
    end if;
    if round(v_gpn, 3) <> v_gpn_exp then
        raise exception 'A2/verify: gross profit net of returns is %, expected %', round(v_gpn, 3), v_gpn_exp;
    end if;

    insert into repair_a2.run_log (run_id, org_id, action, rows_backed, rows_written, net_sales, gp_before, gp_net)
    values (v_run, v_org, v_action, v_backed, v_written, round(v_net,3), round(v_gpb,3), round(v_gpn,3));

    raise notice 'A2 % — rows %, net_sales %, gp_before %, gp_net %',
        v_action, v_written, round(v_net,3), round(v_gpb,3), round(v_gpn,3);

    if v_rehearsal then
        raise exception 'A2/REHEARSAL — nothing was kept. Every check passed: rows % , net_sales % , gp_before % , gp_net % . Run 08-backfill.sql to apply it.',
            v_written, round(v_net,3), round(v_gpb,3), round(v_gpn,3);
    end if;
end
$repair$;

-- Never reached: the block above always raises, and that abort undoes this whole
-- transaction -- schema, tables, grants, backup rows and the 3,854 updates alike.
-- It is here so that removing the rehearsal flag cannot silently commit.
rollback;
