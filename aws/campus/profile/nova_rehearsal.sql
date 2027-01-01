-- Apply once, only to the closed, empty campus overlay. No keys, admissions,
-- spending permissions, model calls or schedules are enabled by this upgrade.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';
lock table private.campus_profile_routes, private.campus_profile_runs,
    private.campus_profile_dispatch, private.campus_profile_budget,
    private.campus_profile_pool, private.campus_spend_month, private.campus_spend_lane,
    private.campus_profile_consent, private.campus_anchors in share row exclusive mode;
do $empty$
begin
    if exists(select from private.campus_profile_routes)
        or exists(select from private.campus_profile_runs)
        or exists(select from private.campus_profile_dispatch)
        or exists(select from private.campus_profile_budget)
        or exists(select from private.campus_profile_pool)
        or exists(select from private.campus_spend_month where enabled)
        or exists(select from private.campus_spend_lane where enabled)
        or exists(select from private.campus_spend_ledger where actual is null)
        or exists(select from private.campus_profile_consent)
        or exists(select from private.campus_anchors)
    then raise exception 'Nova requires a closed empty installation'; end if;
end $empty$;

alter table private.campus_profile_dispatch drop constraint campus_profile_dispatch_pipeline_check,
    add constraint campus_profile_dispatch_pipeline_check check(pipeline='campus-us-nova-pro');
alter table private.campus_profile_runs drop constraint campus_profile_runs_pipeline_check,
    add constraint campus_profile_runs_pipeline_check check(pipeline='campus-us-nova-pro');
alter table private.campus_profile_consent drop constraint campus_profile_consent_policy_check,
    drop constraint campus_profile_consent_anchor_policy_check,
    add constraint campus_profile_consent_policy_check check(policy='campus-profile-nova-us-v1'),
    add constraint campus_profile_consent_anchor_policy_check check(anchor_policy='campus-anchors-nova-us-v1');
alter table private.campus_anchors drop constraint campus_anchors_check,
    add constraint campus_anchors_check check(policy=case when source='photos'
        then 'campus-photo-anchors-nova-us-v1' else 'campus-anchors-nova-us-v1' end);
drop index private.campus_profile_backlog;
create index campus_profile_backlog on private.campus_profile_runs(authorized_until)
    where pipeline='campus-us-nova-pro' and state in ('queued','running');

-- Keep the existing function signatures, owner, ACLs, lease and subject checks.
-- Consent is freshly collected. Do not convert historical jobs or consent rows.
do $upgrade$
declare
    signature text;
    target regprocedure;
    original text;
    changed text;
begin
    foreach signature in array array[
        'api.request_campus_anchor_profile(uuid,jsonb,text[],text)',
        'api.request_campus_profile(uuid,jsonb,text[],text)',
        'api.revoke_campus_profile(uuid)',
        'private.anchor_current(private.campus_anchors)',
        'private.anchor_global_admit()',
        'private.anchor_global_response()',
        'private.anchor_request(text,text,uuid,jsonb,integer)',
        'private.campus_profile_complete_global(uuid,jsonb)',
        'private.campus_profile_eligible_base(private.campus_profile_runs)',
        'private.campus_profile_eligible(private.campus_profile_runs)',
        'private.campus_profile_input_current(private.campus_profile_runs)',
        'private.campus_profile_pool_cutoff()',
        'private.campus_profile_pool_take_global(uuid)',
        'private.campus_profile_pool_take(uuid)',
        'private.spend_profile()',
        'private.written_profile_heartbeat(text)',
        'public.written_profile_pool_dispatch(text,uuid,integer,integer)'
    ] loop
        target:=signature::regprocedure;
        original:=pg_get_functiondef(target);
        changed:=replace(original, 'campus-us-sol61', 'campus-us-nova-pro');
        changed:=replace(changed, 'gpt-6.1-sol', 'us.amazon.nova-pro-v1:0');
        changed:=replace(changed, 'campus-profile-us-v1', 'campus-profile-nova-us-v1');
        changed:=replace(changed, 'campus-anchors-us-v1', 'campus-anchors-nova-us-v1');
        changed:=replace(changed, 'campus-photo-anchors-us-v2', 'campus-photo-anchors-nova-us-v1');
        if signature='api.request_campus_profile(uuid,jsonb,text[],text)' then
            if strpos(original,'reserve:=2+(n+24)/25;')=0 then raise exception 'Unknown photo reservation'; end if;
            changed:=replace(changed,'reserve:=2+(n+24)/25;', 'reserve:=2+(n+19)/20;');
            changed:=replace(changed,'25 photos per Luna call, one global Sol call',
                                      '20 photos per Nova call, one global review');
        end if;
        if changed=original then raise exception 'Unexpected function %',signature; end if;
        execute changed;
        if pg_get_functiondef(target) is distinct from changed then raise exception 'Drift in %',signature; end if;
    end loop;
end $upgrade$;

-- Preserve the receipt and photo/consent predicates, ACL and security_invoker.
do $view$
declare src text:=pg_get_viewdef('private.campus_sticker_reports'::regclass,false);
begin
    if strpos(src,'campus-us-sol61')=0 or strpos(src,'campus-profile-us-v1')=0 then
        raise exception 'Unexpected sticker report view';
    end if;
    execute 'create or replace view private.campus_sticker_reports with (security_invoker=true) as ' ||
        replace(replace(src,'campus-profile-us-v1','campus-profile-nova-us-v1'),
                'campus-us-sol61','campus-us-nova-pro');
end $view$;

-- An administrator opens one expiring window tied to the exact live pool.
-- The client provides a disclosure version, never an owner, duration or quota.
create table private.campus_nova_rehearsal (
    singleton boolean primary key default true check(singleton),
    event_id uuid not null unique references private.campus_profile_pool(event_id) on delete cascade,
    starts timestamptz not null check(isfinite(starts)),
    ends timestamptz not null check(isfinite(ends) and ends>starts and ends<=starts+interval '2 hours'),
    enabled boolean not null default false
);
alter table private.campus_nova_rehearsal enable row level security;
revoke all on private.campus_nova_rehearsal from public, anon, authenticated, service_role;
alter table private.campus_profile_routes add column rehearsal_joined_at timestamptz,
    add column rehearsal_policy text check(rehearsal_policy='campus-nova-rehearsal-95-v1');

create function api.join_campus_rehearsal(p_policy text,p_build integer)
returns jsonb language plpgsql security definer set search_path='' as $join$
declare
    me uuid := auth.uid();
    t timestamptz;
    deadline timestamptz;
    unavailable constant jsonb := '{"state":"unavailable"}';
begin
    if me is null or p_policy is distinct from 'campus-nova-rehearsal-95-v1'
        or p_build is distinct from 95
        or not pg_try_advisory_xact_lock(hashtextextended(me::text,550))
    then return unavailable; end if;
    t:=clock_timestamp();
    select w.ends into deadline from private.campus_nova_rehearsal w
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
        and m.enabled and l.enabled
      for share of w;
    if not found or deadline<=clock_timestamp()+interval '15 minutes' then return unavailable; end if;
    if exists(select from private.campus_profile_routes where user_id=me) then
        if exists(select from private.campus_profile_routes where user_id=me and rehearsal_policy=p_policy
                  and not paused and expires_at=deadline) then return '{"state":"active"}'; end if;
        return unavailable;
    end if;
    if exists(select from private.personality_jobs where user_id=me and completed_at is null)
    then return unavailable; end if;
    insert into private.campus_profile_routes(
        user_id,expires_at,jobs_left,allowed_sources,anchors_enabled,anchor_jobs_left,
        rehearsal_joined_at,rehearsal_policy)
    values(me,deadline,1,array['amazon','apple_calendar','apple_music','apple_podcasts','chatgpt','chewy',
            'crunchyroll','duolingo','google_calendar','music_library','netflix','outlook_calendar',
            'petco','petsmart','photos','prime_video','steam','twitch','youtube'],
            true,18,clock_timestamp(),p_policy);
    return '{"state":"active"}';
end $join$;
revoke all on function api.join_campus_rehearsal(text,integer) from public,anon,authenticated,service_role;
grant execute on function api.join_campus_rehearsal(text,integer) to authenticated;
notify pgrst,'reload schema';
commit;
