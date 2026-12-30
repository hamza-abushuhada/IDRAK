import datetime as dt
import math
import random
import sys
import uuid
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from seed import catalog as C

RNG = random.Random(20261107)
AMMAN = dt.timezone(dt.timedelta(hours=3))
END = dt.date.today() - dt.timedelta(days=1)

RAMADAN = [(dt.date(2025, 3, 1), dt.date(2025, 3, 29)), (dt.date(2026, 2, 18), dt.date(2026, 3, 19))]
EID_FITR = [dt.date(2025, 3, 30), dt.date(2026, 3, 20)]
EID_ADHA = [dt.date(2025, 6, 6), dt.date(2026, 5, 27)]


def uid() -> uuid.UUID:
    return uuid.UUID(int=RNG.getrandbits(128), version=4)


def r3(x: float) -> float:
    return round(x + 1e-9, 3)


def in_ramadan(d):
    for a, b in RAMADAN:
        if a <= d <= b:
            return (d - a).days, (b - d).days
    return None


def near(d, days_list, before=4, after=2):
    return any(-before <= (d - x).days <= after for x in days_list)


def is_summer(d):
    return d.month in (6, 7, 8, 9)


def is_winter(d):
    return d.month in (12, 1, 2)


def back_to_school(d):
    return (d.month == 8 and d.day >= 18) or (d.month == 9 and d.day <= 12)


def person(gender=None):
    g = gender or RNG.choice("MF")
    first = RNG.choice(C.MALE if g == "M" else C.FEMALE)
    fam = RNG.choice(C.FAMILY)
    return g, f"{first[0]} {fam[0]}", f"{first[1]} {fam[1]}"


def jo_mobile():
    return f"+9627{RNG.choice('789')}{RNG.randint(1000000, 9999999)}"


def build_products(spec, cats):
    prods = []
    for cat, brand, name, name_ar, sizes, pop, shelf, sup in spec:
        for i, (size, size_ar, cost, price) in enumerate(sizes):
            pid = uid()
            prods.append(dict(
                id=pid, cat=cat, category_id=cats[cat]["id"], supplier_key=sup, brand=brand,
                name=f"{name} {size}", name_ar=f"{name_ar} {size_ar}", base=name, size=size,
                cost=cost, price=price, pop=pop * (1.0 if i == 0 else 0.55 / i), shelf=shelf,
                perishable=bool(shelf and shelf <= 30), sku=f"{cat[:3].upper()}-{len(prods) + 1001}",
                barcode=f"62{RNG.randint(10**10, 10**11 - 1)}", dead=pop < 0.2,
            ))
    return prods


HOURS_NORMAL = {7: 2, 8: 4, 9: 5, 10: 5, 11: 5, 12: 6, 13: 7, 14: 6, 15: 5, 16: 5, 17: 6, 18: 8, 19: 9, 20: 9, 21: 8, 22: 6, 23: 3, 0: 1}
HOURS_FRIDAY = {8: 2, 9: 3, 10: 4, 11: 3, 12: 2, 13: 6, 14: 9, 15: 8, 16: 7, 17: 7, 18: 8, 19: 9, 20: 9, 21: 8, 22: 6, 23: 4, 0: 2}
HOURS_RAMADAN = {9: 2, 10: 3, 11: 3, 12: 4, 13: 5, 14: 6, 15: 8, 16: 10, 17: 12, 18: 3, 19: 3, 20: 6, 21: 9, 22: 10, 23: 9, 0: 7, 1: 4}
HOURS_PHARMA = {9: 4, 10: 6, 11: 6, 12: 5, 13: 5, 14: 4, 15: 4, 16: 5, 17: 6, 18: 8, 19: 9, 20: 8, 21: 6, 22: 4, 23: 2}
WEEKDAY = {0: .92, 1: .93, 2: .97, 3: 1.15, 4: 1.2, 5: 1.05, 6: .95}


def simulate(org_id, branches, prods, employees, customers, start, end, mult_fn, items_mean, pharmacy=False, planted=None,
             return_rate=0.003):
    planted = planted or {}
    sales, items = [], []
    sold = defaultdict(float)
    seq = {b["id"]: 0 for b in branches}
    cust_ids = [c["id"] for c in customers]
    cust_w = [c["w"] for c in customers]
    churned = planted.get("churned", set())
    churn_date = END - dt.timedelta(days=52)
    below_cost = planted.get("below_cost", {})
    bad_cashier = planted.get("bad_cashier")
    bad_since = END - dt.timedelta(days=150)
    total_days = (end - start).days + 1
    d = start
    while d <= end:
        rm = in_ramadan(d)
        weights = [max(1e-6, p["pop"] * mult_fn(p, d)) for p in prods]
        cum, acc = [], 0.0
        for w in weights:
            acc += w
            cum.append(acc)
        if pharmacy:
            hours = HOURS_PHARMA
        else:
            hours = HOURS_RAMADAN if rm is not None else HOURS_FRIDAY if d.weekday() == 4 else HOURS_NORMAL
        hk, hw = list(hours), list(hours.values())
        progress = (d - start).days / max(1, total_days)
        day_f = WEEKDAY[d.weekday()] * (1 + 0.11 * progress)
        if rm is not None:
            day_f *= 1.12 * (1.4 if rm[1] <= 3 else 1)
        if any(x <= d <= x + dt.timedelta(days=2) for x in EID_FITR + EID_ADHA):
            day_f *= 0.72
        if near(d, EID_ADHA, before=3, after=-1):
            day_f *= 1.3
        if d.day <= 4 or d.day >= 27:
            day_f *= 1.08
        pay = [0.62 - 0.14 * progress, 0.27 + 0.07 * progress, 0.07 + 0.06 * progress, 0.04 + 0.01 * progress]
        for b in branches:
            n = max(5, int(RNG.gauss(b["base_tx"] * day_f, b["base_tx"] * day_f * 0.09)))
            staff = employees[b["id"]]
            for _ in range(n):
                hour = RNG.choices(hk, hw)[0]
                minute, sec = RNG.randint(0, 59), RNG.randint(0, 59)
                day = d + dt.timedelta(days=1) if hour <= 1 and not pharmacy and hour < 7 else d
                ts = dt.datetime(day.year, day.month, day.day, hour, minute, sec, tzinfo=AMMAN)
                shift = "am" if 6 <= hour < 15 else "pm"
                pool_ = [e for e in staff if e["shift"] in (shift, "any")] or staff
                cashier = RNG.choice(pool_)
                k = 1 + min(14, int(RNG.expovariate(1 / (items_mean * (1.3 if rm is not None else 1) - 1 + 1e-9))))
                chosen = {}
                for idx in RNG.choices(range(len(prods)), cum_weights=cum, k=k):
                    chosen[idx] = chosen.get(idx, 0) + 1
                sale_id = uid()
                seq[b["id"]] += 1
                subtotal = 0.0
                lines = []
                for idx, cnt in chosen.items():
                    p = prods[idx]
                    q = cnt
                    if p["cat"] in ("water", "beverages") and "can" in p["size"] and RNG.random() < 0.25:
                        q *= RNG.choice([2, 3, 4, 6])
                    elif p["cat"] == "bakery" and RNG.random() < 0.35:
                        q *= 2
                    unit_cost = p["cost"]
                    if p["id"] in below_cost and d >= below_cost[p["id"]][0]:
                        unit_cost = below_cost[p["id"]][1]
                    elif p.get("old_cost") and d < p["cost_change"]:
                        unit_cost = p["old_cost"]
                    lt = r3(q * p["price"])
                    subtotal += lt
                    lines.append((p, q, unit_cost, lt))
                disc = 0.0
                rate = 0.0
                if cashier["id"] == bad_cashier and d >= bad_since and RNG.random() < 0.24:
                    rate = RNG.choice([0.10, 0.12, 0.15, 0.2])
                elif RNG.random() < 0.035:
                    rate = 0.05
                disc = r3(subtotal * rate)
                status = "completed"
                vr = 0.034 if (cashier["id"] == bad_cashier and d >= bad_since) else 0.005
                x = RNG.random()
                if x < vr:
                    status = "void"
                elif x < vr + return_rate:
                    status = "returned"
                cust = None
                if cust_ids and RNG.random() < (0.5 if pharmacy else 0.44):
                    for _try in range(3):
                        c = RNG.choices(cust_ids, cust_w)[0]
                        if not (c in churned and d >= churn_date):
                            cust = c
                            break
                total = r3(subtotal - disc)
                pm = RNG.choices(["cash", "card", "cliq", "wallet"], pay)[0]
                inv = f"{b['code']}-{d.year}-{seq[b['id']]:06d}"
                sales.append((sale_id, org_id, b["id"], cashier["id"], cust, inv, ts, r3(subtotal), disc, total, pm, status))
                for p, q, uc, lt in lines:
                    ld = r3(lt * rate)
                    items.append((uid(), org_id, sale_id, p["id"], float(q), p["price"], uc, ld, r3(lt - ld)))
                    if status == "completed":
                        sold[(b["id"], p["id"], d)] += q
        d += dt.timedelta(days=1)
    return sales, items, sold


def plant_compliance(sales, branch_id):
    idxs = [i for i, s in enumerate(sales) if s[2] == branch_id and (END - s[6].date()).days < 120]
    RNG.shuffle(idxs)
    for i in idxs[9:12]:
        j = idxs[RNG.randint(20, 200)]
        s = list(sales[i]); s[5] = sales[j][5]; sales[i] = tuple(s)
    for i in idxs[12:19]:
        s = list(sales[i]); pre, yr, n = s[5].split("-"); s[5] = f"{pre}-{yr}-{int(n) + 900000:06d}"; sales[i] = tuple(s)


def build_purchases(org_id, branches, prods, sold, start, end, sup_ids, shrink_branch=None):
    purchases, pitems, stock, last_line = [], [], {}, {}
    by_sup = defaultdict(list)
    for p in prods:
        by_sup[p["supplier_key"]].append(p)
    sold_total = defaultdict(float)
    for (bid, pid, _), q in sold.items():
        sold_total[(bid, pid)] += q
    po = 0
    for b in branches:
        week = start - dt.timedelta(days=3)
        first = True
        while week <= end:
            nxt = week + dt.timedelta(days=7)
            for sk, plist in by_sup.items():
                lines = []
                for p in plist:
                    if first:
                        q = sum(sold.get((b["id"], p["id"], start + dt.timedelta(days=i)), 0) for i in range(14))
                        q = math.ceil(q * 1.15) + RNG.randint(2, 8)
                        if p["dead"]:
                            q += int(RNG.randint(14, 40) * (1 if p["price"] < 20 else 0.25)) + 2
                    else:
                        q = sum(sold.get((b["id"], p["id"], week + dt.timedelta(days=3 + i)), 0) for i in range(7))
                        if q <= 0:
                            continue
                        q = math.ceil(q * RNG.uniform(1.0, 1.12))
                    if p["cat"] in ("water", "beverages"):
                        q = int(math.ceil(q / 6) * 6)
                    lines.append((p, q))
                if not lines:
                    continue
                po += 1
                pid = uid()
                od = dt.datetime(week.year, week.month, week.day, 10, 0, tzinfo=AMMAN)
                status, rcv = "received", od + dt.timedelta(days=RNG.randint(1, 2))
                if nxt > end and RNG.random() < 0.4:
                    status, rcv = "sent", None
                tot = 0.0
                for p, q in lines:
                    uc = p["old_cost"] if p.get("cost_change") and week < p["cost_change"] else p["cost"]
                    lt = r3(q * uc)
                    tot += lt
                    pitems.append([uid(), org_id, pid, p["id"], float(q), uc, lt])
                    if status == "received":
                        stock[(b["id"], p["id"])] = stock.get((b["id"], p["id"]), 0) + q
                        last_line[(b["id"], p["id"])] = len(pitems) - 1
                purchases.append((pid, org_id, b["id"], sup_ids[sk], f"PO-{od.year}-{po:05d}", od, rcv, r3(tot), status))
            week = nxt
            first = False
    for key in list(stock):
        stock[key] -= sold_total.get(key, 0)
        p = next(x for x in prods if x["id"] == key[1])
        if key[0] == shrink_branch and p["cat"] in ("sweets", "personal"):
            stock[key] -= math.floor(sold_total.get(key, 0) * 0.07)
    return purchases, pitems, stock, last_line


async def copy(conn, table, cols, recs):
    if recs:
        await conn.copy_records_to_table(table, records=recs, columns=cols)
    print(f"  {table:<18} {len(recs):>8,}")


async def seed_tenant(conn, cfg, users):
    org_id = uid()
    await conn.execute(
        """insert into organizations(id,name,name_ar,slug,industry,city,plan,onboarding_completed,is_demo,created_at,locale)
           values($1,$2,$3,$4,$5,$6,$7,true,true,$8,'ar')""",
        org_id, cfg["name"], cfg["name_ar"], cfg["slug"], cfg["industry"], cfg["city"], cfg["plan"],
        dt.datetime.combine(cfg["start"] - dt.timedelta(days=20), dt.time(9), AMMAN))
    for email, role in cfg["members"]:
        await conn.execute("insert into memberships(org_id,user_id,role) values($1,$2,$3)", org_id, users[email], role)

    branches = []
    for code, name, name_ar, area, lat, lng, base_tx in cfg["branches"]:
        bid = uid()
        branches.append(dict(id=bid, code=code, name=name, base_tx=base_tx))
        await conn.execute("insert into branches(id,org_id,name,name_ar,city,area,lat,lng,opened_at) values($1,$2,$3,$4,$5,$6,$7,$8,$9)",
                           bid, org_id, name, name_ar, cfg["city"], area, lat, lng, dt.date(RNG.randint(2014, 2021), RNG.randint(1, 12), 1))

    emp_rows, employees = [], {b["id"]: [] for b in branches}
    for b in branches:
        for title, shift, count in cfg["staffing"]:
            for _ in range(count):
                g, n, na = person("M" if title in ("stock_keeper",) else None)
                if cfg.get("bad_cashier_branch") == b["code"] and title == "cashier" and not any(e.get("bad") for e in employees[b["id"]]):
                    n, na, g = "Odai Al-Shboul", "عدي الشبول", "M"
                    e = dict(id=uid(), shift="pm", bad=True)
                else:
                    e = dict(id=uid(), shift=shift if title == "cashier" else "any")
                if title == "cashier" and shift == "split":
                    e["shift"] = RNG.choice(["am", "pm"])
                employees[b["id"]].append(e) if title in ("cashier", "supervisor", "pharmacist") else None
                emp_rows.append((e["id"], org_id, b["id"], n, na, title, jo_mobile(), None,
                                 dt.date(RNG.randint(2018, 2025), RNG.randint(1, 12), RNG.randint(1, 28)),
                                 float(RNG.choice(cfg["salaries"][title])), True))
    await copy(conn, "employees", ["id", "org_id", "branch_id", "full_name", "full_name_ar", "job_title", "phone", "email", "hired_at", "monthly_salary", "is_active"], emp_rows)
    bad_cashier = next((e["id"] for es in employees.values() for e in es if e.get("bad")), None)

    cust_rows, customers = [], []
    areas = C.AREAS[cfg["city"]]
    for i in range(cfg["customers"]):
        g, n, na = person()
        cid = uid()
        w = 1 / (i + 8) ** 0.85
        customers.append(dict(id=cid, w=w))
        first, last = n.lower().split(" ", 1)
        email = f"{first}.{last.replace(' ', '').replace('-', '')}{RNG.randint(1, 99)}@example.com" if RNG.random() < 0.4 else None
        area = RNG.choice(areas)
        cust_rows.append((cid, org_id, n, na, jo_mobile(), email, g, cfg["city"], area[0], f"{cfg['card']}-{100000 + i * 7 + RNG.randint(0, 6)}", 0,
                          cfg["start"] + dt.timedelta(days=RNG.randint(0, 200))))
    await copy(conn, "customers", ["id", "org_id", "full_name", "full_name_ar", "phone", "email", "gender", "city", "area", "loyalty_card", "loyalty_points", "first_seen"], cust_rows)
    churned = set(c["id"] for c in customers[3:17]) if cfg.get("churn") else set()

    sup_ids = {}
    sup_rows = []
    for key, (name, name_ar, contact, cat, terms) in cfg["suppliers"].items():
        sid = uid()
        sup_ids[key] = sid
        slug = "".join(ch for ch in name.lower() if ch.isalnum())[:14]
        sup_rows.append((sid, org_id, name, name_ar, contact, jo_mobile().replace("+9627", "+9626", 1) if RNG.random() < 0.3 else jo_mobile(),
                         f"orders@{slug}.example.com", terms, cat))
    await copy(conn, "suppliers", ["id", "org_id", "name", "name_ar", "contact_name", "phone", "email", "payment_terms_days", "category"], sup_rows)
    cats = {}
    for key, en, ar in cfg["categories"]:
        cats[key] = dict(id=uid())
        await conn.execute("insert into categories(id,org_id,name,name_ar) values($1,$2,$3,$4)", cats[key]["id"], org_id, en, ar)
    prods = build_products(cfg["products"], cats)

    below_cost = {}
    for base in cfg.get("below_cost", []):
        for p in prods:
            if p["base"] == base:
                when = END - dt.timedelta(days=RNG.randint(95, 125))
                new_cost = r3(p["price"] * RNG.uniform(1.04, 1.09))
                below_cost[p["id"]] = (when, new_cost)
                p["old_cost"], p["cost_change"], p["below_cost_from"] = p["cost"], when, when
                p["cost"] = new_cost
                break
    for p in prods:
        if p["supplier_key"] == cfg.get("price_rise_supplier") and p["id"] not in below_cost:
            p["old_cost"], p["cost_change"] = p["cost"], END - dt.timedelta(days=70)
            p["cost"] = r3(p["cost"] * 1.09)

    prod_rows = [(p["id"], org_id, p["category_id"], sup_ids[p["supplier_key"]], p["sku"], p["barcode"], p["name"], p["name_ar"], p["brand"],
                  "pcs", p["size"], p["cost"], p["price"], max(6, int(p["pop"] * 4)), p["perishable"], p["shelf"], True) for p in prods]
    await copy(conn, "products", ["id", "org_id", "category_id", "supplier_id", "sku", "barcode", "name", "name_ar", "brand", "unit", "size", "cost",
                                  "price", "reorder_level", "is_perishable", "shelf_life_days", "is_active"], prod_rows)
    alias_rows = []
    for p in prods:
        alias_rows.append((uid(), org_id, p["id"], p["name_ar"], "catalog"))
    await copy(conn, "product_aliases", ["id", "org_id", "product_id", "alias", "source"], alias_rows)

    print(f"  simulating {cfg['name']} …")
    sales, items, sold = simulate(org_id, branches, prods, employees, customers, cfg["start"], END, cfg["mult"], cfg["items_mean"],
                                  pharmacy=cfg["industry"] == "pharmacy",
                                  planted={"churned": churned, "below_cost": below_cost, "bad_cashier": bad_cashier},
                                  return_rate=cfg.get("return_rate", 0.003))
    if cfg.get("compliance_branch"):
        plant_compliance(sales, next(b["id"] for b in branches if b["code"] == cfg["compliance_branch"]))
    await copy(conn, "sales", ["id", "org_id", "branch_id", "employee_id", "customer_id", "invoice_number", "sold_at", "subtotal", "discount", "total", "payment_method", "status"], sales)
    await copy(conn, "sale_items", ["id", "org_id", "sale_id", "product_id", "quantity", "unit_price", "unit_cost", "discount", "line_total"], items)

    await conn.execute("""update customers c set loyalty_points = coalesce(x.pts,0) from
                          (select customer_id, floor(sum(total))::int pts from sales where org_id=$1 and status='completed' group by 1) x
                          where c.id = x.customer_id""", org_id)

    shrink_branch = next((b["id"] for b in branches if b["code"] == cfg.get("shrink_branch")), None)
    purchases, pitems, stock, last_line = build_purchases(org_id, branches, prods, sold, cfg["start"], END, sup_ids, shrink_branch)

    def adjust_last_po(key, delta):
        i = last_line.get(key)
        if i is not None:
            pitems[i][4] = max(0.0, pitems[i][4] + delta)
            pitems[i][6] = r3(pitems[i][4] * pitems[i][5])

    inv_rows, batch_rows = [], []
    low_targets = set(RNG.sample([p["id"] for p in prods if p["pop"] >= 4], k=min(22, len(prods) // 6)))
    expiring_left = 38 if cfg["industry"] == "minimarket" else 14
    for b in branches:
        for p in prods:
            key = (b["id"], p["id"])
            q = stock.get(key, 0)
            if q < 0:
                new = RNG.randint(0, 3)
                if b["id"] != shrink_branch:
                    adjust_last_po(key, new - q)
                q = new
            if p["id"] in low_targets and RNG.random() < 0.6:
                new = RNG.randint(0, max(1, int(p["pop"] * 1.5)))
                if new < q:
                    adjust_last_po(key, new - q)
                    q = new
            q = float(round(q))
            inv_rows.append((uid(), org_id, b["id"], p["id"], q))
            if q > 0 and p["shelf"]:
                if p["perishable"] and expiring_left > 0 and RNG.random() < 0.35:
                    exp = END + dt.timedelta(days=RNG.randint(-2, 13))
                    expiring_left -= 1
                elif cfg["industry"] == "pharmacy" and expiring_left > 0 and RNG.random() < 0.12:
                    exp = END + dt.timedelta(days=RNG.randint(5, 40))
                    expiring_left -= 1
                else:
                    exp = END + dt.timedelta(days=RNG.randint(max(15, p["shelf"] // 3), max(16, p["shelf"])))
                batch_rows.append((uid(), org_id, b["id"], p["id"], q, exp, END - dt.timedelta(days=RNG.randint(1, 10))))
    tot_by_po = defaultdict(float)
    for it in pitems:
        tot_by_po[it[2]] += it[6]
    purchases = [(*p[:7], r3(tot_by_po[p[0]]), p[8]) for p in purchases]
    await copy(conn, "purchases", ["id", "org_id", "branch_id", "supplier_id", "po_number", "ordered_at", "received_at", "total", "status"], purchases)
    await copy(conn, "purchase_items", ["id", "org_id", "purchase_id", "product_id", "quantity", "unit_cost", "line_total"], [tuple(x) for x in pitems])
    await copy(conn, "inventory_levels", ["id", "org_id", "branch_id", "product_id", "quantity"], inv_rows)
    await copy(conn, "inventory_batches", ["id", "org_id", "branch_id", "product_id", "quantity", "expiry_date", "received_at"], batch_rows)

    rev = await conn.fetch("""select branch_id, date_trunc('month', sold_at at time zone 'Asia/Amman')::date m, sum(total)::float t
                              from sales where org_id=$1 and status='completed' group by 1,2""", org_id)
    by_b = defaultdict(dict)
    for r in rev:
        by_b[r["branch_id"]][r["m"]] = r["t"]
    goal_rows = []
    this_month = END.replace(day=1)
    for bid, months in by_b.items():
        ms = sorted(months)
        for m in sorted(set(ms[-6:]) | {this_month}):
            prev = [months[x] for x in ms if x < m][-3:]
            if not prev:
                continue
            base = sum(prev) / len(prev)
            goal_rows.append((uid(), org_id, bid, "revenue", m, r3(round(base * RNG.uniform(1.03, 1.08), -2))))
    await copy(conn, "goals", ["id", "org_id", "branch_id", "metric", "period_month", "target"], goal_rows)

    owner = users[cfg["members"][0][0]]
    await conn.executemany("insert into alert_rules(org_id,name,metric,operator,threshold,channel,created_by) values($1,$2,$3,$4,$5,$6,$7)", [
        (org_id, "Top sellers running low", "stock_below_reorder", ">", 5, "email", owner),
        (org_id, "Daily sales drop more than 20%", "daily_sales_drop_pct", ">", 20, "in_app", owner),
        (org_id, "Discounts above 6% of sales", "discount_rate_pct", ">", 6, "in_app", owner),
        (org_id, "Items expiring within 7 days", "expiring_items", ">", 0, "email", owner),
    ])
    return org_id, branches, prods, owner
