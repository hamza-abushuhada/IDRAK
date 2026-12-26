from .job import Job
from .values import same_person


async def write(job: Job) -> None:
    c, get, known = job.c, job.sheet.get, job.records.customers
    updates = []
    for row in job.sheet.rows:
        name, phone = get(row, "customer_name"), get(row, "phone")
        if not name and not phone:
            continue
        details = (get(row, "email"), get(row, "city"), get(row, "area"))
        if phone and phone in known:
            if same_person(known[phone][1], name, phone):
                updates.append((known[phone][0], job.org_id, name, *details))
                continue
            job.records.customer_conflict(phone, name)
        cid = await c.fetchval(
            """insert into customers(org_id,full_name,phone,email,city,area,first_seen,upload_id)
               values($1,$2,$3,$4,$5,$6,current_date,$7) returning id""",
            job.org_id, name or phone, phone, *details, job.upload_id)
        if phone and phone not in known:
            known[phone] = (cid, name or phone)
        job.stats["customers"] += 1
    if updates:
        await c.executemany(
            """update customers set full_name = case when (full_name = phone or full_name = '') and $3::text is not null
                                                     then $3 else full_name end,
                                    email = coalesce(email, $4), city = coalesce(city, $5), area = coalesce(area, $6)
               where id=$1 and org_id=$2""", updates)
        job.stats["customers_updated"] = len(updates)
