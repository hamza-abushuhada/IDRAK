create table if not exists upload_parts (
  transfer_id uuid not null,
  seq integer not null check (seq between 0 and 63),
  org_id uuid not null references organizations(id) on delete cascade,
  data bytea not null,
  created_at timestamptz not null default now(),
  primary key (transfer_id, seq)
);
create index if not exists upload_parts_created_idx on upload_parts(created_at);

alter table upload_parts enable row level security;
revoke all on upload_parts from anon, authenticated;
revoke all on upload_parts from basira_ai_reader;

create index if not exists cleaning_changes_run_row_idx on cleaning_changes(run_id, row_index);
