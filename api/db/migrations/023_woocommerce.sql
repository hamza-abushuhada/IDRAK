-- WooCommerce connector, T3.1 (additive). Review/apply separately; never run
-- automatically. Existing connections, sales, Loyverse, Lab and Demo are untouched.

-- Encrypted WooCommerce REST keys, one row per store origin. The key pair is a
-- read-only consumer key/secret the merchant approved through the store's own
-- /wc-auth/v1/authorize screen; it is Fernet-encrypted with
-- IDRAK_CONNECT_ENCRYPTION_KEY and never leaves the server.
--
-- account_ref is the normalised origin (lowercase host, optional non-default
-- port, no scheme, no path): one store belongs to exactly one organization,
-- including after disconnect, when the secret is wiped and the binding stays.
-- A separate table from pos_oauth_credentials because that one's account_ref is
-- constrained to a vendor id, and a store is addressed by its host.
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

-- A connection intent. WooCommerce posts the new key to an endpoint that cannot
-- be authenticated (the store, not the owner's browser, makes that request), so
-- the only thing binding that POST to a real approval is the signed intent whose
-- nonce is recorded here: issued for one organization, one user and one store
-- origin, valid for ten minutes, and spent exactly once (used_at is set in the
-- same statement that reads it, so a replayed callback finds nothing to claim).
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

-- Catalogue entry. Deliberately not offered to users yet: the wizard only shows
-- WooCommerce when the server is configured (WOOCOMMERCE_ENABLED=on) after a real
-- store has been linked (T0.2).
insert into pos_providers (code, name, name_ar, category, status, is_implemented, capabilities, description, description_ar, sort)
values ('woocommerce', 'WooCommerce', 'WooCommerce', 'cloud_api', 'coming_soon', false,
        '{"initial_import": true, "incremental": true, "refunds": true, "webhook": false, "inventory": false}'::jsonb,
        'WooCommerce online store over the REST API with a read-only key the owner approves in their own store.',
        'متجر WooCommerce عبر REST API بمفتاح قراءة فقط يوافق عليه المالك من متجره نفسه.', 50)
on conflict (code) do nothing;
