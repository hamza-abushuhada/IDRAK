UPDATE pos_connections
   SET config = coalesce(config, '{}'::jsonb) || '{"sales_adjust_inventory": false}'::jsonb,
       updated_at = now()
 WHERE provider_code = 'loyverse'
   AND coalesce((config->>'sales_adjust_inventory')::boolean, true) IS DISTINCT FROM false;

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
