create unique index if not exists pos_jobs_active_stream_idx on pos_jobs(org_id, connection_id, kind)
    where kind in ('catalog', 'inventory') and state in ('queued', 'leased');
