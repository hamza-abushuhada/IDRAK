import uuid

from ... import heavy
from ...cleaning.arabic import match_key
from .job import Job


async def write(job: Job) -> None:
    c, get, records = job.c, job.sheet.get, job.records
    # Someone written with no phone is the same person when the name is the same and there is no phone either.
    no_phone = {match_key(r["full_name"]): r["id"] for r in await c.fetch(
        "select id, full_name from customers where org_id=$1 and phone is null", job.org_id) if r["full_name"]}
    new, updates, turns = [], [], heavy.Turns()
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
        cid = uuid.uuid4()
        new.append((cid, name or phone, phone, *details))
        if phone:
            records.remember_customer(phone, cid, name or phone)
        else:
            no_phone[match_key(name)] = cid
        job.stats["customers"] += 1
    if new:
        await c.execute(
            """insert into customers(id,org_id,full_name,phone,email,city,area,first_seen,upload_id)
               select n.id, $1, n.full_name, n.phone, n.email, n.city, n.area, current_date, $2
               from unnest($3::uuid[], $4::text[], $5::text[], $6::text[], $7::text[], $8::text[])
                    with ordinality n(id, full_name, phone, email, city, area, place) order by n.place""",
            job.org_id, job.upload_id, *map(list, zip(*new)))
    if updates:  # after the new ones: a later row may complete somebody this file has just added
        await c.executemany(
            """update customers set full_name = case when (full_name = phone or full_name = '') and $3::text is not null
                                                     then $3 else full_name end,
                                    email = coalesce(email, $4), city = coalesce(city, $5), area = coalesce(area, $6)
               where id=$1 and org_id=$2""", updates)
        job.stats["customers_updated"] = len(updates)
