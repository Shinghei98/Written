-- The shared import schema is authoritative. Keep only connection identity
-- here so a source removed by another client invalidates dependent state.
create function student_private.sync_scope() returns void
language plpgsql security invoker set search_path='' as $$
declare me uuid:=auth.uid();
begin
    if me is null then raise exception 'Missing owner' using errcode='42501'; end if;
    perform pg_advisory_xact_lock(hashtextextended('student-scope:'||me::text,0));
    if not student_private.inputs_current(me) then
        delete from student_private.source_scope where user_id=me;
    end if;
    insert into student_private.source_scope(user_id,source,connected_at)
       select c.user_id,c.source,c.connected_at from public.source_connections c
        where c.user_id=me
    on conflict(user_id,source) do nothing;
end $$;

create function api.student_disconnect_all(p_expected_owner uuid,p_expected_root text) returns text
language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); new_root text;
begin
    if me is null or me is distinct from p_expected_owner
      then raise exception 'Wrong account' using errcode='42501'; end if;
    perform pg_advisory_xact_lock(hashtextextended('import:'||me::text,0));
    if private.import_storage_root(me) is distinct from p_expected_root
        then return private.import_storage_root(me); end if;
    new_root:=api.disconnect_all(me,p_expected_root);
    delete from student_private.source_scope where user_id=me;
    delete from student_private.memory_hometowns where user_id=me;
    delete from student_private.campus_corrections where user_id=me;
    return new_root;
end $$;

create function api.student_forget_source(p_source text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); result jsonb;
begin
    if me is null then raise exception 'Wrong account' using errcode='42501'; end if;
    result:=api.forget_source(p_source);
    -- This RPC speaks the vault source vocabulary, which can differ from the
    -- native connection key. Invalidate all cross-source dependencies safely.
    delete from student_private.source_scope where user_id=me;
    return result;
end $$;

create function api.student_forget_distillation() returns jsonb
language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); result jsonb;
begin
    if me is null then raise exception 'Wrong account' using errcode='42501'; end if;
    result:=api.forget_distillation();
    delete from student_private.source_scope where user_id=me;
    delete from student_private.campus_corrections where user_id=me;
    return result;
end $$;

-- Only the authenticated owner's receipts can appear. An existing pilot
-- result never serves as a student publication or as Personality evidence.
create function api.student_result_rows() returns setof public.summary_distilled_records
language sql stable security definer set search_path='' as $$
    select d.* from student_private.summary_distilled_records d
     where d.user_id=auth.uid() and d.data_type='personality_result'
       and exists(select from student_private.campus_profile_runs r
          where r.user_id=d.user_id and r.state='complete'
            and r.import_id::text=d.extra->>'import_id'
            and r.revision=student_private.personality_revision(d.user_id))
$$;
create view public.student_summary_distilled_records with (security_invoker=true) as
    select d.* from public.summary_distilled_records d
     where d.user_id=auth.uid() and d.data_type<>'personality_result'
    union all select * from api.student_result_rows();
revoke all on public.student_summary_distilled_records from public,anon,authenticated,service_role;
grant select on public.student_summary_distilled_records to authenticated;
revoke all on function api.student_disconnect_all(uuid,text),api.student_forget_source(text),
    api.student_forget_distillation(),api.student_result_rows() from public,anon,authenticated,service_role;
grant execute on function api.student_disconnect_all(uuid,text),api.student_forget_source(text),
    api.student_forget_distillation(),api.student_result_rows() to authenticated;

-- No replacement of a pre-existing API, including in the student namespace.
-- Forward the same arguments, defaults and return shape. Only build 98 uses
-- these isolated endpoints. The deprecated direct worker and swipe RPCs are
-- intentionally absent from the allowlist.
do $surface$
declare f record; target text; consumer text; actual text; sig text; prep text;
begin
 for f in
    select p.oid,p.proname as name,p.pronargs,p.proretset, n.nspname as ns,
           pg_get_function_arguments(p.oid) as args, pg_get_function_result(p.oid) as result,
           oidvectortypes(p.proargtypes) as types
      from pg_proc p join pg_namespace n on n.oid=p.pronamespace
     where (n.nspname='student_gateway' and p.proname in
            ('profile_archive_path','written_profile_pool_dispatch'))
        or (n.nspname='student_api' and p.proname in
            ('campus_rehearsal_status','join_campus_rehearsal','campus_sol_pending',
             'request_campus_anchors','request_campus_photo_anchors','campus_anchors_status',
             'revoke_campus_anchors','commit_campus_sol_deck','campus_sol_joint',
             'campus_corrections','retract_campus_correction','request_campus_anchor_profile',
             'campus_profile_status','revoke_campus_profile','stage_personality_photo_page',
             'personality_story_status','personality_claim_review','personality_origin_art',
             'personality_claim_evidence','edit_personality_claim','personality_questions',
             'answer_personality_question','neutral_personality_question','favourite_personality_question',
             'memory_hometown','save_memory_hometown'))
 loop
    target:=case when f.ns='student_api' then 'api' else 'public' end;
    consumer:=case when target='api' then 'authenticated'
                   when f.name='profile_archive_path' then 'service_role' else 'anon' end;
    select coalesce(string_agg('$'||i::text,',' order by i),'') into actual from generate_series(1,f.pronargs) i;
    sig:=format('%I.student_%s(%s)',target,f.name,f.types);
    prep:=case when target='api' then 'perform student_private.sync_scope();' else '' end;
    execute format(
        'create function %I.student_%s(%s) returns %s language plpgsql security definer set search_path='''' as %L',
        target,f.name,f.args,f.result,
        format('begin %s %s %I.%I(%s); end',
            prep,case when f.proretset then 'return query select * from' else 'return' end,
            f.ns,f.name,actual));
    execute format('revoke all on function %s from public,anon,authenticated,service_role',sig);
    execute format('grant execute on function %s to %I',sig,consumer);
 end loop;
end $surface$;

revoke all on all tables in schema student_private from public,anon,authenticated,service_role,
    written_student_worker,written_student_job;
revoke all on all functions in schema student_api,student_gateway,student_private
    from public,anon,authenticated,service_role,written_student_worker,written_student_job;
grant execute on function student_private.campus_profile_pool_take(uuid),
    student_private.campus_profile_guard(uuid,text,integer),
    student_private.campus_profile_directory(uuid),
    student_private.campus_profile_complete(uuid,jsonb),
    student_private.campus_sol_reserve(uuid,integer),
    student_private.campus_sol_joint(uuid,jsonb) to written_student_worker;
