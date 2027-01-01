-- After 0551, nova_anchor_batches.sql and anchor_answer_scope.sql. No grant,
-- enrollment, ticket, dispatch or spend is created by installing this overlay.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';

alter table private.campus_anchors drop constraint campus_anchors_check,
    add constraint campus_anchors_check check(
        policy=case when source='photos' then 'campus-photo-anchors-nova-us-v1'
                    when source='chatgpt' then 'campus-personality-anchors-nova-us-v1'
                    else 'campus-anchors-nova-us-v1' end
        or (source='apple_music' and policy='campus-anchors-nova-us-music-v1'));

-- All providers replace one Personality connection. Pin the complete current
-- input, provider, marker and connection to the review revision. Do not load a
-- prior result, the photo manifest, the marker contents or any other source.
create function private.personality_anchor_snapshot(p_owner uuid) returns jsonb
language sql stable strict security invoker set search_path='' set timezone='UTC' as $$
    select jsonb_build_object(
        'connection',to_jsonb(c),'records',jsonb_build_array(to_jsonb(d)-'removed_reason'),
        'personality_policy','campus-personality-anchors-nova-us-v1',
        'personality_import',d.extra->>'import_id',
        'personality_provider',d.extra->>'provider',
        'marker',jsonb_build_array(o.name,o.version::text,o.metadata->>'size'))
    from public.source_connections c
    join public.summary_distilled_records d using(user_id,source)
    join storage.objects o on o.owner_id=p_owner::text and o.bucket_id='library-photos'
        and o.name=private.import_storage_root(p_owner)||'/internal-import.json'
    where c.user_id=p_owner and c.source='chatgpt' and private.nova96_member(p_owner)
        and d.data_type='personality_v4' and d.item_id='current' and d.removed_at is null
        and d.extra->>'provider' is not null and nullif(btrim(d.detail),'') is not null
        and nullif(o.version::text,'') is not null and o.metadata->>'size' ~ '^[1-9][0-9]*$'
        and not exists(select from storage.objects where bucket_id='library-photos'
            and name=private.import_storage_root(p_owner)||'/recall-consent.json')
        and exists(select from private.active_personality_reply(p_owner,
            case when d.extra->>'import_id' ~ '^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'
                then (d.extra->>'import_id')::uuid end) reply where reply.fingerprint is null)
$$;
revoke all on function private.personality_anchor_snapshot(uuid)
    from public,anon,authenticated,service_role,written_profile_worker;

-- Reuse the independently guarded two-call lane. Require an explicit import
-- and provider under the new policy. Neither the old generic request nor a
-- restored profile can start it. Discard the selectors after matching them
-- under the source lock so they can never become photo selections.
do $upgrade$
declare target regprocedure; before_text text; after_text text; src text; changed text;
begin
    for target,before_text,after_text in select * from (values
        ('private.anchor_snapshot(uuid,text,text)'::regprocedure,
         $a$if cardinality(inputs)=1 then$a$,
         $a$if p_source='chatgpt' then
            if p_policy<>'campus-personality-anchors-nova-us-v1' then return null; end if;
            return private.personality_anchor_snapshot(p_owner);
         end if;
         if cardinality(inputs)=1 then$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$p_source in ('chatgpt','user')$a$,
         $a$p_source='user'$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$elsif p_policy='campus-anchors-nova-us-music-v1' then$a$,
         $a$elsif p_source='chatgpt' then
            if p_policy is distinct from 'campus-personality-anchors-nova-us-v1'
               or p_selection is null or p_sample->>'provider' is null or p_remaining_ms is not null
               or not private.nova96_member(me) then return '{"state":"denied"}'; end if;
         elsif p_policy='campus-anchors-nova-us-music-v1' then$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$snap:=private.anchor_snapshot(me,p_source,p_policy);$a$,
         $a$snap:=private.anchor_snapshot(me,p_source,p_policy);
         if p_source='chatgpt' then
            if snap->>'personality_import' is distinct from p_selection::text
               or snap->>'personality_provider' is distinct from p_sample->>'provider'
            then return '{"state":"denied"}'; end if;
            p_selection:=null;
            p_sample:=null;
         end if;$a$),
        ('private.campus_profile_pool_take(uuid)'::regprocedure,
         $a$when snap ? 'sources' then$a$,
         $a$when a.source='chatgpt' then snap-'connection'-'marker'
            when snap ? 'sources' then$a$)
    ) v(signature,old_clause,new_clause) loop
        src:=pg_get_functiondef(target);
        if cardinality(string_to_array(src,before_text))<>2 then raise exception 'Unexpected predecessor %',target; end if;
        changed:=replace(src,before_text,after_text);
        execute changed;
        if pg_get_functiondef(target) is distinct from changed then raise exception 'Drift in %',target; end if;
    end loop;
end $upgrade$;

-- Status and stop also bind the import so a stale client cannot display or
-- stop a later reply. Answers already require the exact server-side run id.
create function api.campus_personality_anchors(p_action text,p_import_id uuid,p_provider text,p_policy text)
returns jsonb language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); snap jsonb;
begin
    if me is null or p_import_id is null or p_provider is null
       or p_policy is distinct from 'campus-personality-anchors-nova-us-v1'
    then return '{"state":"denied"}'; end if;
    if p_action='request' then
        return private.anchor_request('chatgpt',p_policy,p_import_id,jsonb_build_object('provider',p_provider),null);
    end if;
    perform from private.campus_profile_routes where user_id=me for update;
    if not found then return '{"state":"denied"}'; end if;
    perform from public.source_connections where user_id=me and source='chatgpt' for update;
    snap:=private.personality_anchor_snapshot(me);
    if snap->>'personality_import' is distinct from p_import_id::text
       or snap->>'personality_provider' is distinct from p_provider
    then return '{"state":"denied"}'; end if;
    if p_action='status' then return api.campus_anchors_status('chatgpt'); end if;
    if p_action='stop' then return api.revoke_campus_anchors('chatgpt'); end if;
    return '{"state":"denied"}';
end $$;
revoke all on function api.campus_personality_anchors(text,uuid,text,text)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function api.campus_personality_anchors(text,uuid,text,text) to authenticated;
notify pgrst, 'reload schema';
commit;
