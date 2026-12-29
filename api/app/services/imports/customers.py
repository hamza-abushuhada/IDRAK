from ... import heavy
from ...cleaning.arabic import match_key
from .job import Job


async def write(job: Job) -> None:
    c, get, records = job.c, job.sheet.get, job.records
    # Someone written with no phone is the same person when the name is the same and there is no phone either.
    no_phone = {match_key(r["full_name"]): r["id"] for r in await c.fetch(
        "select id, full_name from customers where org_id=$1 and phone is null", job.org_id) if r["full_name"]}
    updates, turns = [], heavy.Turns()
    for row in job.sheet.rows:
        await turns.rest()
        name, phone = get(row, "customer_name"), get(row, "phone")
        if not name and not phone:
            continue
        details = (get(row, "email"), get(row, "city"), get(row, "area"))
        known = records.customer(phone, name) if phone else no_phone.get(match_key(name))
        if known is not None:
            updates.append((known, job.org_id, name, *details))
            continue
        if phone and phone in records.customers:
            records.customer_conflict(phone, name)
        cid = await c.fetchval(
            """insert into customers(org_id,full_name,phone,email,city,area,first_seen,upload_id)
               values($1,$2,$3,$4,$5,$6,current_date,$7) returning id""",
            job.org_id, name or phone, phone, *details, job.upload_id)
        if phone:
            records.remember_customer(phone, cid, name or phone)
        else:
            no_phone[match_key(name)] = cid
        job.stats["customers"] += 1
    if updates:
        await c.executemany(
            """update customers set full_name = case when (full_name = phone or full_name = '') and $3::text is not null
                                                     then $3 else full_name end,
                                    email = coalesce(email, $4), city = coalesce(city, $5), area = coalesce(area, $6)
               where id=$1 and org_id=$2""", updates)
        job.stats["customers_updated"] = len(updates)
