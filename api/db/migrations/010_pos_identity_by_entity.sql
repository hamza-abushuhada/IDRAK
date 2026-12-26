delete from pos_source_records a
 using pos_source_records b
 where a.org_id = b.org_id and a.provider_code = b.provider_code
   and a.account_ref = b.account_ref and a.entity = b.entity
   and a.external_id = b.external_id
   and (a.updated_at, a.id) < (b.updated_at, b.id);

drop index if exists pos_source_records_identity_key;
create unique index if not exists pos_source_records_identity_key
  on pos_source_records (org_id, provider_code, account_ref, entity, external_id);
