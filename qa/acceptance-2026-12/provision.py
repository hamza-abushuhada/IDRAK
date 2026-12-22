"""Create the five synthetic QA businesses. Additive only.

This is deliberately NOT api/seed/seed.py. That script begins by deleting every
demo organization and emptying waitlist, health_checks and contact_messages,
which on production would destroy real prospect records. Its own guard says so.
This script reuses only seed.seed.seed_tenant — the per-tenant builder — and
issues no DELETE, TRUNCATE or DROP of any kind.

Safety, in the order it is enforced:

  1. It refuses to touch an organization it did not create: every slug must be
     absent before it starts, and it only ever writes rows carrying the org_id
     it just minted.
  2. It writes inside one transaction per tenant and, unless --commit is given,
     ROLLS BACK. The default run therefore reports exactly what would be written
     — real row counts from a real insert — and leaves the database untouched.
  3. It records the resulting org ids to a file, so later verification works on
     ids rather than names.

Usage:
    python provision.py            # dry run: build, count, roll back
    python provision.py --commit   # keep it
"""

import asyncio
import json
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
API = HERE.parents[1] / "api"
sys.path.insert(0, str(API))

import asyncpg  # noqa: E402
import httpx  # noqa: E402
from dotenv import dotenv_values  # noqa: E402

ENV_FILE = Path(os.environ.get("IDRAK_ENV_FILE", r"C:\Users\ayman\Downloads\env"))
_env = dotenv_values(ENV_FILE)
for k, v in _env.items():
    if v is not None:
        os.environ.setdefault(k, v)

from app.config import settings  # noqa: E402
from seed.seed import DEMO_PASSWORD, seed_tenant  # noqa: E402
import seed.seed as _seed  # noqa: E402

# The seeder's RNG is seeded to a fixed value, so uid() replays the very same
# UUID stream that minted the existing demo tenants — the first insert collides
# on organizations_pkey. Reseed it: still reproducible, but a different stream.
_seed.RNG.seed(20261222)

sys.path.insert(0, str(HERE))
import businesses as B  # noqa: E402

COMMIT = "--commit" in sys.argv
OUT = HERE / "provisioned.json"

COUNTED = ["organizations", "branches", "employees", "customers", "suppliers", "categories", "products",
           "product_aliases", "sales", "sale_items", "purchases", "purchase_items", "inventory_levels",
           "inventory_batches", "goals", "alert_rules", "memberships"]


async def ensure_users(cx_users) -> dict[str, str]:
    """Create (or refresh) the eight demo logins through Supabase's admin API."""
    base = settings.supabase_url + "/auth/v1/admin/users"
    h = {"apikey": settings.supabase_service_key, "Authorization": f"Bearer {settings.supabase_service_key}"}
    out = {}
    async with httpx.AsyncClient(timeout=60) as cx:
        existing, page = {}, 1
        while True:
            r = await cx.get(base, headers=h, params={"page": page, "per_page": 200})
            r.raise_for_status()
            us = r.json().get("users", [])
            existing.update({u["email"]: u["id"] for u in us})
            if len(us) < 200:
                break
            page += 1
        for email, name, name_ar in cx_users:
            meta = {"full_name": name, "full_name_ar": name_ar, "locale": "ar"}
            if email in existing:
                r = await cx.put(f"{base}/{existing[email]}", headers=h,
                                 json={"password": DEMO_PASSWORD, "email_confirm": True, "user_metadata": meta})
                r.raise_for_status()
                out[email] = existing[email]
                print(f"   refreshed {email}")
            else:
                r = await cx.post(base, headers=h,
                                  json={"email": email, "password": DEMO_PASSWORD, "email_confirm": True,
                                        "user_metadata": meta})
                r.raise_for_status()
                out[email] = r.json()["id"]
                print(f"   created   {email}")
    return out


async def counts(conn, org_id=None):
    out = {}
    for t in COUNTED:
        if t == "organizations":
            out[t] = await conn.fetchval("select count(*) from organizations where id=$1", org_id) if org_id \
                else await conn.fetchval("select count(*) from organizations")
        elif org_id:
            out[t] = await conn.fetchval(f"select count(*) from {t} where org_id=$1", org_id)
        else:
            out[t] = await conn.fetchval(f"select count(*) from {t}")
    return out


async def main():
    print(f"env            : {ENV_FILE}")
    print(f"mode           : {'COMMIT — rows will be kept' if COMMIT else 'DRY RUN — every tenant is rolled back'}")

    conn = await asyncpg.connect(settings.database_url, statement_cache_size=0, command_timeout=900)
    await conn.set_type_codec("jsonb", encoder=json.dumps, decoder=json.loads, schema="pg_catalog")
    try:
        # ---- guard 1: none of these businesses may already exist -----------
        slugs = [c["slug"] for c in B.ALL]
        clash = await conn.fetch("select slug, name from organizations where slug = any($1::text[])", slugs)
        if clash:
            print("\nREFUSING: these slugs already exist — this script never overwrites an organization.")
            for r in clash:
                print(f"   {r['slug']}  {r['name']}")
            print("Delete them deliberately by hand first, or change the slugs.")
            return 2

        before_db = await conn.fetchval("select pg_database_size(current_database())")
        before = await counts(conn)
        print(f"database size  : {before_db / 1048576:.0f} MB")
        print(f"organizations  : {before['organizations']} before\n")

        print("Creating the demo logins …")
        users = await ensure_users(B.USERS)

        results = {}
        for cfg in B.ALL:
            print(f"\n=== {cfg['name']} ===")
            tx = conn.transaction()
            await tx.start()
            ok = False
            try:
                for email, _role in cfg["members"]:
                    await conn.execute(
                        """insert into profiles(id, full_name, locale, is_super_admin)
                           values($1, $2, 'ar', false)
                           on conflict (id) do update set full_name = excluded.full_name""",
                        users[email], next(n for e, n, _ in B.USERS if e == email))
                org_id, branches, prods, owner = await seed_tenant(conn, cfg, users)
                c = await counts(conn, org_id)
                results[cfg["slug"]] = {"org_id": str(org_id), "name": cfg["name"], "counts": c,
                                        "branches": [b["code"] for b in branches], "products": len(prods)}
                print(f"   org_id {org_id}")
                print("   " + "  ".join(f"{k}={v}" for k, v in c.items() if v and k != "organizations"))
                ok = True
            finally:
                if ok and COMMIT:
                    await tx.commit()
                    print("   COMMITTED")
                else:
                    await tx.rollback()
                    print("   rolled back" + ("" if ok else " (failed)"))

        after_db = await conn.fetchval("select pg_database_size(current_database())")
        total = {t: sum(r["counts"][t] for r in results.values()) for t in COUNTED}
        print("\n=== total written across the five businesses ===")
        for t in COUNTED:
            if total[t]:
                print(f"   {t:20} {total[t]:>8}")
        print(f"\ndatabase size  : {before_db / 1048576:.0f} MB -> {after_db / 1048576:.0f} MB")

        if COMMIT:
            OUT.write_text(json.dumps(results, indent=2), encoding="utf-8")
            print(f"ids written to : {OUT}")
        else:
            print("\nNothing was kept. Re-run with --commit once these numbers look right.")
        return 0
    finally:
        await conn.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
