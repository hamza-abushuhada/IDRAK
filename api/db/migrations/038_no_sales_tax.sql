-- Idrak no longer keeps sales tax: a sale is what the customer paid.
-- Run this only after the API that stopped using these columns is live. The columns can't be brought back.
set lock_timeout = '10s';

do $$ begin
  if exists (select 1 from information_schema.columns
             where table_schema = 'public' and table_name = 'sales' and column_name = 'charges_tax') then
    update sales set fees = fees + charges_tax where charges_tax <> 0;
  end if;
end $$;

drop view if exists v_sales;
create view v_sales with (security_invoker = true) as
select s.id as sale_id, s.org_id, s.invoice_number, s.sold_at, (s.sold_at at time zone 'Asia/Amman')::date as sale_date,
       b.name as branch, e.full_name as cashier, c.full_name as customer,
       s.subtotal, s.discount, s.total, s.payment_method, s.status
from sales s
left join branches b on b.id = s.branch_id
left join employees e on e.id = s.employee_id
left join customers c on c.id = s.customer_id;
revoke all on v_sales from anon, authenticated;
grant select on v_sales to basira_ai_reader;

alter table sales
  drop column if exists tax,
  drop column if exists charges_tax,
  drop column if exists buyer_tax_number;

alter table products drop column if exists tax_rate;

alter table organizations
  drop constraint if exists organizations_tax_mode_check,
  drop column if exists tax_number,
  drop column if exists tax_mode,
  drop column if exists tax_rate;

reset lock_timeout;
