-- 0486 — an UPDATE from a user's session needs a WHERE.
--
-- **Disconnect all has failed in production since 0415**, and so has
-- anything else that moves a user's state revision from the app (striking
-- a term off Memories, restoring one). Seen 2026-11-07 while recording
-- Google's verification video: "Disconnected, but your terms are still
-- there — UPDATE requires a WHERE clause — 21000".
--
-- The chain: `api.forget_distillation` bumps `user_state_versions.revision`
-- -> `user_state_versions_enqueue_recompute` (0131) ->
-- `enqueue_recompute_on_analysis_change`, which since 0415 bumps the
-- single-row `analysis_epoch` with a bare `update ... set`. Supabase loads
-- pg-safeupdate for PostgREST sessions, so that statement raises and the
-- whole RPC rolls back. Migrations run as `postgres` without it, which is
-- why 0415's own enqueue — and every replay — passed.
--
-- The fix is `where true` and nothing else; the body is 0415's verbatim.
-- `bump_all_matching_terms_generations` (0485) gets the same treatment: it
-- fires per statement on the ontology tables, today only from migrations,
-- but the next caller should not rediscover this.
--
-- **The rule this buys: every UPDATE in a function a user's session can
-- reach carries a WHERE, single-row tables included.**

begin;

create or replace function semantic_private.enqueue_recompute_on_analysis_change(
  p_reason text, p_user_id uuid default null)
returns integer
language plpgsql
security definer
set search_path to ''
as $function$
declare
  ontology_version_id_value uuid;
  resolver_model_id_value uuid;
  scorer_model_id_value uuid;
  embedding_model_id_value uuid;
  calibration_release_id_value uuid;
  epoch_value bigint;
  enqueued integer := 0;
begin
  select id into ontology_version_id_value from ontology.versions
   where status = 'published' order by created_at desc, id limit 1;
  select id into resolver_model_id_value from ontology.model_versions
   where model_role = 'resolver' and status = 'active'
   order by created_at desc, id limit 1;
  select id into scorer_model_id_value from ontology.model_versions
   where model_role = 'scorer' and status = 'active'
   order by created_at desc, id limit 1;
  select id into embedding_model_id_value from ontology.embedding_models
   where status = 'active' order by created_at desc, id limit 1;
  select id into calibration_release_id_value
    from semantic_private.calibration_releases where status = 'active';

  if ontology_version_id_value is null
     or resolver_model_id_value is null
     or scorer_model_id_value is null then
    raise exception 'no published ontology or no active resolver/scorer to recompute against';
  end if;

  -- Declaring the change IS the epoch bump.
  -- `where true`: one row by construction, but pg-safeupdate (loaded for
  -- every PostgREST session) refuses any UPDATE without a WHERE, and this
  -- runs inside the revision trigger that user actions fire.
  update semantic_private.analysis_epoch
     set epoch = epoch + 1, bumped_at = now(), reason = left(p_reason, 500)
   where true
  returning epoch into epoch_value;

  with candidates as (
    select s.user_id, s.revision
    from semantic_private.user_state_versions s
    where s.revision > 0
      and (p_user_id is null or s.user_id = p_user_id)
      and not exists (
        select 1 from semantic_private.semantic_runs r
        where r.user_id = s.user_id
          and r.input_revision = s.revision
          and r.analysis_epoch is not distinct from epoch_value
      )
  ), inserted as (
    insert into semantic_private.worker_jobs (
      job_type, user_id, payload, idempotency_key
    )
    select
      'recompute_user', c.user_id,
      jsonb_strip_nulls(jsonb_build_object(
        'user_id', c.user_id::text,
        'input_revision', c.revision,
        'ontology_version_id', ontology_version_id_value::text,
        'resolver_model_id', resolver_model_id_value::text,
        'scorer_model_id', scorer_model_id_value::text,
        'embedding_model_id', embedding_model_id_value::text
      )),
      'analysis-change:' || c.user_id::text || ':' || c.revision::text
        || ':epoch-' || epoch_value::text
    from candidates c
    on conflict (idempotency_key) do nothing
    returning 1
  )
  select count(*) into enqueued from inserted;

  raise notice 'enqueue_recompute_on_analysis_change(%): epoch %, % job(s)',
    p_reason, epoch_value, enqueued;
  return enqueued;
end
$function$;

create or replace function semantic_private.bump_all_matching_terms_generations()
returns trigger
language plpgsql
security definer
set search_path = ''
as $$
begin
  update semantic_private.matching_terms_generations
     set generation = generation + 1
   where true;
  return null;
end;
$$;
revoke all on function semantic_private.bump_all_matching_terms_generations()
  from public, anon, authenticated;

commit;
