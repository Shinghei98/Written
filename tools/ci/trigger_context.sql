-- Only the static checker runs in this session. The 0519 and 0542 contracts
-- exercise these triggers on the original relations with actual transition rows.

-- bind_personality_feedback is the only statement trigger that supplies this
-- transition table. The checker resolves the branch on row triggers too.
create temporary table new_aliases (like private.personality_concept_aliases);

-- check_import_write reads NEW.source only inside the source_connections
-- branch. Keep each health relation's real fields and supply the one field
-- that the checker resolves even on the other branch. Never change the real
-- tables or use these row shapes to check any other trigger.
create temporary table check_import_signals as
    select h.*, c.source from public.health_signals h cross join public.source_connections c
    with no data;
create temporary table check_import_sports as
    select h.*, c.source from public.health_sports h cross join public.source_connections c
    with no data;
