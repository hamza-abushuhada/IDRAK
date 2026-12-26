alter table pos_wc_credentials add column if not exists webhook_secret_encrypted text;
alter table pos_wc_credentials add column if not exists webhook_ids jsonb not null default '[]'::jsonb;

alter table pos_wc_intents add column if not exists scope text not null default 'read';
do $$ begin
  if not exists (select 1 from pg_constraint where conname = 'pos_wc_intents_scope_check'
                   and conrelid = 'pos_wc_intents'::regclass) then
    alter table pos_wc_intents add constraint pos_wc_intents_scope_check check (scope in ('read', 'read_write'));
  end if;
end $$;

alter table pos_webhook_deliveries add column if not exists topic text;
alter table pos_webhook_deliveries add column if not exists stream text;
alter table pos_webhook_deliveries add column if not exists source_at timestamptz;
alter table pos_webhook_deliveries add column if not exists processed_at timestamptz;
create index if not exists pos_webhook_deliveries_waiting_idx
  on pos_webhook_deliveries (connection_id, stream) where processed_at is null and stream is not null;

update pos_providers set
  capabilities = capabilities || '{"webhook": true}'::jsonb,
  description = 'WooCommerce online store over the REST API with a key the owner approves in their own store.',
  description_ar = 'متجر WooCommerce عبر REST API بمفتاح يوافق عليه المالك من متجره نفسه.'
where code = 'woocommerce';
