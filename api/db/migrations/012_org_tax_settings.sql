alter table organizations
  add column if not exists tax_mode text not null default 'none',
  add column if not exists tax_rate numeric(5,2);

alter table organizations
  drop constraint if exists organizations_tax_mode_check;

alter table organizations
  add constraint organizations_tax_mode_check
    check (tax_mode in ('none','from_file','included','excluded'));
