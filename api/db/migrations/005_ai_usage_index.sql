create index if not exists ai_usage_org_time_idx on ai_usage(org_id, created_at desc) include (cost_usd);
