alter table uploads add column if not exists content_hash text;

create index if not exists uploads_org_content_hash on uploads(org_id, content_hash)
  where content_hash is not null;
