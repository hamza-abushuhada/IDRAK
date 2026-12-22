-- 025_loyverse_inventory_authority.sql
--
-- A real Loyverse shop showed IDRAK holding -9.000 of an item the shop does not
-- track and has never reported a level for, and -1.000 of a second one from its
-- very first sale. Both figures were invented from sales alone: Loyverse's
-- finish() never set sales_adjust_inventory, so pipeline's default of true let a
-- sale decrement a balance the source owns.
--
-- T4.2 allows one inventory authority per organization and branch, and a
-- Loyverse connection with INVENTORY_READ is that authority: it publishes
-- absolute levels. IDRAK mirrors them and must not also write to them, exactly
-- as the Lab, the store key and WooCommerce already refuse to. Stock therefore
-- comes from snapshots alone; an item the shop does not track gets no row at
-- all, which is "unknown" told honestly rather than a negative told confidently.
--
-- Additive and idempotent. Nothing here touches sales, sale_items, unit_cost,
-- Excel-owned history or any financial formula.

-- 1. Existing connections, not only new ones.
UPDATE pos_connections
   SET config = coalesce(config, '{}'::jsonb) || '{"sales_adjust_inventory": false}'::jsonb,
       updated_at = now()
 WHERE provider_code = 'loyverse'
   AND coalesce((config->>'sales_adjust_inventory')::boolean, true) IS DISTINCT FROM false;

-- 2. Remove the levels that were invented rather than reported. A row with no
--    snapshot_at was never vouched for by the source: it exists only because a
--    sale moved it. A row WITH snapshot_at came from the source and is kept.
DELETE FROM inventory_levels il
 USING products p
 WHERE p.id = il.product_id
   AND il.snapshot_at IS NULL
   AND p.pos_connection_id IN (SELECT id FROM pos_connections WHERE provider_code = 'loyverse');
