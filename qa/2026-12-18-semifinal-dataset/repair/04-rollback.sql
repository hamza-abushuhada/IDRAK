update sale_items si
   set unit_cost = b.old_unit_cost
  from sale_items_unit_cost_backup b
 where b.sale_item_id = si.id
   and si.unit_cost is distinct from b.old_unit_cost;

select count(*) still_differing
from sale_items_unit_cost_backup b
join sale_items si on si.id = b.sale_item_id
where si.unit_cost is distinct from b.old_unit_cost;
