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
--
-- WHY THE CLEANUP IN STEP 3 IS NARROWER THAN "snapshot_at IS NULL"
--
-- `snapshot_at` only exists from migration 022. Every inventory_levels row
-- written before 022 therefore carries NULL, whatever wrote it — and the
-- Excel/import path (routers/data.py) still writes inventory_levels with no
-- snapshot_at today. So "snapshot_at is null on a Loyverse-owned product" does
-- NOT mean "invented by a sale": on a database that ran a Loyverse connection
-- before 022, or where an owner uploaded a stock count for a product Loyverse
-- created, it also matches figures a human counted. Deleting those would
-- destroy Excel-owned records.
--
-- Three guards, each of which only ever removes rows, never adds any:
--
--   1. The branch's inventory authority. If pos_inventory_authority names a
--      connection for that branch and it is not the Loyverse connection that
--      owns the product, the row belongs to another source and is left alone.
--   2. The sign. An invented balance begins at zero and is only ever moved by
--      sales and returns, so it cannot be positive without a return exceeding
--      the sales of that item. A counted figure is normally positive. Rows
--      above zero are therefore kept. The cost of this is stated plainly: an
--      invented balance that returns pushed above zero survives, and no
--      snapshot will arrive for an untracked item to correct it. Keeping a
--      stranger's number is the lesser harm against deleting a real one.
--   3. Reversibility. Whatever step 3 does remove is copied first into
--      connect_repair.inventory_levels_025_backup, so the cleanup can be undone
--      exactly. The schema is locked down like repair_a2: RLS on, no policy,
--      every grant revoked.

-- 1. Existing connections, not only new ones.
UPDATE pos_connections
   SET config = coalesce(config, '{}'::jsonb) || '{"sales_adjust_inventory": false}'::jsonb,
       updated_at = now()
 WHERE provider_code = 'loyverse'
   AND coalesce((config->>'sales_adjust_inventory')::boolean, true) IS DISTINCT FROM false;

-- 2. Somewhere to put what step 3 removes, so nothing is lost irrecoverably.
CREATE SCHEMA IF NOT EXISTS connect_repair;

CREATE TABLE IF NOT EXISTS connect_repair.inventory_levels_025_backup (
  id          uuid,
  org_id      uuid,
  branch_id   uuid,
  product_id  uuid,
  quantity    numeric(12,3),
  updated_at  timestamptz,
  snapshot_at timestamptz,
  removed_at  timestamptz NOT NULL DEFAULT now()
);

ALTER TABLE connect_repair.inventory_levels_025_backup ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON SCHEMA connect_repair FROM public;
REVOKE ALL ON connect_repair.inventory_levels_025_backup FROM public;

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'anon') THEN
    EXECUTE 'REVOKE ALL ON SCHEMA connect_repair FROM anon';
    EXECUTE 'REVOKE ALL ON connect_repair.inventory_levels_025_backup FROM anon';
  END IF;
  IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'authenticated') THEN
    EXECUTE 'REVOKE ALL ON SCHEMA connect_repair FROM authenticated';
    EXECUTE 'REVOKE ALL ON connect_repair.inventory_levels_025_backup FROM authenticated';
  END IF;
END $$;

-- 3. Remove the levels that were invented rather than reported, and only those.
--    A row with snapshot_at came from the source and is kept. A row in a branch
--    another connection owns is kept. A row above zero is kept.
CREATE TEMPORARY TABLE invented_levels_025 ON COMMIT DROP AS
SELECT il.id, il.org_id, il.branch_id, il.product_id, il.quantity,
       il.updated_at, il.snapshot_at
  FROM inventory_levels il
  JOIN products p ON p.id = il.product_id
  JOIN pos_connections c ON c.id = p.pos_connection_id
 WHERE c.provider_code = 'loyverse'
   AND il.snapshot_at IS NULL
   AND il.quantity <= 0
   AND NOT EXISTS (
         SELECT 1
           FROM pos_inventory_authority a
          WHERE a.org_id = il.org_id
            AND a.branch_id = il.branch_id
            AND a.connection_id <> c.id
       );

INSERT INTO connect_repair.inventory_levels_025_backup
       (id, org_id, branch_id, product_id, quantity, updated_at, snapshot_at)
SELECT id, org_id, branch_id, product_id, quantity, updated_at, snapshot_at
  FROM invented_levels_025;

DELETE FROM inventory_levels il
 USING invented_levels_025 d
 WHERE il.id = d.id;
