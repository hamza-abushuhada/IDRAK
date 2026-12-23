-- One business's sales by customer, without walking everyone else's.
--
-- The customers page reads each customer's history. The only index on the
-- customer was across all businesses, so the read grew with the platform rather
-- than with the shop.
create index if not exists sales_org_customer_idx on sales (org_id, customer_id) where customer_id is not null;
