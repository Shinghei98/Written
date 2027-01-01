-- After nova_rehearsal_scope.sql. A connector may save multiple independent
-- batches in one tap. Explicitly request their joint review only when all
-- uploads succeeded. Older clients and one-batch taps retain their own scope.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';

alter table private.campus_anchors drop constraint campus_anchors_check,
    add constraint campus_anchors_check check(
        policy=case when source='photos' then 'campus-photo-anchors-nova-us-v1' else 'campus-anchors-nova-us-v1' end
        or (source='apple_music' and policy='campus-anchors-nova-us-music-v1'));

-- A policy, never a caller-provided array, determines the records visible
-- to a source ticket. Neither a previous import nor another connection can
-- expand an existing grant. Keep the primary key and one spend reservation.
create function private.anchor_scope(p_source text,p_policy text) returns text[]
language sql immutable strict security invoker set search_path='' as $$
    select case when p_source='apple_music' and p_policy='campus-anchors-nova-us-music-v1'
        then array[p_source,'music_library'] else array[p_source] end
$$;

create function private.anchor_snapshot(p_owner uuid,p_source text,p_policy text) returns jsonb
language plpgsql stable strict security invoker set search_path='' set timezone='UTC' as $$
declare
    inputs text[]:=private.anchor_scope(p_source,p_policy);
    app text;
    part jsonb;
    connections jsonb:='[]';
    records jsonb:='[]';
begin
    if cardinality(inputs)=1 then return private.anchor_snapshot(p_owner,p_source); end if;
    if not private.nova96_member(p_owner) then return null; end if;
    foreach app in array inputs loop
        part:=private.anchor_snapshot(p_owner,app);
        if part is null then return null; end if;
        connections:=connections||jsonb_build_array(part->'connection');
        records:=records||(part->'records');
    end loop;
    return jsonb_build_object('connections',connections,'records',records,'sources',inputs);
end $$;

revoke all on function private.anchor_scope(text,text),private.anchor_snapshot(uuid,text,text)
    from public,anon,authenticated,service_role,written_profile_worker;

-- Patch only inspected clauses so the original owner checks, photo deadline,
-- rehearsal admissions, queue and spend guards are carried forward unchanged.
do $upgrade$
declare target regprocedure; before_text text; after_text text; src text; changed text;
begin
    for target,before_text,after_text in select * from (values
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$elsif p_policy is distinct from 'campus-anchors-nova-us-v1' then$a$,
         $a$elsif p_policy='campus-anchors-nova-us-music-v1' then
            if p_source<>'apple_music' or not private.nova96_member(me) then return '{"state":"denied"}'; end if;
         elsif p_policy is distinct from 'campus-anchors-nova-us-v1' then$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$perform from public.source_connections where user_id=me and source=p_source for update;
    if not found then return '{"state":"denied"}'; end if;$a$,
         $a$if not (private.anchor_scope(p_source,p_policy)<@r.allowed_sources) then return '{"state":"denied"}'; end if;
    perform from public.source_connections where user_id=me and source=any(private.anchor_scope(p_source,p_policy))
        order by source for update;
    get diagnostics pending = row_count;
    if pending<>cardinality(private.anchor_scope(p_source,p_policy)) then return '{"state":"denied"}'; end if;$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$snap:=private.anchor_snapshot(me,p_source);$a$,
         $a$snap:=private.anchor_snapshot(me,p_source,p_policy);$a$),
        ('private.anchor_current(private.campus_anchors)'::regprocedure,
         $a$a.source=any(r.allowed_sources)$a$,
         $a$private.anchor_scope(a.source,a.policy)<@r.allowed_sources$a$),
        ('private.anchor_current(private.campus_anchors)'::regprocedure,
         $a$private.anchor_snapshot(a.user_id,a.source)$a$,
         $a$private.anchor_snapshot(a.user_id,a.source,a.policy)$a$),
        ('private.campus_profile_pool_take(uuid)'::regprocedure,
         $a$snap:=private.anchor_snapshot(a.user_id,a.source);$a$,
         $a$snap:=private.anchor_snapshot(a.user_id,a.source,a.policy);$a$),
        ('private.campus_profile_pool_take(uuid)'::regprocedure,
         $a$else jsonb_build_object('records',snap->'records') end$a$,
         $a$when snap ? 'sources' then snap-'connections'
              else jsonb_build_object('records',snap->'records') end$a$),
        ('private.campus_profile_pool_take(uuid)'::regprocedure,
         $a$private.anchor_source_corrections(a.user_id,array[a.source])$a$,
         $a$private.anchor_source_corrections(a.user_id,private.anchor_scope(a.source,a.policy))$a$),
        ('private.campus_profile_guard(uuid,text,integer)'::regprocedure,
         $a$private.anchor_source_corrections(a.user_id,array[a.source])$a$,
         $a$private.anchor_source_corrections(a.user_id,private.anchor_scope(a.source,a.policy))$a$),
        ('private.campus_profile_complete(uuid,jsonb)'::regprocedure,
         $a$perform from public.source_connections where (user_id,source)=(a.user_id,a.source) for update;$a$,
         $a$perform from public.source_connections where user_id=a.user_id
            and source=any(private.anchor_scope(a.source,a.policy)) order by source for update;$a$),
        ('private.anchor_disconnect()'::regprocedure,
         $a$delete from private.campus_corrections$a$,
         $a$delete from private.campus_anchors a where a.user_id=old.user_id and a.source<>old.source
            and old.source=any(private.anchor_scope(a.source,a.policy));
    delete from private.campus_corrections$a$),
        ('api.revoke_campus_anchors(text)'::regprocedure,
         $a$and a.source=p_source;$a$,
         $a$and p_source=any(private.anchor_scope(a.source,a.policy));$a$),
        ('api.revoke_campus_anchors(text)'::regprocedure,
         $a$and source=p_source;$a$,
         $a$and p_source=any(private.anchor_scope(source,policy));$a$),
        ('api.answer_campus_anchor(uuid,text,text)'::regprocedure,
         $a$values(a.user_id,a.source,array[a.source],a.run_id$a$,
         $a$values(a.user_id,a.source,private.anchor_scope(a.source,a.policy),a.run_id$a$),
        ('private.anchor_source_corrections(uuid,text[])'::regprocedure,
         $a$and source=any(p_sources)$a$,
         $a$and source=any(p_sources) and scope<@p_sources$a$),
        ('private.anchor_source_corrections(uuid,text[])'::regprocedure,
         $a$'answer','no','proposition',proposition$a$,
         $a$'answer','no','proposition',proposition,'sources',case when cardinality(scope)>1 then scope end$a$),
        ('private.anchor_global_admit()'::regprocedure,
         $a$x.source=any(new.sources)$a$,
         $a$private.anchor_scope(x.source,x.policy)<@new.sources$a$),
        ('private.campus_profile_payload(private.campus_profile_runs)'::regprocedure,
         $a$a.source=any(r.sources)$a$,
         $a$private.anchor_scope(a.source,a.policy)<@r.sources$a$),
        ('private.campus_profile_payload(private.campus_profile_runs)'::regprocedure,
         $a$v.item||jsonb_build_object('source',a.source,'revision',a.revision)$a$,
         $a$v.item||jsonb_strip_nulls(jsonb_build_object('source',a.source,'revision',a.revision,
               'sources',case when cardinality(private.anchor_scope(a.source,a.policy))>1
                              then private.anchor_scope(a.source,a.policy) end))$a$)
    ) v(signature,old_clause,new_clause) loop
        src:=pg_get_functiondef(target);
        changed:=replace(src,before_text,after_text);
        if cardinality(string_to_array(src,before_text))<>2 then raise exception 'Unexpected predecessor %',target; end if;
        execute changed;
        if pg_get_functiondef(target) is distinct from changed then raise exception 'Drift in %',target; end if;
    end loop;
end $upgrade$;
commit;
