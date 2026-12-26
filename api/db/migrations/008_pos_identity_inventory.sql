alter table pos_connections add column if not exists account_ref text not null default 'default';

alter table pos_source_records add column if not exists provider_code text;
alter table pos_source_records add column if not exists account_ref text;

update pos_source_records sr
   set provider_code = c.provider_code, account_ref = c.account_ref
  from pos_connections c
 where sr.connection_id = c.id
   and (sr.provider_code is null or sr.account_ref is null);

update pos_source_records
   set provider_code = coalesce(provider_code, 'unknown'),
       account_ref   = coalesce(account_ref, 'default')
 where provider_code is null or account_ref is null;

alter table pos_source_records alter column provider_code set not null;
alter table pos_source_records alter column account_ref set default 'default';
alter table pos_source_records alter column account_ref set not null;

delete from pos_source_records a
 using pos_source_records b
 where a.org_id = b.org_id and a.provider_code = b.provider_code
   and a.account_ref = b.account_ref and a.event_type = b.event_type
   and a.external_id = b.external_id
   and (a.updated_at, a.id) < (b.updated_at, b.id);

alter table pos_source_records
  drop constraint if exists pos_source_records_connection_id_event_type_external_id_key;
create unique index if not exists pos_source_records_identity_key
  on pos_source_records (org_id, provider_code, account_ref, event_type, external_id);

create index if not exists pos_connections_account_idx
  on pos_connections (org_id, provider_code, account_ref);
