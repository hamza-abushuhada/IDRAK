-- Import safety: a content fingerprint per upload, so the same file cannot be
-- imported twice under a different name.
--
-- Until now an upload was recognised by its column names only (the mapping memory).
-- Re-uploading last month's sales export, renamed, imported every sale a second
-- time: revenue, quantities and profit all doubled, with nothing in the data to
-- say which copy was which.
--
-- The hash is over the parsed table (headers and cell values), not the bytes, so a
-- re-save from Excel is still recognised as the same content. It is scoped by
-- org_id everywhere it is read: two organizations uploading the same price list
-- never see each other's files.

alter table uploads add column if not exists content_hash text;

create index if not exists uploads_org_content_hash on uploads(org_id, content_hash)
  where content_hash is not null;
