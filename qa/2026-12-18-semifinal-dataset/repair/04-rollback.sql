-- 04 — ROLLBACK.  THE ONLY WRITING STATEMENT IN THIS FOLDER.
-- Restores every unit_cost the backfill changed, from the backup table it wrote.
-- Run inside an explicit transaction and check the count before committing.
--
--   begin;
--   \i 04-rollback.sql
--   -- read the count, then:
--   commit;   -- or: rollback;

update sale_items si
   set unit_cost = b.old_unit_cost
  from sale_items_unit_cost_backup b
 where b.sale_item_id = si.id
   and si.unit_cost is distinct from b.old_unit_cost;

-- Must come back to zero rows once the statement above has run.
select count(*) still_differing
from sale_items_unit_cost_backup b
join sale_items si on si.id = b.sale_item_id
where si.unit_cost is distinct from b.old_unit_cost;
