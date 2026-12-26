create table if not exists pos_wc_credentials (
  provider_code text not null references pos_providers(code),
  account_ref text not null check (account_ref ~ '^[a-z0-9]([a-z0-9.-]{0,251}[a-z0-9])?(:[0-9]{1,5})?$'),
  org_id uuid not null references organizations(id) on delete restrict,
  credentials_encrypted text,
  key_id text,
  key_permissions text,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  primary key (provider_code, account_ref)
);
create index if not exists pos_wc_credentials_org_idx on pos_wc_credentials(org_id);
alter table pos_wc_credentials enable row level security;
revoke all on pos_wc_credentials from public, anon, authenticated;

create table if not exists pos_wc_intents (
  nonce uuid primary key,
  org_id uuid not null references organizations(id) on delete cascade,
  user_id uuid references auth.users(id) on delete set null,
  origin text not null,
  created_at timestamptz not null default now(),
  expires_at timestamptz not null,
  used_at timestamptz,
  key_id text
);
create index if not exists pos_wc_intents_expiry_idx on pos_wc_intents(expires_at);
create index if not exists pos_wc_intents_org_idx on pos_wc_intents(org_id, origin);
alter table pos_wc_intents enable row level security;
revoke all on pos_wc_intents from public, anon, authenticated;

insert into pos_providers (code, name, name_ar, category, status, is_implemented, capabilities, description, description_ar, sort)
values ('woocommerce', 'WooCommerce', 'WooCommerce', 'cloud_api', 'coming_soon', false,
        '{"initial_import": true, "incremental": true, "refunds": true, "webhook": false, "inventory": false}'::jsonb,
        'WooCommerce online store over the REST API with a read-only key the owner approves in their own store.',
        'متجر WooCommerce عبر REST API بمفتاح قراءة فقط يوافق عليه المالك من متجره نفسه.', 50)
on conflict (code) do nothing;
