import asyncio

import asyncpg

import common as C


async def main():
    admin = await asyncpg.connect(C.SERVER + "postgres")
    if await admin.fetchval("select 1 from pg_database where datname=$1", C.DB):
        raise SystemExit(f"{C.DB} is already there. Use another BENCH_DB.")
    await admin.execute(f'create database "{C.DB}"')
    for role in ("anon", "authenticated", "service_role"):
        if not await admin.fetchval("select 1 from pg_roles where rolname=$1", role):
            await admin.execute(f"create role {role} nologin noinherit")
    await admin.close()
    c = await asyncpg.connect(C.SERVER + C.DB)
    await c.execute("create schema auth; create table auth.users(id uuid primary key, email text); create extension if not exists pg_stat_statements")
    for f in sorted((C.API / "db" / "migrations").glob("*.sql")):
        async with c.transaction():
            await c.execute(f.read_text(encoding="utf-8"))
    await c.execute("insert into auth.users(id,email) values($1,$2)", C.USER, C.EMAIL)
    await c.execute("insert into profiles(id,full_name,locale) values($1,'Bench Owner','ar') on conflict (id) do nothing", C.USER)
    org = await c.fetchval("insert into organizations(name,name_ar,slug,industry,city,locale,onboarding_completed,plan) "
                           "values('Bench shop','محل القياس',$1,'fashion','Amman','ar',true,'growth') returning id", C.DB.replace("_", "-"))
    await c.execute("insert into memberships(org_id,user_id,role) values($1,$2,'owner')", org, C.USER)
    await c.execute("insert into branches(org_id,name,name_ar,city) values($1,'Main branch','الفرع الرئيسي','Amman')", org)
    C.OUT.mkdir(parents=True, exist_ok=True)
    (C.OUT / f"{C.DB}.org").write_text(str(org))
    print("ready", C.DB, org)
    await c.close()


asyncio.run(main())
