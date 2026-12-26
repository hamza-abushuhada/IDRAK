from collections import Counter

from ..cleaning.arabic import place_key

PLACEHOLDER = ("Main branch", "الفرع الرئيسي")
UNASSIGNED = ("Unassigned stock", "مخزون بدون فرع")


def is_real(branch) -> bool:
    return branch["name"] not in (PLACEHOLDER[0], UNASSIGNED[0])


def split_unassigned(rows):
    if not any(is_real(b) for b in rows):
        return list(rows), []
    hidden = [b for b in rows if not is_real(b) and not b["used"]]
    return [b for b in rows if b not in hidden], hidden


async def stock_homes(c, org_id: str) -> dict:
    rows = await c.fetch("""select il.product_id, il.branch_id, b.name from inventory_levels il
                            join branches b on b.id=il.branch_id where il.org_id=$1""", org_id)
    homes: dict = {}
    for r in rows:
        if is_real(r):
            homes.setdefault(str(r["product_id"]), []).append(r["branch_id"])
    return {pid: found[0] for pid, found in homes.items() if len(found) == 1}


async def stock_branch(c, org_id: str):
    rows = await c.fetch("select id, name, name_ar from branches where org_id=$1 order by created_at", org_id)
    if not rows:
        return None
    real = [b for b in rows if is_real(b)]
    if len(real) == 1:
        return real[0]["id"]
    holder = next((b for b in rows if not is_real(b)), None)
    if holder:
        return holder["id"]
    return await c.fetchval("insert into branches(org_id,name,name_ar) values($1,$2,$3) returning id",
                            org_id, *UNASSIGNED)


async def move_stock(c, org_id: str, source: str, target: str) -> None:
    await c.execute("""insert into inventory_levels(org_id,branch_id,product_id,quantity)
                       select org_id, $2, product_id, quantity from inventory_levels where branch_id=$1 and org_id=$3
                       on conflict (branch_id,product_id)
                       do update set quantity=inventory_levels.quantity+excluded.quantity, updated_at=now()""",
                    source, target, org_id)
    await c.execute("delete from inventory_levels where branch_id=$1 and org_id=$2", source, org_id)
    await c.execute("update inventory_batches set branch_id=$2 where branch_id=$1 and org_id=$3", source, target, org_id)


async def retire_placeholder(c, org_id: str) -> None:
    rows = await c.fetch("select id, name, name_ar from branches where org_id=$1 order by created_at", org_id)
    placeholder = next((b for b in rows if (b["name"], b["name_ar"]) == PLACEHOLDER), None)
    real = [b for b in rows if is_real(b)]
    if not placeholder or not real:
        return
    bid = placeholder["id"]
    if await c.fetchval("""select exists(select 1 from sales where branch_id=$1)
                               or exists(select 1 from employees where branch_id=$1)
                               or exists(select 1 from goals where branch_id=$1)
                               or exists(select 1 from purchases where branch_id=$1)""", bid):
        return
    stocked = await c.fetchval("""select exists(select 1 from inventory_levels where branch_id=$1 and quantity<>0)
                                      or exists(select 1 from inventory_batches where branch_id=$1)""", bid)
    if stocked and len(real) > 1:
        await c.execute("update branches set name=$2, name_ar=$3 where id=$1", bid, *UNASSIGNED)
        return
    if stocked:
        await move_stock(c, org_id, bid, real[0]["id"])
    await c.execute("delete from branches where id=$1 and org_id=$2", bid, org_id)


_MAP = "jsonb_each_text(case when jsonb_typeof(pc.config->'branch_map')='object' then pc.config->'branch_map' else '{}'::jsonb end) m(store, branch)"
_LINKS = f"pos_connections pc, {_MAP}"


async def map_stores(c, org_id: str, stores: dict[str, str], branch_map: dict[str, str]) -> dict[str, str]:
    await c.execute("select pg_advisory_xact_lock(hashtext($1))", f"map-stores:{org_id}")
    rows = await c.fetch(f"""
        select b.id, b.name, b.name_ar,
               exists(select 1 from sales where branch_id=b.id)
               or exists(select 1 from purchases where branch_id=b.id)
               or exists(select 1 from employees where branch_id=b.id)
               or exists(select 1 from inventory_levels where branch_id=b.id)
               or exists(select 1 from inventory_batches where branch_id=b.id)
               or exists(select 1 from {_LINKS} where pc.org_id=$1 and m.branch=b.id::text) as used
        from branches b where b.org_id=$1""", org_id)
    places: dict[str, list] = {}
    for b in rows:
        for key in {place_key(n) for n in (b["name"], b["name_ar"]) if n}:
            places.setdefault(key, []).append(b)
    wanted = Counter(place_key(n) for n in stores.values())
    taken = set(branch_map.values())
    out = {}
    for store_id, name in stores.items():
        if store_id in branch_map:
            continue
        key = place_key(name)
        same = places.get(key, [])
        if (len(same) == 1 and wanted[key] == 1 and is_real(same[0]) and not same[0]["used"]
                and str(same[0]["id"]) not in taken):
            out[store_id] = str(same[0]["id"])
        else:
            out[store_id] = str(await c.fetchval(
                "insert into branches(org_id,name,name_ar) values($1,$2,$2) returning id", org_id, name))
        taken.add(out[store_id])
    return out


async def linked_stores(c, org_id: str, branch_id: str) -> int:
    return await c.fetchval(f"select count(*) from {_LINKS} where pc.org_id=$1 and m.branch=$2", org_id, str(branch_id))


async def remove_unused(c, org_id: str, ids: list[str]) -> int:
    gone = 0
    for bid in ids:
        if await linked_stores(c, org_id, bid):
            continue
        gone += await c.fetchval("""
            with d as (delete from branches b where b.org_id=$1 and b.id=$2
                and not exists (select 1 from sales where branch_id=b.id)
                and not exists (select 1 from purchases where branch_id=b.id)
                and not exists (select 1 from employees where branch_id=b.id)
                and not exists (select 1 from inventory_levels where branch_id=b.id)
                and not exists (select 1 from inventory_batches where branch_id=b.id)
                and not exists (select 1 from goals where branch_id=b.id)
                and not exists (select 1 from alert_rules where branch_id=b.id)
                and not exists (select 1 from pos_inventory_authority where branch_id=b.id)
                and not exists (select 1 from pos_inventory_observed where branch_id=b.id)
                and exists (select 1 from branches o where o.org_id=$1 and o.id<>b.id) returning 1)
            select count(*) from d""", org_id, bid)
    return gone


async def move_links(c, org_id: str, source: str, target: str) -> None:
    await c.execute(f"""update pos_connections pc set updated_at=now(), config = jsonb_set(config, '{{branch_map}}',
                               (select jsonb_object_agg(store, case when branch=$2 then $3 else branch end) from {_MAP}))
                        where org_id=$1 and exists(select 1 from {_MAP} where branch=$2)""",
                    org_id, str(source), str(target))
    await c.execute("""insert into pos_inventory_authority(org_id,branch_id,connection_id,set_by,set_at)
                       select org_id, $3, connection_id, set_by, set_at from pos_inventory_authority
                       where org_id=$1 and branch_id=$2 on conflict do nothing""", org_id, source, target)
    await c.execute("update alert_rules set branch_id=$3 where org_id=$1 and branch_id=$2", org_id, source, target)
