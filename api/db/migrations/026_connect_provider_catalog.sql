alter table pos_providers
  add column if not exists internal boolean not null default false;

comment on column pos_providers.internal is
  'IDRAK''s own test connector, never offered to a merchant. Its existing connections and their history are untouched; the flag governs what is offered.';
comment on column pos_providers.capabilities is
  'Display copy only. The truth is the adapter''s Capabilities dataclass, which /integrations/providers reads.';
comment on column pos_providers.is_implemented is
  'Display copy only. The truth is services/pos/registry.REGISTRY.';
comment on column pos_providers.status is
  'Display copy only. The truth is routers/integrations.connectable(), which also answers /integrations/status.';

update pos_providers set internal = true where code in ('demo', 'lab_pos', 'lab_web');

update pos_providers
   set status = 'available', is_implemented = true,
       capabilities = '{"initial_import": true, "incremental": true, "refunds": true,
                        "webhook": true, "inventory": true}'::jsonb
 where code in ('loyverse', 'woocommerce');
