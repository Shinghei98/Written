-- Read-only student overlay checks in the shared Written project. No account,
-- ticket, provider key or role password is read. Hosted HTTP routing, consent,
-- an active event and provider access are separate checks.
with
expected(signature, consumer) as (
    values
    ('public.student_profile_archive_path(uuid,text)', 'service_role'),
    ('public.student_written_profile_pool_dispatch(text,uuid,integer,integer)', 'anon'),
    ('api.student_campus_rehearsal_status(text,integer)', 'authenticated'),
    ('api.student_join_campus_rehearsal(text,integer)', 'authenticated'),
    ('api.student_campus_sol_pending()', 'authenticated'),
    ('api.student_request_campus_anchors(text,text)', 'authenticated'),
    ('api.student_request_campus_photo_anchors(uuid,jsonb,integer,text)', 'authenticated'),
    ('api.student_campus_anchors_status(text)', 'authenticated'),
    ('api.student_revoke_campus_anchors(text)', 'authenticated'),
    ('api.student_commit_campus_sol_deck(uuid,text,text[])', 'authenticated'),
    ('api.student_campus_sol_joint(uuid)', 'authenticated'),
    ('api.student_campus_corrections()', 'authenticated'),
    ('api.student_retract_campus_correction(uuid)', 'authenticated'),
    ('api.student_stage_personality_photo_page(uuid,uuid,integer,jsonb)', 'authenticated'),
    ('api.student_request_campus_anchor_profile(uuid,jsonb,text[],text)', 'authenticated'),
    ('api.student_campus_profile_status(uuid)', 'authenticated'),
    ('api.student_revoke_campus_profile(uuid)', 'authenticated'),
    ('api.student_personality_story_status(uuid)', 'authenticated'),
    ('api.student_personality_claim_review(uuid)', 'authenticated'),
    ('api.student_personality_claim_evidence(uuid,text,text)', 'authenticated'),
    ('api.student_edit_personality_claim(uuid,text,text,text,text,uuid)', 'authenticated'),
    ('api.student_personality_questions(uuid)', 'authenticated'),
    ('api.student_answer_personality_question(uuid,text,boolean)', 'authenticated'),
    ('api.student_favourite_personality_question(uuid,text)', 'authenticated'),
    ('api.student_neutral_personality_question(uuid,text)', 'authenticated'),
    ('api.student_personality_origin_art(uuid)', 'authenticated'),
    ('api.student_memory_hometown()', 'authenticated'),
    ('api.student_save_memory_hometown(text,text)', 'authenticated'),
    ('api.student_forget_source(text)', 'authenticated'),
    ('api.student_forget_distillation()', 'authenticated'),
    ('api.student_result_rows()', 'authenticated'),
    ('api.student_disconnect_all(uuid,text)', 'authenticated')
    union all select 'api.student_prewarm_profile()', 'authenticated'
        where to_regclass('student_private.profile_warm_request') is not null
), worker_api(signature) as (
    values
    ('student_private.campus_profile_pool_take(uuid)'),
    ('student_private.campus_profile_guard(uuid,text,integer)'),
    ('student_private.campus_profile_directory(uuid)'),
    ('student_private.campus_profile_complete(uuid,jsonb)'),
    ('student_private.campus_sol_reserve(uuid,integer)'),
    ('student_private.campus_sol_joint(uuid,jsonb)')
    union all select 'student_private.sol_preview(uuid,jsonb)' where exists(
        select from pg_attribute where attrelid='student_private.campus_anchors'::regclass
          and attname='sol_staged_taps' and not attisdropped)
), workers as (
    select oid, rolname, rolsuper, rolbypassrls, rolcreaterole, rolcreatedb, rolreplication, rolcanlogin
      from pg_roles where rolname in ('written_student_worker','written_student_job')
), rest_roles as (
    select oid, rolname from pg_roles where rolname in ('anon','authenticated','service_role')
), endpoints as (
    select e.*, p.oid, p.prosecdef, p.pronamespace
      from expected e left join pg_proc p on p.oid=to_regprocedure(e.signature)
), workers_allowed as (
    select a.*, p.oid, p.prosecdef from worker_api a left join pg_proc p on p.oid=to_regprocedure(a.signature)
), denied as (
    select * from rest_roles
    union all
    select oid, rolname from pg_roles where rolname in ('written_profile_worker','written_profile_job')
), restricted as (
    select * from denied
    union all
    select oid, rolname from workers
)
select
    (select count(*)=3 from rest_roles)
        and has_schema_privilege('authenticated','api','usage')
        and has_schema_privilege('anon','public','usage')
        and has_schema_privilege('service_role','public','usage') as rest_schemas,
    array(select signature from endpoints where oid is null order by 1) as missing_rpcs,
    array(select e.signature from endpoints e
           where e.oid is not null and (
               not e.prosecdef or exists (
                   select from restricted r
                   where has_function_privilege(r.oid, e.oid,'execute') <> (r.rolname=e.consumer)
               )) order by 1) as unsafe_rpcs,
    array(select p.oid::regprocedure::text from pg_proc p
          where p.pronamespace in ('api'::regnamespace, 'public'::regnamespace)
             and p.proname like 'student\_%'
             and not exists(select from endpoints e where e.oid=p.oid)
          order by 1) as unexpected_rpcs,
    (select count(*)=2 and bool_and(
        not (rolsuper or rolbypassrls or rolcreaterole or rolcreatedb or rolreplication)
        and (rolname='written_student_job' or not rolcanlogin)
        and has_schema_privilege(oid,'student_private','usage')
        and not has_schema_privilege(oid,'student_private','create')
        and not has_schema_privilege(oid,'private','usage')
    ) from workers)
        and pg_has_role('written_student_job','written_student_worker','usage')
        and not exists(select from pg_auth_members m join workers w on w.oid=m.member
                       where w.rolname <> 'written_student_job'
                         or m.roleid <> to_regrole('written_student_worker') or m.admin_option)
        as isolated_roles,
    not exists(select from workers w cross join workers_allowed a where a.oid is null
                 or not a.prosecdef or not has_function_privilege(w.oid,a.oid,'execute'))
        and not exists(select from workers w cross join pg_proc p
                       where p.pronamespace='student_private'::regnamespace
                         and has_function_privilege(w.oid,p.oid,'execute')
                         and not exists(select from workers_allowed a where a.oid=p.oid))
        as exact_worker_api,
    not exists(select from denied r where has_schema_privilege(r.oid,'student_private','usage'))
        and not exists(select from restricted r
                       where has_schema_privilege(r.oid,'student_api','usage,create')
                          or has_schema_privilege(r.oid,'student_gateway','usage,create'))
        and not exists(select from pg_class c cross join restricted r
                  where c.relnamespace='student_private'::regnamespace
                    and c.relkind in ('r','p','v','m','f')
                    and (has_table_privilege(r.oid,c.oid,'select,insert,update,delete,truncate,references,trigger')
                        or has_any_column_privilege(r.oid,c.oid,'select,insert,update,references')))
        as private_data_isolated,
    coalesce((select bool_and(
        has_table_privilege(r.oid,c.oid,'select')=(r.rolname='authenticated')
        and not has_table_privilege(r.oid,c.oid,'insert,update,delete,truncate,references,trigger')
        and not has_any_column_privilege(r.oid,c.oid,'insert,update,references')
    ) from pg_class c cross join restricted r
      where c.oid=to_regclass('public.student_summary_distilled_records') and c.relkind='v'),false)
        as student_read_only_summary,
    (select count(*)=2 from pg_trigger where tgenabled in ('O','A') and (
       (tgname='sol_clear' and tgrelid='student_private.campus_anchors'::regclass)
       or (tgname='sol_clear_joint' and tgrelid='student_private.campus_profile_runs'::regclass)))
        as student_deck_cleanup,
    (select count(*)=2 from information_schema.columns where table_schema='student_private'
        and table_name='personality_claims' and column_name in ('sol_answer','sol_proposition'))
        as student_memory_columns,
    (select count(*)=3 from storage.buckets where not public
      and id in ('chat-media','profile-photos','library-photos')) as private_buckets,
    (select count(*)=5 from pg_class where relnamespace='public'::regnamespace and relrowsecurity
      and relname in ('users','distilled_records','source_connections','health_signals','health_sports'))
        as shared_import_rls,
    (select rolcanlogin from workers where rolname='written_student_job') as worker_login_enabled,
    exists(select from student_private.campus_profile_dispatch where singleton
      and pipeline='campus-us-sol-breadth' and enabled_until>now() and remaining>0
      and last_tick between now()-interval '3 minutes' and now()) as dispatcher_live,
    exists(select from student_private.campus_profile_pool where singleton and not paused
      and opens_at<=now() and closes_at>now()+interval '15 minutes'
      and last_ready between now()-interval '3 minutes' and now()) as pool_live;
