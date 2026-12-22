-- 026 — the connector catalogue stops contradicting the connectors.
--
-- Production served `status: coming_soon`, `is_implemented: false` and
-- `inventory: false` for Loyverse and WooCommerce long after both were built,
-- tested and configured. Nobody set those values wrongly: 007 seeded the table
-- with architecture-only categories, and 013 and 023 then added the two real
-- providers with ON CONFLICT DO NOTHING, which is a no-op against a code that
-- already exists — and `loyverse` and `woocommerce` did, because the merchant
-- -facing row and the architecture row share one primary key. 025 later gave
-- Loyverse authority over stock without touching its `capabilities` copy.
--
-- The API no longer reads any of these three columns as truth: /integrations/providers
-- derives implementation from the adapter registry, capabilities from the
-- adapter itself, and availability from this deployment's configuration. This
-- migration brings the stored rows into line with that, so the table an
-- operator reads by hand says the same thing as the API, and marks which
-- connectors exist only for IDRAK's own testing.
--
-- Nothing here touches a connection, a sale, an inventory level, a cost or an
-- audit entry. pos_providers is a catalogue of connector types.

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

-- The two commercial connectors, as the code has had them for some time.
update pos_providers
   set status = 'available', is_implemented = true,
       capabilities = '{"initial_import": true, "incremental": true, "refunds": true,
                        "webhook": true, "inventory": true}'::jsonb
 where code in ('loyverse', 'woocommerce');
