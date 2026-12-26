create table if not exists pos_scheduler_heartbeat (
  id          boolean primary key default true check (id),
  observed_at timestamptz not null default now(),
  caller      text
);

alter table pos_scheduler_heartbeat enable row level security;
revoke all on pos_scheduler_heartbeat from anon, authenticated;
