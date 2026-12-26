create table if not exists ai_budget_day (
  org_id uuid not null references organizations(id) on delete cascade,
  day date not null,
  spent_usd numeric(12,5) not null default 0,
  updated_at timestamptz not null default now(),
  primary key (org_id, day)
);

alter table ai_budget_day enable row level security;
revoke all on ai_budget_day from anon, authenticated;
