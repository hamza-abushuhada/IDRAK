-- أداء "امسح كل الداتا" (/data/clear-all) + حذف الفروع.
--
-- المشكلة: product_aliases.product_id و inventory_levels.product_id و
-- inventory_batches.product_id/branch_id و cleaning_runs.upload_id كلها
-- أعمدة FK بـ on delete cascade لكن بلا فهرس رائد عليها (inventory_levels
-- عندها فهرس composite لكن branch_id هو الرائد، فـ product_id لوحده بلا
-- فائدة). عند حذف كل منتجات/فروع مؤسسة، بوستغرس بيفحص هالجداول بمسح
-- كامل لكل صف محذوف (sequential scan × عدد المنتجات) بدل فهرس — وهو
-- أبطأ شي بزر "ابدأ من جديد" بعد تجربة ملفات كبيرة.
--
-- idempotent (if not exists)، نفس أعراف 001-010.

create index if not exists product_aliases_product_idx on product_aliases(product_id);
create index if not exists inventory_levels_product_idx on inventory_levels(product_id);
create index if not exists inventory_batches_product_idx on inventory_batches(product_id);
create index if not exists inventory_batches_branch_idx on inventory_batches(branch_id);
create index if not exists purchase_items_product_idx on purchase_items(product_id);
create index if not exists cleaning_runs_upload_idx on cleaning_runs(upload_id);
create index if not exists employees_branch_idx on employees(branch_id);
create index if not exists goals_branch_idx on goals(branch_id);
create index if not exists alert_rules_branch_idx on alert_rules(branch_id);
