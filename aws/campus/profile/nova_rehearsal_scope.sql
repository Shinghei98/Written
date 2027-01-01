-- After nova_rehearsal.sql. No enrollment, data rewrite, permission to spend
-- or dispatch. Only an authenticated build-96 opt-in can expand an existing
-- route. Job and monetary reservations remain independent of that decision.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';
alter table private.campus_profile_routes
    drop constraint campus_profile_routes_rehearsal_policy_check,
    add column rehearsal_96_joined_at timestamptz,
    add constraint campus_profile_routes_rehearsal_policy_check check (coalesce(
        (rehearsal_policy is null and rehearsal_96_joined_at is null)
        or (rehearsal_policy='campus-nova-rehearsal-95-v1' and rehearsal_96_joined_at is null)
        or (rehearsal_policy='campus-nova-rehearsal-96-v1' and rehearsal_joined_at is not null
            and rehearsal_96_joined_at is not null and rehearsal_96_joined_at>=rehearsal_joined_at),false));

create function private.nova96_sources() returns text[]
language sql immutable security invoker set search_path='' as $$
    select array['amazon','apple_calendar','apple_music','apple_podcasts','chatgpt','chewy',
        'crunchyroll','duolingo','google_calendar','health','location','music_library','netflix',
        'outlook_calendar','petco','petsmart','photos','prime_video','steam','twitch','twitter','youtube']
$$;

create function private.nova96_member(p_owner uuid) returns boolean
language sql stable strict security invoker set search_path='' as $$
    select exists(select from private.campus_profile_routes where user_id=p_owner
        and rehearsal_policy='campus-nova-rehearsal-96-v1' and rehearsal_96_joined_at is not null)
$$;

-- Opting in while an earlier deck is queued or running cannot change its
-- interpretation. Both the worker input and completion use the original grant.
create function private.nova96_anchor_grant(a private.campus_anchors) returns boolean
language sql stable security invoker set search_path='' as $$
    select exists(select from private.campus_profile_routes r where r.user_id=a.user_id
        and r.rehearsal_policy='campus-nova-rehearsal-96-v1' and r.rehearsal_96_joined_at<=a.granted_at)
$$;

-- The original RPC remains intact in the private schema, including its 95
-- disclosure, timing, budget and owner checks. It cannot upgrade an account.
alter function api.join_campus_rehearsal(text,integer) set schema private;
alter function private.join_campus_rehearsal(text,integer) rename to join_campus_rehearsal_95;
revoke all on function private.join_campus_rehearsal_95(text,integer)
    from public,anon,authenticated,service_role,written_profile_worker;

-- Reuse for a read-only compatibility probe and an explicitly locked join.
-- No reported build or client source list can override the server route.
create function private.nova96_access(me uuid)
returns table(decision text,deadline timestamptz)
language plpgsql stable strict security invoker set search_path='' as $$
declare t timestamptz:=clock_timestamp(); opened timestamptz; a private.campus_profile_routes;
begin
    select w.starts,w.ends into opened,deadline from private.campus_nova_rehearsal w
        join private.campus_profile_pool e on e.event_id=w.event_id
        join private.campus_profile_budget b on b.singleton
        join private.campus_profile_dispatch d on d.singleton
        join private.campus_spend_month m on m.month_start=private.spend_month()
        join private.campus_spend_lane l on l.month_start=m.month_start and l.lane='profile'
      where w.enabled and t>=w.starts and w.ends>t+interval '15 minutes'
        and not e.paused and e.opens_at<=w.starts and e.closes_at>=w.ends
        and e.last_ready between greatest(t-interval '3 minutes',e.prewarm_at) and t
        and d.pipeline='campus-us-nova-pro' and d.enabled_until>=w.ends and d.remaining>0
        and d.last_tick between t-interval '3 minutes' and t
        and b.opens_at<=w.starts and b.closes_at>=w.ends and b.jobs_left>0 and b.calls_left>=3
        and m.enabled and l.enabled;
    if not found then return; end if;
    select * into a from private.campus_profile_routes where user_id=me;
    if found then
        -- Never adopt an administrator's route, widen a manually narrowed
        -- allowlist or reactivate a closed, paused or previous event.
        if a.paused or not a.anchors_enabled or a.expires_at<>deadline
           or a.rehearsal_joined_at is null or a.rehearsal_joined_at not between opened and t
        then return; end if;
        if a.rehearsal_policy='campus-nova-rehearsal-96-v1'
           and a.allowed_sources=private.nova96_sources() and a.rehearsal_96_joined_at between opened and t
        then decision:='active'; return next; return; end if;
        if a.rehearsal_policy is distinct from 'campus-nova-rehearsal-95-v1'
           or a.allowed_sources<>array(select s from unnest(private.nova96_sources()) t(s)
                                      where s not in ('health','location','twitter'))
        then return; end if;
    end if;
    if exists(select from private.personality_jobs where user_id=me and completed_at is null)
    then return; end if;
    decision:='needs_consent';
    return next;
end $$;

create function api.join_campus_rehearsal(p_policy text,p_build integer)
returns jsonb language plpgsql security definer set search_path='' as $$
declare
    me uuid:=auth.uid();
    t timestamptz;
    access record;
    unavailable constant jsonb:='{"state":"unavailable"}';
begin
    if p_build=95 then return private.join_campus_rehearsal_95(p_policy,p_build); end if;
    if me is null or p_policy is distinct from 'campus-nova-rehearsal-96-v1'
        or p_build is distinct from 96
        or not pg_try_advisory_xact_lock(hashtextextended(me::text,550))
    then return unavailable; end if;
    perform from private.campus_nova_rehearsal where singleton for share;
    perform from private.campus_profile_routes where user_id=me for update;
    select * into access from private.nova96_access(me);
    t:=clock_timestamp();
    if not found or access.deadline<=t+interval '15 minutes' then return unavailable; end if;
    if access.decision='active' then return '{"state":"active"}'; end if;
    if access.decision is distinct from 'needs_consent' then return unavailable; end if;
    -- Preserve the original timestamp and every remaining allowance on upgrade.
    update private.campus_profile_routes
       set allowed_sources=private.nova96_sources(),rehearsal_policy=p_policy,rehearsal_96_joined_at=t
     where user_id=me and rehearsal_policy='campus-nova-rehearsal-95-v1' and expires_at=access.deadline;
    if not found then
        insert into private.campus_profile_routes(
            user_id,expires_at,jobs_left,allowed_sources,anchors_enabled,anchor_jobs_left,
            rehearsal_joined_at,rehearsal_96_joined_at,rehearsal_policy)
        values(me,access.deadline,1,private.nova96_sources(),true,18,t,t,p_policy)
        on conflict (user_id) do nothing;
        if not found then return unavailable; end if;
    end if;
    return '{"state":"active"}';
end $$;

-- Same owner, current archive version, completed capture and compliance gate
-- as the global exporter. Never substitute X summary rows or stale pages.
create function private.nova96_x_current(me uuid) returns boolean
language sql stable strict security invoker set search_path='' as $$
    select exists(select from public.source_connections c
        join public.x_replay_archives a using(user_id)
        where c.user_id=me and c.source='twitter' and a.report is not null
          and private.profile_test_eligible(me)
          and a.captured_at=c.last_distilled_at
          and exists(select from private.x_replay_config where id and enabled and compliance_url is not null)
          and (c.record_count=0 or exists(select from public.x_replay_archive_pages p
               where (p.user_id,p.run_id)=(a.user_id,a.run_id))))
$$;

create function private.nova96_x_issue(me uuid) returns text
language sql stable strict security invoker set search_path='' as $$
    select case
        when not private.nova96_member(me)
          or not exists(select from public.source_connections where user_id=me and source='twitter')
          then null
        when private.profile_test_eligible(me) is not true
          or not exists(select from private.x_replay_config where id and enabled and compliance_url is not null)
          then 'x_unavailable'
        when not private.nova96_x_current(me) then 'x_refresh_required'
    end
$$;

create function api.campus_rehearsal_status(p_policy text,p_build integer) returns jsonb
language sql stable security definer set search_path='' as $$
    with access as (
        select coalesce((select decision from private.nova96_access(auth.uid())
            where p_policy='campus-nova-rehearsal-96-v1' and p_build=96),'unavailable') as state
    )
    select jsonb_strip_nulls(jsonb_build_object('state',state,
        'x_state',case when state='active' then private.nova96_x_issue(auth.uid()) end)) from access
$$;

-- Bind the new lanes to the same per-connection revision check. Changes to
-- X compliance, page contents and chosen Health/Location records invalidate
-- the ticket before pickup, submission, publication and answer.
alter function private.anchor_snapshot(uuid,text) rename to anchor_snapshot_95;
create function private.anchor_snapshot(p_owner uuid,p_source text) returns jsonb
language plpgsql stable strict security invoker set search_path='' set timezone='UTC' as $$
declare packet jsonb;
begin
    if p_source not in ('health','location','twitter') then
        return private.anchor_snapshot_95(p_owner,p_source);
    end if;
    if not private.nova96_member(p_owner) then return null; end if;
    select jsonb_build_object('connection',to_jsonb(c),'records',coalesce((
                select jsonb_agg(to_jsonb(d)-'removed_reason' order by d.data_type,d.item_id)
                  from public.summary_distilled_records d
                 where (d.user_id,d.source)=(p_owner,p_source) and d.removed_at is null and (
                   (p_source='health' and d.data_type in ('workout','activity_day','activity_hour','age'))
                   or (p_source='location' and d.data_type='place'))),'[]'))
      into packet from public.source_connections c where (c.user_id,c.source)=(p_owner,p_source);
    if p_source='twitter' then
        if not private.nova96_x_current(p_owner) then return null; end if;
        packet:=packet||jsonb_build_object(
            'record_count',packet#>'{connection,record_count}',
            'last_distilled_at',packet#>'{connection,last_distilled_at}',
            'pages',coalesce((select jsonb_agg(jsonb_build_object('user_id',x.user_id,'run_id',x.run_id,
               'captured_at',a.captured_at,'endpoint',x.endpoint,'items',coalesce(x.raw_body::jsonb->'data','[]'))
               order by x.endpoint,x.page_number)
            from public.x_replay_archive_pages x join public.x_replay_archives a using(user_id,run_id)
            join public.source_connections c on c.user_id=a.user_id and c.source='twitter'
            where x.user_id=p_owner and a.report is not null and a.captured_at=c.last_distilled_at),'[]'));
    end if;
    return packet;
end $$;

revoke all on function private.nova96_sources(),private.nova96_member(uuid),private.nova96_access(uuid),
    private.nova96_anchor_grant(private.campus_anchors),
    private.nova96_x_current(uuid),private.nova96_x_issue(uuid),
    private.anchor_snapshot(uuid,text),private.anchor_snapshot_95(uuid,text),
    api.campus_rehearsal_status(text,integer),api.join_campus_rehearsal(text,integer)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function api.campus_rehearsal_status(text,integer),api.join_campus_rehearsal(text,integer)
    to authenticated;

-- Only explicit 96 grants change. Keep the existing exact global source
-- equality, nonce, photo cutoff, spending, receipts, withdrawal and lease
-- guards. Fail the upgrade if any expected predecessor clause is absent.
do $upgrade$
declare
    target regprocedure; before_text text; after_text text;
    src text; changed text;
begin
    for target,before_text,after_text in select * from (values
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$p_source in ('twitter','chatgpt','user','health','location')$a$,
         $a$p_source in ('chatgpt','user')$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$snap:=private.anchor_snapshot(me,p_source);$a$,
         $a$if p_source in ('health','location','twitter') and not private.nova96_member(me)
             then return '{"state":"denied"}'; end if;
         snap:=private.anchor_snapshot(me,p_source);
         if snap is null then return jsonb_build_object('state',coalesce(
              case when p_source='twitter' then private.nova96_x_issue(me) end,'unavailable')); end if;$a$),
        ('private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
         $a$if snap->'records'='[]'::jsonb then$a$,
         $a$if snap->'records'='[]'::jsonb and coalesce(snap->'pages','[]')='[]'::jsonb then$a$),
        ('private.campus_profile_pool_take(uuid)'::regprocedure,
         $a$else jsonb_build_object('records',snap->'records') end);$a$,
         $a$when a.source in ('health','location','twitter') then snap-'connection'
             else jsonb_build_object('records',snap->'records') end ||
            case when private.nova96_anchor_grant(a)
              then jsonb_build_object('rehearsal_policy','campus-nova-rehearsal-96-v1')
              else '{}'::jsonb end);$a$),
        -- The first guarded call may have timed out or abstained. A local
        -- evidence question can finish that ticket without a synthetic second
        -- send. Keep the full reservation, expiry and normal card validation.
        ('private.campus_profile_complete(uuid,jsonb)'::regprocedure,
         $a$or decision is null or (decision<>'null'::jsonb and a.calls<>2)$a$,
         $a$or decision is null or (case when p_result ? 'fallback' then
               p_result->'fallback' is distinct from 'true'::jsonb
               or a.calls not between 1 and 2 or not private.nova96_anchor_grant(a)
               or p_result-array['fallback','questions','tree']<>'{}'::jsonb
               or p_result#>'{questions,1}' is not null
               or jsonb_typeof(p_result#>'{questions,0,proposition}') is distinct from 'string'
               or coalesce(p_result#>>'{questions,0,id}','') !~ '^Q[a-f0-9]{24}$'
               or decision is distinct from jsonb_build_object(
                    'id',p_result#>'{questions,0,id}','yes',null,'no',null,'skip',null)
            else decision<>'null'::jsonb and a.calls<>2 end)$a$),
        ('private.campus_profile_payload(private.campus_profile_runs)'::regprocedure,
         'select private.campus_profile_payload_base(r) ||',
         $a$select private.campus_profile_payload_base(r) ||
            case when private.nova96_member(r.user_id)
              then jsonb_build_object('rehearsal_policy','campus-nova-rehearsal-96-v1')
              else '{}'::jsonb end ||$a$),
        ('api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure,
         $a$if route.jobs_left=0 or not exists($a$,
         $a$if 'twitter'=any(inputs) then
             state:=private.nova96_x_issue(me);
             if state is not null then return next; return; end if;
             state:='unavailable';
         end if;
         if route.jobs_left=0 or not exists($a$),
        ('api.campus_profile_status(uuid)'::regprocedure,
         $a$when c.user_id is null then 'absent'$a$,
         $a$when c.user_id is null then coalesce(private.nova96_x_issue(u.uid),'absent')$a$),
        ('api.campus_anchors_status(text)'::regprocedure,
         $a$if not found then return '{"state":"unavailable"}'; end if;$a$,
         $a$if not found then return jsonb_build_object('state',coalesce(
              case when p_source='twitter' then private.nova96_x_issue(auth.uid()) end,'unavailable')); end if;$a$),
        ('api.campus_anchors_status(text)'::regprocedure,
         $a$if a.state='revoked' then return '{"state":"revoked"}'; end if;$a$,
         $a$if a.state='revoked' then return '{"state":"revoked"}'; end if;
         if p_source='twitter' then
             k:=private.nova96_x_issue(auth.uid());
             if k is not null then return jsonb_build_object('state',k); end if;
         end if;$a$),
        ('private.campus_profile_input_current(private.campus_profile_runs)'::regprocedure,
         $a$and private.personality_card_selection()='written-cards-15'$a$,
         $a$and private.personality_card_selection()='written-cards-15'
           and (not ('twitter'=any(r.sources)) or not private.nova96_member(r.user_id)
                or private.nova96_x_current(r.user_id))$a$)
    ) v(signature,old_clause,new_clause) loop
        src:=pg_get_functiondef(target);
        changed:=replace(src,before_text,after_text);
        if changed=src or length(src)-length(replace(src,before_text,''))<>length(before_text)
        then raise exception 'Unexpected predecessor %',target; end if;
        execute changed;
        if pg_get_functiondef(target) is distinct from changed then raise exception 'Drift in %',target; end if;
    end loop;
end $upgrade$;
notify pgrst,'reload schema';
commit;
