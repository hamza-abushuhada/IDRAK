-- 09-rollback-backfill.sql — undoes 08-backfill.sql exactly.
--
-- Every repaired row's previous value was recorded before it was written, so this
-- restores the exact prior state. Run it alone; it must report the same row count
-- that step 2 reported. Nothing else is touched.
update sale_items si
   set unit_cost = b.old_cost
  from sale_items_unit_cost_backup b
 where b.item_id = si.id
   and si.org_id = b.org_id
   and si.unit_cost is distinct from b.old_cost;

-- After this, 07-dry-run.sql reports rows_to_repair 3854 and the old totals again
-- (116489.046 / 115198.819). Keep the backup table; drop it only once the repair
-- is accepted for good.
