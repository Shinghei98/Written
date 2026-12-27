-- Operator-only check after stage_workers.sql. One read-only snapshot.
-- All columns must be true before treating the database as fully staged.
-- An intentionally deferred pilot_art.sql reports art_gate_installed=false.
-- This cannot establish whether a desktop process, AWS rule or key is active.
with workers as (
    select r.*, case rolname when 'written_pet' then 'pet' when 'written_origin' then 'origin'
                           else 'profile' end as lane
      from pg_roles r
     where rolname in ('written_profile_worker','written_profile_job','written_origin','written_pet')
), allowed(lane,fn) as (
    values ('profile','private.campus_profile_take(text)'::regprocedure),
           ('profile','private.campus_profile_guard(uuid,text,integer)'::regprocedure),
           ('profile','private.campus_profile_directory(uuid)'::regprocedure),
           ('profile','private.campus_profile_complete(uuid,jsonb)'::regprocedure),
           ('origin','private.lease_origin_art()'::regprocedure),
           ('origin','private.origin_ticket_current(uuid)'::regprocedure),
           ('origin','private.finish_origin_art(uuid,text,bytea)'::regprocedure),
           ('origin','private.fail_origin_art(uuid)'::regprocedure),
           ('pet','private.lease_pet_art()'::regprocedure),
           ('pet','private.pet_ticket_current(uuid)'::regprocedure),
           ('pet','private.finish_pet_art(uuid,text,bytea)'::regprocedure)
), endpoints(consumer,fn) as (
    values ('authenticated','api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure),
           ('authenticated','api.revoke_campus_profile(uuid)'::regprocedure),
           ('authenticated','api.campus_profile_status(uuid)'::regprocedure),
           ('authenticated','api.pet_sticker(uuid,text,text)'::regprocedure),
           ('authenticated','api.set_grow_notification(text,uuid,uuid,boolean,bigint)'::regprocedure),
           ('service_role','public.claim_grow_notification(uuid)'::regprocedure),
           ('service_role','public.profile_archive_path(uuid,text)'::regprocedure),
           ('service_role','public.pet_archive_path(uuid,text)'::regprocedure),
           ('anon','public.written_sticker_dispatch(text)'::regprocedure),
           ('anon','public.written_profile_dispatch(text)'::regprocedure),
           ('anon','public.written_profile_heartbeat(text)'::regprocedure)
)
select
    (select count(*)=4 and bool_and(not (rolcanlogin or rolsuper or rolbypassrls or rolcreaterole
                              or rolcreatedb or rolreplication or (lane<>'profile' and rolinherit))
           and has_schema_privilege(oid,'private','usage')
           and not has_schema_privilege(oid,'private','create')) from workers)
        and not exists(select from pg_auth_members m join workers w on m.member=w.oid
             where w.rolname<>'written_profile_job' or m.roleid<>to_regrole('written_profile_worker')
                or m.admin_option)
        -- NOLOGIN does not stop an existing member assuming the role.
        -- PostgreSQL can give the creating administrator ADMIN OPTION.
        and not exists(select from pg_auth_members m join workers w on m.roleid=w.oid
             join pg_roles receiver on receiver.oid=m.member
             where not (w.rolname='written_profile_worker' and receiver.rolname='written_profile_job')
               and not (m.admin_option and (receiver.rolsuper or
                         (receiver.rolname='postgres' and receiver.rolcreaterole))))
        as logins_disabled_and_limited,
    not exists(select from workers w cross join pg_proc p
                where p.pronamespace='private'::regnamespace
                  and has_function_privilege(w.oid,p.oid,'execute')
                      <> exists(select from allowed a where a.lane=w.lane and a.fn=p.oid))
        as private_worker_grants_exact,
    not exists(select from workers w cross join pg_class c
                where c.relkind in ('r','v','m','p','f')
                  and (c.relnamespace in ('private'::regnamespace,'semantic_private'::regnamespace)
                      or c.oid in ('public.source_connections'::regclass,'public.distilled_records'::regclass,
                                   'public.device_tokens'::regclass,'storage.objects'::regclass,'auth.users'::regclass))
                  and (has_any_column_privilege(w.oid,c.oid,'select,insert,update,references')
                       or has_table_privilege(w.oid,c.oid,'delete,truncate,trigger')))
        as worker_tables_denied,
    not exists(select from endpoints e cross join pg_roles r
                where r.rolname in ('anon','authenticated','service_role',
                                    'written_profile_job','written_profile_worker','written_pet','written_origin')
                  and has_function_privilege(r.oid,e.fn,'execute') <> (r.rolname=e.consumer))
        as rpc_grants_exact,
    (select count(*)=7 and bool_and(relrowsecurity) from pg_class where relnamespace='private'::regnamespace
        and relname in ('campus_profile_runs','campus_profile_consent','campus_profile_routes',
                        'campus_profile_dispatch','campus_profile_budget','sticker_dispatch_config','grow_notifications'))
        as controls_rls_enabled,
    not exists(select from private.campus_profile_routes)
        and not exists(select from private.campus_profile_consent)
        and not exists(select from private.campus_profile_runs)
        and not exists(select from private.campus_profile_budget)
        and not exists(select from private.campus_profile_dispatch) as profile_closed,
    not exists(select from private.sticker_dispatch_config)
        and not exists(select from private.pet_art_service where until_at>statement_timestamp())
        and not exists(select from private.origin_art where leased_until>statement_timestamp())
        and not exists(select from private.pet_art where expires_at>statement_timestamp()) as artwork_idle,
    to_regclass('private.campus_sticker_reports') is not null
        and to_regclass('private.campus_origin_due') is not null
        and to_regclass('private.campus_pet_due') is not null
        and to_regprocedure('private.campus_sticker_open(text)') is not null
        and to_regprocedure('private.pet_archive_path(uuid,text)') is not null
        and to_regprocedure('private.pet_sticker(uuid,text,text)') is not null
        as art_gate_installed,
    to_regprocedure('private.sticker_share_checkout(uuid,text,text,jsonb)') is not null
        and to_regprocedure('api.sticker_share_checkout(uuid,text,text,jsonb)') is not null
        and not exists(
            select from pg_roles r
             where r.rolname in ('anon','authenticated','service_role',
                                 'written_profile_job','written_profile_worker','written_pet','written_origin')
               and (has_function_privilege(r.oid,to_regprocedure('private.sticker_share_checkout(uuid,text,text,jsonb)'),'execute')
                    or has_function_privilege(r.oid,to_regprocedure('api.sticker_share_checkout(uuid,text,text,jsonb)'),'execute')
                       <> (r.rolname='authenticated')))
        as digital_notebook_installed,
    private.personality_card_selection()='written-cards-15' and exists (
        select from ontology.versions v join ontology.concept_revisions c on c.ontology_version_id=v.id
         where v.status='published' and c.status='active') as catalogue_ready;
