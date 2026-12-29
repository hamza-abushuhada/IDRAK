-- Counts how often one visitor sends the public forms, across all servers. No address is kept, only a hash of it,
-- and rows older than an hour are deleted by the API. Until this runs, each server counts on its own.
-- To undo: drop table if exists public_hits;
create table if not exists public_hits (
  bucket text not null,
  starts_at timestamptz not null,
  hits integer not null default 1,
  primary key (bucket, starts_at)
);
alter table public_hits enable row level security;
revoke all on public_hits from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname = 'anon') then
    revoke all on public_hits from anon;
  end if;
  if exists (select 1 from pg_roles where rolname = 'authenticated') then
    revoke all on public_hits from authenticated;
  end if;
end $$;
