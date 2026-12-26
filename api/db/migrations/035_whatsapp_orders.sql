create table if not exists whatsapp_connections (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null unique references organizations(id) on delete cascade,
  phone_number_id text not null unique check (phone_number_id ~ '^[0-9]{5,32}$'),
  waba_id text check (waba_id ~ '^[0-9]{5,32}$'),
  display_phone text,
  verified_name text,
  credentials_encrypted text not null,
  verify_token text not null,
  status text not null default 'waiting' check (status in ('waiting','active','error')),
  last_error text,
  notice_status text,
  webhook_verified_at timestamptz,
  last_message_at timestamptz,
  created_by uuid references auth.users(id) on delete set null,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create table if not exists whatsapp_orders (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  source text not null default 'whatsapp' check (source in ('whatsapp','pasted')),
  sender_key text,
  sender_name text,
  phone text,
  customer_id uuid references customers(id) on delete set null,
  status text not null default 'new' check (status in ('new','accepted','delivered','cancelled','ignored')),
  read_state text not null default 'waiting' check (read_state in ('waiting','reading','done','failed')),
  read_attempts integer not null default 0,
  address text,
  wanted_at text,
  notes text,
  sale_id uuid references sales(id) on delete set null,
  handled_by uuid references auth.users(id) on delete set null,
  last_message_at timestamptz not null default now(),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);
create index if not exists whatsapp_orders_list_idx on whatsapp_orders(org_id, status, last_message_at desc);
create index if not exists whatsapp_orders_sender_idx on whatsapp_orders(org_id, sender_key, last_message_at desc);
create index if not exists whatsapp_orders_waiting_idx on whatsapp_orders(updated_at) where read_state in ('waiting','reading');
create index if not exists whatsapp_orders_customer_idx on whatsapp_orders(customer_id);
create index if not exists whatsapp_orders_sale_idx on whatsapp_orders(sale_id);

create table if not exists whatsapp_order_items (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  order_id uuid not null references whatsapp_orders(id) on delete cascade,
  position integer not null default 0,
  said text not null,
  product_id uuid references products(id) on delete set null,
  quantity numeric(12,3) not null default 1 check (quantity > 0),
  unit_price numeric(12,3),
  sure boolean not null default false
);
create index if not exists whatsapp_order_items_order_idx on whatsapp_order_items(order_id);
create index if not exists whatsapp_order_items_product_idx on whatsapp_order_items(product_id);

create table if not exists whatsapp_messages (
  id uuid primary key default gen_random_uuid(),
  org_id uuid not null references organizations(id) on delete cascade,
  order_id uuid references whatsapp_orders(id) on delete cascade,
  wa_id text,
  direction text not null default 'in' check (direction in ('in','out')),
  kind text not null default 'text',
  body text,
  sent_at timestamptz not null default now(),
  unique (org_id, wa_id)
);
create index if not exists whatsapp_messages_order_idx on whatsapp_messages(order_id, sent_at);

create table if not exists report_shares (
  token_hash text primary key,
  org_id uuid not null references organizations(id) on delete cascade,
  user_id uuid not null references auth.users(id) on delete cascade,
  report_id text not null,
  params jsonb not null default '{}'::jsonb,
  expires_at timestamptz not null,
  created_at timestamptz not null default now()
);
create index if not exists report_shares_expiry_idx on report_shares(expires_at);

alter table alert_rules add column if not exists phone text;
alter table alert_rules add column if not exists checked_at timestamptz;
alter table alert_rules add column if not exists is_firing boolean not null default false;

alter table whatsapp_connections enable row level security;
alter table whatsapp_orders enable row level security;
alter table whatsapp_order_items enable row level security;
alter table whatsapp_messages enable row level security;
alter table report_shares enable row level security;
revoke all on whatsapp_connections, whatsapp_orders, whatsapp_order_items, whatsapp_messages, report_shares from public;
do $$ begin
  if exists (select 1 from pg_roles where rolname='anon') then
    revoke all on whatsapp_connections, whatsapp_orders, whatsapp_order_items, whatsapp_messages, report_shares from anon;
  end if;
  if exists (select 1 from pg_roles where rolname='authenticated') then
    revoke all on whatsapp_connections, whatsapp_orders, whatsapp_order_items, whatsapp_messages, report_shares from authenticated;
  end if;
end $$;
