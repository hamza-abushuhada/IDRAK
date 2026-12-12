"""Branch upkeep shared by the importer and the branch settings."""

# The branch a new business is born with when onboarding names none (routers/me.py).
PLACEHOLDER = ("Main branch", "الفرع الرئيسي")
# Holds stock a product list gave without saying which branch it is in.
UNASSIGNED = ("Unassigned stock", "مخزون بدون فرع")


def is_real(branch) -> bool:
    return branch["name"] not in (PLACEHOLDER[0], UNASSIGNED[0])


def split_unassigned(rows):
    """Branch rows -> (ones to show as branches, made-up ones to leave out).

    A made-up branch is only left out next to a real one, and only if it never sold or
    employed anybody: the stock on it is then reported on its own, not as a branch.
    """
    if not any(is_real(b) for b in rows):
        return list(rows), []
    hidden = [b for b in rows if not is_real(b) and not b["used"]]
    return [b for b in rows if b not in hidden], hidden


async def stock_homes(c, org_id: str) -> dict:
    """product_id -> the real branch holding it, for products stocked in exactly one.

    A later product list with no branch column then updates that stock instead of
    counting it a second time in the unassigned bucket.
    """
    rows = await c.fetch("""select il.product_id, il.branch_id, b.name from inventory_levels il
                            join branches b on b.id=il.branch_id where il.org_id=$1""", org_id)
    homes: dict = {}
    for r in rows:
        if is_real(r):
            homes.setdefault(str(r["product_id"]), []).append(r["branch_id"])
    return {pid: found[0] for pid, found in homes.items() if len(found) == 1}


async def stock_branch(c, org_id: str):
    """Where stock goes when the file names no branch. Never a guess between real branches."""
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
    """Deleting a branch cascades to its stock, so it has to move out first."""
    await c.execute("""insert into inventory_levels(org_id,branch_id,product_id,quantity)
                       select org_id, $2, product_id, quantity from inventory_levels where branch_id=$1 and org_id=$3
                       on conflict (branch_id,product_id)
                       do update set quantity=inventory_levels.quantity+excluded.quantity, updated_at=now()""",
                    source, target, org_id)
    await c.execute("delete from inventory_levels where branch_id=$1 and org_id=$2", source, org_id)
    await c.execute("update inventory_batches set branch_id=$2 where branch_id=$1 and org_id=$3", source, target, org_id)


async def retire_placeholder(c, org_id: str) -> None:
    """Once the files have brought real branches, the made-up one must not linger.

    With nothing on it, it goes. With only stock on it, the stock follows the single
    real branch; between several we cannot know, so it is labelled for what it is.
    """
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
