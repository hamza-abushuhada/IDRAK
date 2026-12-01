-- أداء "امسح كل الداتا" — الجزء الثاني (011 ما كانت كافية).
--
-- sales.customer_id مرجع لـ customers(id) بـ on delete set null، بلا فهرس.
-- عند حذف زبائن مؤسسة (customers where org_id=$1)، بوستغرس لازم يتحقق لكل
-- زبون محذوف: هل في صف بجدول sales (140 ألف+ صف، كل المؤسسات) بيشاور
-- عليه؟ بلا فهرس = فحص كامل للجدول × عدد الزبائن المحذوفين. هذا كان لسه
-- عم يعلّق /data/clear-all لثواني طويلة (TimeoutError على command_timeout=60)
-- حتى بعد فهارس 011 — لأنه عمود مختلف (customer_id مش product_id/branch_id).
--
-- idempotent، نفس أعراف 001-011.

create index if not exists sales_customer_idx on sales(customer_id);
