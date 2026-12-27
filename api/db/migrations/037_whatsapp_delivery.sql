-- What became of an answer after Meta accepted it. Older answers stay null: nobody recorded it.
alter table whatsapp_messages add column if not exists delivery text
  check (delivery in ('accepted','sent','delivered','read','failed'));
alter table whatsapp_messages add column if not exists delivery_code integer;
alter table whatsapp_messages add column if not exists delivery_note text;
