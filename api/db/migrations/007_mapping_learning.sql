create table if not exists mapping_votes (
  org_id uuid not null references organizations(id) on delete cascade,
  header_key text not null check (length(header_key) between 1 and 80),
  field text not null,
  voted_by uuid references auth.users(id) on delete set null,
  updated_at timestamptz not null default now(),
  primary key (org_id, header_key)
);
create index if not exists mapping_votes_key_idx on mapping_votes(header_key, field);

create table if not exists mapping_fingerprints (
  org_id uuid not null references organizations(id) on delete cascade,
  fingerprint text not null check (length(fingerprint) = 64),
  columns jsonb not null,
  entity text,
  signature jsonb,
  confirmed_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (org_id, fingerprint)
);

alter table mapping_votes enable row level security;
alter table mapping_fingerprints enable row level security;
revoke all on mapping_votes, mapping_fingerprints from anon, authenticated;
revoke all on mapping_votes, mapping_fingerprints from basira_ai_reader;
