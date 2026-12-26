-- Recreating public in the Docker replay discards Supabase's schema-specific
-- default grants. Restore just the client operations used in 0540–0542.
-- Do this after the original tables and invoker view exist, before later
-- migrations can narrow access. All four tables retain their owner RLS.
grant select, insert, delete on public.distilled_records, public.source_connections,
    public.health_signals, public.health_sports to authenticated;
grant update (last_distilled_at, record_count) on public.source_connections to authenticated;
grant select on public.summary_distilled_records to authenticated;
-- The 0010 chat-media policy is also planned for raw archive Storage inserts.
grant select (id, user_a, user_b) on public.conversations to authenticated;
