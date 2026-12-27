-- Application cutover. Install once, AFTER profile/catalogue/archive/dispatch.
-- No route, credential, budget, worker or provider is enabled by installation.
-- Existing installations need a separate review of upgrade_admission.py
-- for request_campus_profile and revoke_campus_profile after the 7e checks.
-- Never rerun this installer against the closed pilot.
begin;
set local lock_timeout='3s';
do $$ begin
    if exists(select from private.campus_profile_runs) then
        raise exception 'Drain isolated profile workers before switching admission';
    end if;
end $$;

-- Hard, non-refunding launch and provider-call reservations for one window.
-- The operator chooses the actual ceilings. Never accept a model or budget from iOS.
create table private.campus_profile_budget (
    singleton boolean primary key default true check(singleton),
    opens_at timestamptz not null default now(),
    closes_at timestamptz not null,
    jobs_left integer not null check(jobs_left between 0 and 10000),
    calls_left integer not null check(calls_left between 0 and 4020000),
    max_photos integer not null check(max_photos between 0 and 10000),
    max_bytes bigint not null check(max_bytes between 1 and 4294967296),
    -- Use a slower measured cadence for long imports. The rule ticks once per minute.
    seconds_per_start integer not null default 60 check(seconds_per_start between 60 and 5400),
    check(closes_at>opens_at and closes_at<=opens_at+interval '31 days')
);
create index campus_profile_backlog on private.campus_profile_runs(authorized_until)
    where pipeline='campus-us-sol61' and state in ('queued','running');
-- Route ownership persists across withdrawal and expiry. Never return a held
-- identity to the desktop merely because its ticket or consent is no longer live.
create table private.campus_profile_routes (
    user_id uuid primary key references auth.users(id) on delete cascade,
    expires_at timestamptz not null,
    paused boolean not null default false,
    jobs_left integer not null check(jobs_left between 0 and 100),
    allowed_sources text[] not null check ('chatgpt'=any(allowed_sources)
        and array_position(allowed_sources,null) is null and allowed_sources <@ array[
        'amazon','apple_calendar','apple_music','apple_podcasts','chatgpt','chewy',
        'crunchyroll','duolingo','google_calendar','health','location','music_library',
        'netflix','outlook_calendar','petco','petsmart','photos','prime_video','steam',
        'twitch','twitter','youtube']::text[])
);
create table private.campus_profile_consent (
    user_id uuid not null references private.campus_profile_routes(user_id) on delete cascade,
    import_id uuid not null,
    policy text not null check(policy='campus-profile-us-v1'),
    sources text[] not null,
    revision text,
    granted_at timestamptz,
    valid_until timestamptz,
    revoked_at timestamptz,
    reserved_calls integer not null check(reserved_calls between 0 and 402),
    submitted integer not null default 0 check(submitted between 0 and reserved_calls),
    attempts integer not null default 0 check(attempts between 0 and 3),
    primary key(user_id,import_id),
    check(revoked_at is not null or
        (granted_at is not null and valid_until is not null and revision is not null and reserved_calls>0))
);
alter table private.campus_profile_budget enable row level security;
alter table private.campus_profile_routes enable row level security;
alter table private.campus_profile_consent enable row level security;
revoke all on private.campus_profile_routes,private.campus_profile_consent,private.campus_profile_budget
    from public,anon,authenticated,service_role,written_profile_worker;

create function private.campus_route_fence() returns trigger
language plpgsql security definer set search_path='' as $$
declare who uuid := case when tg_op='DELETE' then old.user_id else new.user_id end;
begin
    if tg_op='UPDATE' and new.user_id<>old.user_id then raise exception 'immutable-route'; end if;
    if not pg_try_advisory_xact_lock(hashtextextended(who::text,550)) then
        raise exception 'profile-route-busy' using errcode='55P03';
    end if;
    if tg_op='DELETE' then return old; end if;
    return new;
end $$;
create trigger campus_route_fence before insert or update or delete on private.campus_profile_routes
    for each row execute function private.campus_route_fence();

-- Keep the original job, lease, source and provenance guards. Add consent
-- checks to take, heartbeat, reads, each provider submission and publication.
alter function private.campus_profile_eligible(private.campus_profile_runs) rename to campus_profile_input_current;
create function private.campus_profile_eligible(r private.campus_profile_runs) returns boolean
language sql stable security invoker set search_path='' as $$
    select r.pipeline='campus-us-sol61' and private.campus_profile_input_current(r)
       and exists (
          select from private.campus_profile_routes a
          join private.campus_profile_consent c using(user_id)
          join private.campus_profile_budget b on b.singleton
          join private.campus_profile_dispatch d on d.singleton
          where (c.user_id,c.import_id,c.revision,c.sources,c.reserved_calls)=
                (r.user_id,r.import_id,r.revision,r.sources,r.call_limit)
            and c.policy='campus-profile-us-v1' and c.revoked_at is null
            and c.valid_until>clock_timestamp() and not a.paused
            and a.expires_at>clock_timestamp() and c.sources<@a.allowed_sources
            and b.opens_at<=clock_timestamp() and b.closes_at>clock_timestamp()
            and d.pipeline=r.pipeline and d.enabled_until>clock_timestamp())
$$;

-- Do not replay any call that may have reached a provider. A worker crash
-- or transient archive failure before the first send has at most three starts.
create function private.campus_profile_account_attempt() returns trigger
language plpgsql security definer set search_path='' as $$
declare starts integer;
begin
    if new.state='running' and old.state='queued' then
        update private.campus_profile_consent set attempts=attempts+1
        where (user_id,import_id,revision)=(new.user_id,new.import_id,new.revision)
          and attempts<3 and revoked_at is null and submitted=0 and valid_until>clock_timestamp();
        if not found then raise exception 'profile-admission-lost'; end if;
    elsif new.calls>old.calls then
        update private.campus_profile_consent set submitted=submitted+1
        where (user_id,import_id,revision)=(new.user_id,new.import_id,new.revision)
          and submitted=old.calls and submitted<reserved_calls and new.calls=old.calls+1
          and revoked_at is null and valid_until>clock_timestamp();
        if not found then raise exception 'profile-reservation-lost'; end if;
    elsif old.state='running' and new.state in ('queued','held') then
        select attempts into starts from private.campus_profile_consent
        where (user_id,import_id)=(new.user_id,new.import_id);
        if starts<3 and new.calls=0 and private.campus_profile_eligible(new) then
            new.state:='queued';
            new.pinned:=null;
        else
            new.state:='held';
        end if;
    end if;
    return new;
end $$;
create trigger campus_profile_account_attempt before update on private.campus_profile_runs
    for each row execute function private.campus_profile_account_attempt();

create function api.campus_profile_status(p_import_id uuid) returns table(state text)
language sql stable security definer set search_path='' as $$
    select case
        when p_import_id is null or a.user_id is null then 'denied'
        when c.revoked_at is not null then 'revoked'
        -- Completion is a statement about the current reviewable receipt.
        -- A superseded record cannot re-open an old deck or be re-submitted.
        when r.state='complete' then case when exists(
            select from private.personality_question_scope(r.user_id,r.import_id) s
            join private.personality_claim_reports report
              on (report.user_id,report.import_id,report.revision,report.prediction_sha256)=
                 (r.user_id,r.import_id,s.input_revision,s.fingerprint)
            where (s.input_revision,s.fingerprint)=(r.revision,r.receipt)
              and report.selection_version=private.personality_card_selection()
        ) then 'complete' else 'held' end
        when a.paused then 'denied'
        when a.expires_at<=clock_timestamp() or c.valid_until<=clock_timestamp() then 'expired'
        when c.user_id is null then 'absent'
        when r.user_id is null or r.state='held' or not private.campus_profile_eligible(r) then 'held'
        else r.state end
    from (select auth.uid() as uid) u
    left join private.campus_profile_routes a on a.user_id=u.uid
    left join private.campus_profile_consent c on c.user_id=u.uid and c.import_id=p_import_id
    left join private.campus_profile_runs r on (r.user_id,r.import_id,r.revision)=(c.user_id,c.import_id,c.revision)
$$;

-- 0544's reply helper checks eligibility without hashing the whole library.
-- Enqueue still computes the authoritative revision after the photo cutoff.
create function api.request_campus_profile(p_import_id uuid,p_photo_manifest jsonb,p_sources text[],p_policy text)
returns table(state text)
language plpgsql security definer set search_path='' as $$
declare
    me uuid := auth.uid();
    route private.campus_profile_routes;
    budget private.campus_profile_budget;
    dispatcher private.campus_profile_dispatch;
    job private.personality_jobs;
    prior private.campus_profile_consent;
    inputs text[];
    n integer;
    bytes bigint;
    reserve integer;
    deadline timestamptz;
    as_of timestamptz;
    waiting integer;
    outstanding integer;
begin
    state:='denied';
    if me is null or p_import_id is null or p_import_id='00000000-0000-0000-0000-000000000000'
       or p_policy is distinct from 'campus-profile-us-v1' or p_sources is null
       or cardinality(p_sources) not between 1 and 22 or array_ndims(p_sources)<>1
       or array_position(p_sources,null) is not null then return next; return; end if;
    select * into route from private.campus_profile_routes where user_id=me for update;
    if not found or route.paused or not p_sources<@route.allowed_sources then return next; return; end if;
    select array_agg(s order by s) into inputs from unnest(p_sources) t(s);
    select * into prior from private.campus_profile_consent where user_id=me and import_id=p_import_id;
    if found then
        if prior.revoked_at is not null or prior.sources=inputs then
            return query select s.state from api.campus_profile_status(p_import_id) s;
        else return next;
        end if;
        return;
    end if;
    if route.expires_at<=clock_timestamp() then state:='expired'; return next; return; end if;
    -- Serialize with 0544 on the same chatgpt connection. A cutoff frozen
    -- outside this grant could contain photos the owner no longer selected.
    -- Only an existing grant (handled above) can reuse its own snapshot.
    perform from public.source_connections where user_id=me and source<>'user' order by source for update;
    if inputs is distinct from (select array_agg(source::text order by source::text)
        from public.source_connections where user_id=me and source<>'user')
       or not 'chatgpt'=any(inputs)
       or ('photos'=any(inputs) and exists(select from private.personality_photo_inputs i
               where (i.user_id,i.import_id)=(me,p_import_id)))
       or not exists(select from private.active_personality_reply(me,p_import_id))
       or exists(select from storage.objects where bucket_id='library-photos'
           and name=private.import_storage_root(me)||'/recall-consent.json')
       or exists(select from private.campus_profile_runs r where r.user_id=me and r.state in ('queued','running')
           and private.campus_profile_eligible(r)) then return next; return; end if;
    state:='unavailable';
    -- When the backlog is already full, avoid building snapshots just to
    -- discard them. This unlocked read can only refuse. Recheck every limit
    -- at the locked reservation below, including any newly arrived work.
    as_of:=clock_timestamp();
    if route.jobs_left=0 or not exists(
        select from private.campus_profile_dispatch d
        join private.campus_profile_budget b using(singleton)
        where d.singleton and d.pipeline='campus-us-sol61' and d.enabled_until>as_of
          and d.last_tick>as_of-interval '3 minutes' and d.remaining>0
          and b.opens_at<=as_of and b.closes_at>as_of and b.jobs_left>0
          and (select count(*) filter(where r.calls=0)<d.remaining
                   and as_of+make_interval(secs=>(count(*)+2)*b.seconds_per_start)
                       <=least(route.expires_at,b.closes_at,d.enabled_until,as_of+interval '2 hours')
                 from private.campus_profile_runs r
                where r.pipeline='campus-us-sol61' and r.state in ('queued','running')
                  and r.authorized_until>as_of)
    ) then return next; return; end if;
    -- Superseding an existing job can delete even a stale running row via
    -- campus_profile_reset. Take dispatch first in that case, as lease
    -- recovery does. New owners can prepare their private cutoff in parallel:
    -- the route and source locks exclude same-owner enqueues, and no job or
    -- run is visible to a worker until this transaction commits.
    if exists(select from private.personality_jobs where user_id=me) then
        perform from private.campus_profile_dispatch where singleton for update;
        if not found then return next; return; end if;
    end if;
    -- Use the same snapshot as the normal phone. A refused reservation rolls
    -- back the cutoff, supersession and job together with the consent record.
    if api.request_personality_analysis(p_import_id,p_photo_manifest) is not true then
        raise sqlstate 'P0551';
    end if;
    select * into strict job from private.personality_jobs where user_id=me for update;
    if job.import_id<>p_import_id or job.completed_at is not null then raise sqlstate 'P0550'; end if;
    -- A matching legacy job can exist without the frozen 0544 photo cutoff.
    -- Reject that handoff before charging or authorizing any worker reads.
    if ('photos'=any(inputs)) is distinct from exists(
        select from private.personality_photo_inputs i
        where (i.user_id,i.import_id)=(job.user_id,job.import_id)
    ) then raise sqlstate 'P0551'; end if;
    select count(*),coalesce(sum((o.metadata->>'size')::bigint),0)
      into n,bytes from private.personality_photo_items i
      join storage.objects o on o.name=i.object_name and o.bucket_id='library-photos'
         and o.version=i.version and o.owner_id=me::text
         and case when o.metadata->>'size' ~ '^[1-9][0-9]{0,6}$'
                  then (o.metadata->>'size')::bigint<=5242880 else false end
     where i.user_id=me;
    if n<>(select count(*) from private.personality_photo_items where user_id=me)
       then raise sqlstate 'P0550'; end if;
    -- At most 25 photos per Luna call, one global Sol call and one city check.
    reserve:=2+(n+24)/25;
    -- No early returns after snapshot creation. A refusal has to undo the
    -- entire cutoff and job. Lock in dispatch then budget order and sample the
    -- clock after any wait. Count the backlog while launch debits are fenced.
    select * into dispatcher from private.campus_profile_dispatch where singleton for update;
    if not found then raise sqlstate 'P0550'; end if;
    select * into budget from private.campus_profile_budget where singleton for update;
    if not found then raise sqlstate 'P0550'; end if;
    as_of:=clock_timestamp();
    deadline:=least(route.expires_at,budget.closes_at,dispatcher.enabled_until,as_of+interval '2 hours');
    if dispatcher.pipeline<>'campus-us-sol61' or dispatcher.remaining=0
       or dispatcher.last_tick is null or dispatcher.last_tick<=as_of-interval '3 minutes'
       or budget.opens_at>as_of or budget.jobs_left=0 or budget.calls_left<reserve
       or n>budget.max_photos or bytes>budget.max_bytes
       then raise sqlstate 'P0550'; end if;
    -- Keep a signal for each queued import and each live pre-send attempt
    -- that could be requeued. Charge all active jobs against predicted time
    -- and leave one interval after the last start for work to finish.
    select count(*) filter(where r.calls=0),count(*) into waiting,outstanding
      from private.campus_profile_runs r
     where r.pipeline='campus-us-sol61' and r.state in ('queued','running')
       and r.authorized_until>as_of;
    if waiting>=dispatcher.remaining
       or as_of+make_interval(secs=>(outstanding+2)*budget.seconds_per_start)>deadline
       or deadline<=clock_timestamp()
       then raise sqlstate 'P0550'; end if;
    update private.campus_profile_routes set jobs_left=jobs_left-1 where user_id=me;
    update private.campus_profile_budget set calls_left=calls_left-reserve,jobs_left=jobs_left-1 where singleton;
    insert into private.campus_profile_consent(user_id,import_id,policy,sources,revision,granted_at,valid_until,reserved_calls)
        values(me,p_import_id,p_policy,inputs,job.revision,clock_timestamp(),deadline,reserve);
    insert into private.campus_profile_runs(user_id,import_id,revision,sources,authorized_until,call_limit,pipeline)
        values(me,p_import_id,job.revision,inputs,deadline,reserve,'campus-us-sol61');
    state:='queued'; return next;
exception when sqlstate 'P0550' or lock_not_available then
    state:='unavailable'; return next;
when sqlstate 'P0551' then
    state:='denied'; return next;
end $$;

create function api.revoke_campus_profile(p_import_id uuid) returns table(state text)
language plpgsql security definer set search_path='' as $$
declare me uuid := auth.uid();
begin
    state:='denied';
    perform from private.campus_profile_routes where user_id=me for update;
    if not found or p_import_id is null then return next; return; end if;
    perform from private.campus_profile_runs where user_id=me and import_id=p_import_id for update;
    if exists(select from private.campus_profile_runs r where r.user_id=me and r.import_id=p_import_id and r.state='complete')
        then return query select s.state from api.campus_profile_status(p_import_id) s; return; end if;
    if not exists(select from private.campus_profile_consent where user_id=me and import_id=p_import_id)
       and not exists(select from private.active_personality_reply(me,p_import_id)) then return next; return; end if;
    insert into private.campus_profile_consent(user_id,import_id,policy,sources,revoked_at,reserved_calls)
        values(me,p_import_id,'campus-profile-us-v1','{}',clock_timestamp(),0)
        on conflict(user_id,import_id) do update set revoked_at=coalesce(private.campus_profile_consent.revoked_at,excluded.revoked_at);
    update private.campus_profile_runs set state='held',ticket=null,expires=null,pinned=null,
        authorized_until=clock_timestamp() where user_id=me and import_id=p_import_id;
    state:='revoked'; return next;
end $$;

revoke all on function private.campus_route_fence(),private.campus_profile_account_attempt(),
    private.campus_profile_eligible(private.campus_profile_runs),
    api.request_campus_profile(uuid,jsonb,text[],text),api.campus_profile_status(uuid),api.revoke_campus_profile(uuid)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function api.request_campus_profile(uuid,jsonb,text[],text),
    api.campus_profile_status(uuid),api.revoke_campus_profile(uuid) to authenticated;
-- A saturated pool is still healthy. Record a tick without spending a launch.
create function public.written_profile_heartbeat(p_token text)
returns boolean language plpgsql volatile security definer set search_path='' as $$
begin
    if p_token is null or octet_length(p_token)<>64 or p_token !~ '^[a-f0-9]{64}$' then
        raise exception 'Dispatch denied' using errcode='42501';
    end if;
    update private.campus_profile_dispatch set last_tick=clock_timestamp()
     where singleton and pipeline='campus-us-sol61' and enabled_until>clock_timestamp()
       and token_sha=sha256(convert_to(p_token,'UTF8'));
    return found;
end $$;
revoke all on function public.written_profile_heartbeat(text) from public,anon,authenticated,service_role;
grant execute on function public.written_profile_heartbeat(text) to anon;
notify pgrst,'reload schema';
commit;
