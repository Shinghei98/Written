-- Read-only. The workdir builder replaces the project marker with a verified
-- project ref. Database schema privileges and HTTP exposure are separate tests.
with target as (
    select 'https://<project>.supabase.co/functions/v1/' as root
),
expected(routine, consumer) as (
    values
        ('public.profile_archive_path(uuid,text)'::regprocedure, 'service_role'),
        ('api.join_campus_rehearsal(text,integer)'::regprocedure, 'authenticated'),
        ('api.campus_rehearsal_status(text,integer)'::regprocedure, 'authenticated'),
        ('api.campus_sol_pending()'::regprocedure, 'authenticated'),
        ('api.request_campus_anchors(text,text)'::regprocedure, 'authenticated'),
        ('api.campus_anchors_status(text)'::regprocedure, 'authenticated'),
        ('api.commit_campus_sol_deck(uuid,text,text[])'::regprocedure, 'authenticated'),
        ('api.campus_sol_joint(uuid)'::regprocedure, 'authenticated'),
        ('api.personality_claim_review(uuid)'::regprocedure, 'authenticated')
)
select
    has_schema_privilege('authenticated','public','usage')
        and has_schema_privilege('authenticated','api','usage')
        and not has_schema_privilege('authenticated','private','usage')
        and not has_schema_privilege('anon','private','usage')
        and not has_schema_privilege('authenticated','semantic_private','usage') as client_schemas,
    not exists (
        select from expected e cross join pg_roles r
         where r.rolname in ('anon','authenticated','service_role','written_profile_worker','written_profile_job')
           and has_function_privilege(r.oid, e.routine, 'execute')<>(r.rolname=e.consumer)
    ) as rpc_permissions,
    (select count(*)=2 from pg_trigger where tgrelid='auth.users'::regclass
      and tgname in ('on_auth_user_created','on_auth_user_phone_changed')
      and tgenabled in ('O','A')) as account_triggers,
    not has_column_privilege('authenticated','public.users','phone','update')
        and not has_column_privilege('authenticated','public.users','phone','insert') as phone_protected,
    (select count(*)=3 from storage.buckets where not public
      and id in ('chat-media','profile-photos','library-photos')) as private_buckets,
    (select count(*)=5 from pg_class where relnamespace='public'::regnamespace and relrowsecurity
      and relname in ('users','distilled_records','source_connections','health_signals','health_sports')) as import_rls,
    (select count(*) from ontology.concept_revisions c join ontology.versions v
        on c.ontology_version_id=v.id where v.status='published' and c.status='active') as public_vocabulary,
    private.personality_card_selection()='written-cards-15' as card_set,
    (select count(*)=3 from pg_trigger where tgenabled in ('O','A') and (
       (tgname='sol_clear' and tgrelid='private.campus_anchors'::regclass)
       or (tgname='sol_clear_joint' and tgrelid='private.campus_profile_runs'::regclass)
       or (tgname='anchor_disconnect' and tgrelid='public.source_connections'::regclass))) as sol_triggers,
    exists(select from private.import_cleanup_config c,target t
      where c.id and c.worker_url=t.root||'import-cleanup') as cleanup_bound,
    exists(select from private.x_replay_config c,target t
      where c.id and c.enabled and c.pilot_owner is null and c.compliance_url=t.root||'x-replay-compliance') as x_bound,
    exists(select from private.campus_profile_dispatch where singleton
      and pipeline='campus-us-sol-breadth' and enabled_until>now() and remaining>0
      and last_tick between now()-interval '3 minutes' and now()) as dispatcher_live,
    exists(select from private.campus_profile_pool where singleton and not paused and opens_at<=now()
      and closes_at>now()+interval '15 minutes' and last_ready between now()-interval '3 minutes' and now()) as pool_live;
