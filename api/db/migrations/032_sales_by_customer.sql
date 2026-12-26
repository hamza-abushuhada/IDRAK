create index if not exists sales_org_customer_idx on sales (org_id, customer_id) where customer_id is not null;
