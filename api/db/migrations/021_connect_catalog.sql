-- Catalogue and inventory streams (T2.2). Apply separately after review.
-- Additive only: one partial index. No table, column, constraint or row is altered;
-- pos_jobs.kind already allows 'catalog' and 'inventory' (migration 018).

-- Duplicate suppression for the two stream kinds, mirroring 018's index for the
-- sync kinds and 020's for maintenance: a webhook burst and the daily schedule
-- must coalesce into one open pass per connection per stream, never a pile.
create unique index if not exists pos_jobs_active_stream_idx on pos_jobs(org_id, connection_id, kind)
    where kind in ('catalog', 'inventory') and state in ('queued', 'leased');
