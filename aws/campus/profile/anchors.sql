-- Optional overlay after spending.sql, warm_pool.sql and warm_dispatch.sql.
-- Closed by default. A nonzero per-owner allowance AND an affirmative request
-- are required. No event, account, dispatch, spending or model access is opened.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_routes,private.campus_profile_runs,
           private.campus_profile_dispatch,private.campus_profile_budget,
           private.campus_profile_pool,private.campus_spend_lane in share row exclusive mode;
do $$ begin
    if exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_runs)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.campus_profile_pool)
       or exists(select from private.campus_spend_lane where enabled)
       or not exists(select from pg_trigger where tgrelid='private.campus_profile_runs'::regclass
                    and tgname='spend_profile' and tgenabled='O')
    then raise exception 'Install with pool and spending closed'; end if;
end $$;

alter table private.campus_profile_routes
    add column anchors_enabled boolean not null default false,
    add column anchor_jobs_left integer not null default 0 check(anchor_jobs_left between 0 and 100),
    add column anchor_request uuid;
alter table private.campus_profile_consent add column anchor_policy text check(anchor_policy='campus-anchors-us-v1');
alter table private.campus_profile_runs add column anchor_ids uuid[];
-- Keep one revision per connection. The optional photo label sample is only
-- present while queued. Clear questions and answers on disconnect or retirement.
create table private.campus_anchors (
    user_id uuid not null references private.campus_profile_routes(user_id) on delete cascade,
    source text not null,
    primary key(user_id,source),
    foreign key(user_id,source) references public.source_connections(user_id,source) on delete cascade,
    event_id uuid not null,
    run_id uuid not null unique,
    revision text not null check(revision ~ '^[a-f0-9]{64}$'),
    policy text not null check(policy=case when source='photos' then 'campus-photo-anchors-us-v2'
                                         else 'campus-anchors-us-v1' end),
    granted_at timestamptz not null,
    valid_until timestamptz not null check(valid_until<=granted_at+interval '2 hours'),
    -- Stop generation at the device cutoff without expiring a ready question.
    prepare_until timestamptz check(prepare_until<=granted_at+interval '30 seconds'),
    photo_selection uuid, -- random generation nonce, never a PhotoKit identifier
    photo_sample jsonb,
    attempt bytea not null unique,
    ticket uuid unique,
    expires timestamptz,
    calls integer not null default 0 check(calls between 0 and 2),
    state text not null default 'queued' check(state in ('queued','running','ready','complete','held','revoked')),
    questions jsonb not null default '{}',
    propositions jsonb not null default '{}',
    corrections_hash text,
    tree jsonb,
    answers jsonb not null default '[]' check(jsonb_array_length(answers)<=3),
    check((source='photos')=(prepare_until is not null) and (source='photos')=(photo_selection is not null)),
    check(expires<=prepare_until),
    check((source='photos' and state='queued')=(photo_sample is not null)),
    check((state='running')=(ticket is not null) and (ticket is null)=(expires is null))
);
alter table private.campus_anchors enable row level security;
revoke all on private.campus_anchors from public,anon,authenticated,service_role,written_profile_worker;
create index campus_anchors_waiting on private.campus_anchors(granted_at) where state='queued';

create function private.anchor_retire() returns trigger language plpgsql security definer set search_path='' as $$
begin
    if tg_op='DELETE' or new.event_id<>old.event_id then
        delete from private.campus_anchors where event_id=old.event_id;
    elsif new.closes_at<old.closes_at then
        update private.campus_anchors set valid_until=least(valid_until,new.closes_at) where event_id=old.event_id;
    end if;
    return null;
end $$;
create trigger anchor_retire after update of event_id,closes_at or delete on private.campus_profile_pool
    for each row execute function private.anchor_retire();

-- Match export_internal_recall.record_types. Removed calendar parents only
-- enter the worker to veto their children. Media bytes, X pages, the user's
-- Personality reply and every other connected app stay outside this ticket.
create function private.anchor_snapshot(p_owner uuid,p_source text) returns jsonb
language sql stable strict set search_path='' set timezone='UTC' as $$
    select jsonb_build_object('connection',to_jsonb(c),'records',coalesce((
        select jsonb_agg(to_jsonb(d)-'removed_reason' order by d.data_type,d.item_id)
        from public.summary_distilled_records d
        where (d.user_id,d.source)=(p_owner,p_source) and (d.removed_at is null or d.data_type='calendar')
          and case
            when p_source in ('apple_calendar','google_calendar','outlook_calendar') then d.data_type in ('calendar','event')
            when p_source='amazon' then d.data_type='purchased_product'
            when p_source in ('chewy','petco','petsmart') then d.data_type in ('purchased_product','pet')
            when p_source in ('prime_video','netflix','crunchyroll') then d.data_type in ('viewing','rating','watchlist','my_list','custom_list')
            when p_source='apple_podcasts' then d.data_type in ('podcast_show','podcast_episode')
            when p_source='twitch' then d.data_type in ('followed_channel','followed_game')
            when p_source='apple_music' then d.data_type in ('library_song','library_album','library_artist',
                'library_music_video','library_playlist','playlist_item','recently_added','recently_played','heavy_rotation','rating')
            when p_source='music_library' then d.data_type='library_song'
            when p_source='steam' then d.data_type in ('owned_game','recently_played')
            when p_source='photos' then d.data_type='photo_summary' and d.item_id='library'
            when p_source='duolingo' then d.data_type in ('course','achievement','streak')
            when p_source='youtube' then d.data_type in ('subscription','liked_video','playlist_item','playlist')
                and (d.collected_at is null or d.collected_at>now()-interval '30 days')
            else false
          end),'[]'))
    from public.source_connections c where (c.user_id,c.source)=(p_owner,p_source)
$$;
create function private.anchor_revision(p_snapshot jsonb) returns text
language sql immutable strict set search_path='' as $$
    select encode(sha256(convert_to(p_snapshot::text,'UTF8')),'hex')
$$;

create function private.anchor_current(a private.campus_anchors) returns boolean
language sql stable set search_path='' as $$
    select a.state<>'revoked' and a.valid_until>clock_timestamp()
       and exists(select from private.campus_profile_routes r
                  join private.campus_profile_pool e on e.event_id=a.event_id
                  join private.campus_profile_dispatch d on d.singleton
                  join private.campus_profile_budget b on b.singleton
                  where r.user_id=a.user_id and r.anchors_enabled and not r.paused and a.source=any(r.allowed_sources)
                    and not e.paused and d.pipeline='campus-us-sol61'
                    and greatest(e.opens_at,b.opens_at)<=clock_timestamp()
                    and least(e.closes_at,b.closes_at,d.enabled_until,r.expires_at)>clock_timestamp())
       and a.revision=private.anchor_revision(private.anchor_snapshot(a.user_id,a.source))
$$;

-- A No is a durable, exact user assertion. Its lifetime belongs to the
-- connected account, never to a worker lease, event or route. Global rows
-- point at a sealed response instead of copying or overriding its history.
create table private.campus_corrections (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null references auth.users(id) on delete cascade,
    source text not null,
    scope text[] not null,
    run_id uuid not null,
    revision text not null check(revision ~ '^[a-f0-9]{64}$'),
    question_id text not null,
    question text,
    truth boolean not null default false check(truth is false),
    proposition text check(proposition ~ '^[a-f0-9]{64}$'),
    receipt text,
    answered_at timestamptz not null,
    unique(user_id,source,question_id),
    check((source='global')=(receipt is not null) and (source='global')=(question is null))
);
alter table private.campus_corrections enable row level security;
revoke all on private.campus_corrections from public,anon,authenticated,service_role,written_profile_worker;

create function private.anchor_disconnect() returns trigger language plpgsql security definer set search_path='' as $$
begin
    delete from private.campus_corrections where user_id=old.user_id and old.source=any(scope);
    return null;
end $$;
create trigger anchor_disconnect after delete on public.source_connections
    for each row execute function private.anchor_disconnect();

create function private.anchor_global_response() returns trigger language plpgsql security definer set search_path='' as $$
declare grant_row private.campus_profile_consent; dependencies text[];
begin
    select * into grant_row from private.campus_profile_consent
     where user_id=new.user_id and import_id=new.import_id and anchor_policy='campus-anchors-us-v1'
       and revoked_at is null and revision=new.provenance->>'revision';
    if not found or new.question is null or new.answered_at is null
       or new.provenance->>'stage' is distinct from 'sealed'
       or not exists(select from private.personality_question_evidence d
             where (d.user_id,d.import_id,d.question_id,d.receipt)=
                   (new.user_id,new.import_id,new.question_id,new.provenance->>'receipt'))
    then return null; end if;
    -- Scope the correction to the Personality connection and every cited
    -- app. Only a fully authorized source set can request it again.
    select array_agg(distinct case when s in ('claude','gemini','muse') then 'chatgpt' else s end) into dependencies
      from (select 'chatgpt' as s union all
            select value->>'source' from jsonb_array_elements(new.provenance->'records') union all
            select value from jsonb_array_elements_text(new.provenance->'dependencies')) refs;
    if not dependencies<@grant_row.sources then return null; end if;
    delete from private.campus_corrections where user_id=new.user_id and source='global' and question_id=new.question_id;
    if new.response='no' then
        insert into private.campus_corrections(user_id,source,scope,run_id,revision,question_id,receipt,answered_at)
          values(new.user_id,'global',dependencies,new.import_id,grant_row.revision,new.question_id,
                 new.provenance->>'receipt',new.answered_at);
    end if;
    return null;
end $$;
create trigger anchor_global_response after insert on private.personality_response_history
    for each row when (new.origin='live' and new.response in ('yes','no'))
    execute function private.anchor_global_response();

-- Resolve visibility and subsequent edits at read time. A later Yes,
-- hidden item, correction of wording or neutral response is not a No.
create function private.anchor_global_corrections(p_owner uuid)
returns table(id uuid,scope text[],run_id uuid,question_id text,question text,answered_at timestamptz,proof jsonb)
language sql stable set search_path='' as $$
    select c.id,c.scope,c.run_id,c.question_id,h.question,c.answered_at,h.provenance
      from private.campus_corrections c
      join private.personality_effective_responses_with_strength(p_owner) h
        on (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')=(c.user_id,c.run_id,c.question_id,c.receipt)
      join private.personality_question_evidence d
        on (d.user_id,d.import_id,d.question_id,d.receipt)=(c.user_id,c.run_id,c.question_id,c.receipt)
     where c.user_id=p_owner and c.source='global' and h.recency=1 and not h.hidden
       and h.response='no' and h.original_response='no' and h.origin='live' and h.question is not null
       and not exists(select from private.personality_latest_claim_edits(p_owner) e
           where e.claim_id=h.claim_id and e.operation='yes' and e.edited_at>=h.answered_at)
$$;

create function private.anchor_source_corrections(p_owner uuid,p_sources text[]) returns jsonb
language sql stable set search_path='' as $$
    select coalesce(jsonb_agg(jsonb_strip_nulls(jsonb_build_object(
        'id',question_id,'question',question,'source',source,'revision',revision,
        'answer','no','proposition',proposition)) order by source,question_id),'[]')
      from private.campus_corrections where user_id=p_owner and source<>'global' and source=any(p_sources)
$$;

create function api.campus_corrections() returns table(id uuid,question text,source text,answered_at timestamptz)
language sql stable security definer set search_path='' as $$
    select c.id,c.question,c.source,c.answered_at from private.campus_corrections c
     where c.user_id=auth.uid() and c.source<>'global'
    union all
    select g.id,g.question,'global',g.answered_at from private.anchor_global_corrections(auth.uid()) g
    order by 4 desc,1
$$;

create function api.retract_campus_correction(p_id uuid) returns boolean
language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); c private.campus_corrections;
begin
    if me is null then return false; end if;
    perform from private.campus_profile_routes where user_id=me for update;
    -- Serialize against the final publication locks and the pre-send digest.
    perform from public.source_connections where user_id=me and source<>'user' order by source for update;
    delete from private.campus_corrections where user_id=me and id=p_id returning * into c;
    if found and c.source<>'global' then
        update private.campus_anchors a set answers=(
            select coalesce(jsonb_agg(x order by ord),'[]') from jsonb_array_elements(a.answers) with ordinality v(x,ord)
             where x->>'id'<>c.question_id or x->>'answer'<>'no')
         where a.user_id=me and a.run_id=c.run_id and a.source=c.source;
    end if;
    return true;
end $$;

-- An ID is stable for the same reviewed question. Avoid re-asking it on
-- another connection, including after an explicit skip. Follow only the
-- no-evidence branch: no other source's answer enters this source's model
-- or gets counted twice. Recompute under the owner lock when accepting a tap.
create function private.anchor_unseen(a private.campus_anchors) returns jsonb
language plpgsql stable set search_path='' as $$
declare node jsonb:=a.tree;
begin
    while node is not null and (exists(
        select from private.campus_corrections c
         where c.user_id=a.user_id and c.source<>'global' and c.question_id=node->>'id')
      or exists(select from private.anchor_global_corrections(a.user_id) g where g.question_id=node->>'id')
      or exists(
        select from private.campus_anchors x
         where x.user_id=a.user_id and x.event_id=a.event_id and x.source<>a.source
           and x.state in ('ready','complete')
           and x.answers @> jsonb_build_array(jsonb_build_object('id',node->>'id'))
           and private.anchor_current(x)))
    loop
        node:=nullif(node->'skip','null'::jsonb);
    end loop;
    return node;
end $$;

-- The authenticated API projects only the current card. Clients cannot post
-- a question, inspect other branches or promote a favourite twice.
create function api.campus_anchors_status(p_source text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors; k text; node jsonb;
begin
    select * into a from private.campus_anchors where user_id=auth.uid() and source=p_source for update;
    if not found then return '{"state":"unavailable"}'; end if;
    if a.state='revoked' then return '{"state":"revoked"}'; end if;
    if a.state in ('queued','running') and a.prepare_until<=clock_timestamp() then
        update private.campus_anchors set state='held',ticket=null,expires=null,photo_sample=null
         where run_id=a.run_id;
        return '{"state":"held"}';
    end if;
    if private.anchor_current(a) is not true then return '{"state":"expired"}'; end if;
    if a.state='running' and a.expires<=clock_timestamp() then return '{"state":"held"}'; end if;
    if a.state='ready' then
        node:=private.anchor_unseen(a);
        -- Once shown, the next card must not jump backwards if a different
        -- source is withdrawn. Pruning does not record an answer.
        if node is distinct from a.tree then
            update private.campus_anchors set tree=node,state=case when node is null then 'complete' else 'ready' end
              where run_id=a.run_id;
        end if;
        k:=node->>'id';
        if k is null then return jsonb_build_object('state','complete','run_id',a.run_id); end if;
        return jsonb_build_object('state','ready','run_id',a.run_id,'id',k,'question',a.questions->>k);
    end if;
    return jsonb_build_object('state',a.state,'run_id',a.run_id);
end $$;

-- Only the Photos RPC may submit on-device classifications. Treat them as
-- untrusted observations. They are never added to the full-profile manifest.
create function private.anchor_request(p_source text,p_policy text,p_selection uuid,p_sample jsonb,p_remaining_ms integer)
returns jsonb
language plpgsql security definer set search_path='' as $$
declare
    me uuid:=auth.uid();
    r private.campus_profile_routes;
    d private.campus_profile_dispatch;
    b private.campus_profile_budget;
    e private.campus_profile_pool;
    a private.campus_anchors;
    snap jsonb;
    rev text;
    run uuid:=gen_random_uuid();
    debit bytea;
    t timestamptz;
    deadline timestamptz;
    prepare_until timestamptz;
    completed numeric;
    observations numeric:=0;
    label record;
    inventory jsonb;
    pending integer;
begin
    if me is null or p_source is null or p_source in ('twitter','chatgpt','user','health','location')
    then return '{"state":"denied"}'; end if;
    if p_source='photos' then
        if p_policy is distinct from 'campus-photo-anchors-us-v2' or p_selection is null
           or p_remaining_ms is null or p_remaining_ms not between 1 and 30000
           or jsonb_typeof(p_sample) is distinct from 'object' or pg_column_size(p_sample)>262144
        then return '{"state":"denied"}'; end if;
        -- One frozen histogram for the whole timed pass. No per-image rows,
        -- identifiers or metadata. The byte bound limits distinct label data.
        if p_sample-'images'-'counts'<>'{}'::jsonb
           or jsonb_typeof(p_sample->'images') is distinct from 'number'
           or p_sample->>'images' !~ '^[1-9][0-9]{0,18}$'
           or jsonb_typeof(p_sample->'counts') is distinct from 'object'
        then return '{"state":"denied"}'; end if;
        completed:=(p_sample->>'images')::numeric;
        for label in select key,value from jsonb_each(p_sample->'counts') loop
            if label.key collate "C" !~ '^[a-z][a-z0-9_]{0,63}$'
               or jsonb_typeof(label.value)<>'number'
               or label.value::text !~ '^[1-9][0-9]{0,18}$'
            then return '{"state":"denied"}'; end if;
            if label.value::numeric>completed then return '{"state":"denied"}'; end if;
            observations:=observations+label.value::numeric;
        end loop;
        -- Each contributing image provides one to four distinct labels.
        if observations not between completed and 4*completed then return '{"state":"denied"}'; end if;
        -- Include time spent waiting on locks. Later polls cannot restart the timer.
        prepare_until:=statement_timestamp()+p_remaining_ms*interval '1 millisecond';
    elsif p_policy is distinct from 'campus-anchors-us-v1' then return '{"state":"denied"}'; end if;
    select * into r from private.campus_profile_routes where user_id=me for update;
    if not found or r.paused or not p_source=any(r.allowed_sources) then return '{"state":"denied"}'; end if;
    if not r.anchors_enabled then return '{"state":"unavailable"}'; end if;
    perform from public.source_connections where user_id=me and source=p_source for update;
    if not found then return '{"state":"denied"}'; end if;
    snap:=private.anchor_snapshot(me,p_source);
    if p_source='photos' then
        inventory:=snap #> '{records,0,extra}';
        if inventory->>'sample' is distinct from p_selection::text
           or jsonb_typeof(inventory->'images') is distinct from 'string'
           or inventory->>'images' !~ '^[1-9][0-9]{0,18}$'
        then return '{"state":"denied"}'; end if;
        if completed>(inventory->>'images')::numeric then return '{"state":"denied"}'; end if;
    end if;
    rev:=private.anchor_revision(snap);
    select * into a from private.campus_anchors where user_id=me and source=p_source;
    -- A retry or metadata refresh cannot replace the sample or charge it again.
    if found and (a.revision=rev or a.photo_selection=p_selection) then return api.campus_anchors_status(p_source); end if;
    if r.anchor_jobs_left=0 or r.jobs_left=0 or r.expires_at<=clock_timestamp()
       or exists(select from private.campus_profile_runs where user_id=me and state in ('queued','running'))
       or pg_column_size(snap)>67108864 then return '{"state":"unavailable"}'; end if;
    if snap->'records'='[]'::jsonb then return '{"state":"complete"}'; end if;
    select * into d from private.campus_profile_dispatch where singleton for update;
    if not found then return '{"state":"unavailable"}'; end if;
    select * into e from private.campus_profile_pool where singleton for share;
    if not found then return '{"state":"unavailable"}'; end if;
    select * into b from private.campus_profile_budget where singleton for update;
    if not found then return '{"state":"unavailable"}'; end if;
    t:=clock_timestamp();
    deadline:=least(r.expires_at,e.closes_at,t+interval '2 hours');
    -- Preserve at least one profile job, start and the three base global calls.
    select (select count(*) from private.campus_profile_runs where state='queued' and authorized_until>t)
          +(select count(*) from private.campus_anchors a2 where state='queued' and valid_until>t
              and (a2.prepare_until is null or a2.prepare_until>t)) into pending;
    if e.paused or t<e.opens_at or t+interval '15 minutes'>=deadline
       or e.last_launch is null or e.last_launch not between e.prewarm_at and t
       or e.last_ready is null or e.last_ready not between greatest(t-interval '3 minutes',e.prewarm_at) and t
       or d.pipeline<>'campus-us-sol61' or d.enabled_until<e.closes_at or d.remaining<=pending+1
       or d.last_tick is null or d.last_tick not between t-interval '3 minutes' and t
       or b.opens_at>t or b.closes_at<e.closes_at or b.jobs_left<2 or b.calls_left<5
       or (p_source='photos' and (prepare_until<=t or completed>b.max_photos))
       then return '{"state":"unavailable"}'; end if;
    debit:=sha256(convert_to(p_policy,'UTF8')||uuid_send(me)||uuid_send(run));
    perform private.spend_reserve('profile',me,debit,debit,2);
    update private.campus_profile_routes set anchor_jobs_left=anchor_jobs_left-1 where user_id=me;
    update private.campus_profile_budget set jobs_left=jobs_left-1,calls_left=calls_left-2 where singleton;
    delete from private.campus_anchors where user_id=me and source=p_source;
    if prepare_until<=clock_timestamp() then raise sqlstate 'P0550'; end if;
    insert into private.campus_anchors(user_id,source,event_id,run_id,revision,policy,granted_at,valid_until,attempt,
                                       prepare_until,photo_selection,photo_sample)
        values(me,p_source,e.event_id,run,rev,p_policy,t,deadline,debit,prepare_until,p_selection,p_sample);
    return jsonb_build_object('state','queued','run_id',run);
exception when sqlstate 'P0550' or lock_not_available then return '{"state":"unavailable"}';
end $$;

create function api.request_campus_anchors(p_source text,p_policy text) returns jsonb
language sql security definer set search_path='' as $$
    select private.anchor_request(p_source,p_policy,null,null,null)
$$;

create function api.request_campus_photo_anchors(p_selection uuid,p_sample jsonb,p_remaining_ms integer,p_policy text)
returns jsonb language sql security definer set search_path='' as $$
    select private.anchor_request('photos',p_policy,p_selection,p_sample,p_remaining_ms)
$$;

create function api.answer_campus_anchor(p_run_id uuid,p_id text,p_answer text) returns jsonb
language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors; node jsonb; branch jsonb;
begin
    if p_answer is null or p_answer not in ('yes','no','favourite','skip') or p_id is null
    then return '{"state":"denied"}'; end if;
    perform from private.campus_profile_routes where user_id=auth.uid() for update;
    select * into a from private.campus_anchors where user_id=auth.uid() and run_id=p_run_id for update;
    if not found then return '{"state":"denied"}'; end if;
    if private.anchor_current(a) is not true then return api.campus_anchors_status(a.source); end if;
    if a.answers @> jsonb_build_array(jsonb_build_object('id',p_id,'answer',p_answer))
    then return api.campus_anchors_status(a.source); end if;
    node:=private.anchor_unseen(a);
    if a.state<>'ready' or node->>'id' is distinct from p_id then return '{"state":"denied"}'; end if;
    if p_answer='no' then
        insert into private.campus_corrections(user_id,source,scope,run_id,revision,question_id,question,proposition,answered_at)
            values(a.user_id,a.source,array[a.source],a.run_id,a.revision,p_id,a.questions->>p_id,
                   a.propositions->>p_id,clock_timestamp());
    elsif p_answer in ('yes','favourite') then
        delete from private.campus_corrections where user_id=a.user_id and source=a.source and question_id=p_id;
    end if;
    branch:=nullif(node->(case p_answer when 'favourite' then 'yes' else p_answer end),'null'::jsonb);
    update private.campus_anchors set tree=branch,state=case when branch is null then 'complete' else 'ready' end,
        answers=answers||jsonb_build_array(jsonb_build_object('id',p_id,'question',questions->>p_id,'answer',p_answer))
      where run_id=p_run_id;
    return api.campus_anchors_status(a.source);
end $$;

create function api.revoke_campus_anchors(p_source text) returns jsonb
language plpgsql security definer set search_path='' as $$
begin
    perform from private.campus_profile_routes where user_id=auth.uid() for update;
    delete from private.campus_corrections c using private.campus_anchors a
     where (c.user_id,c.source,c.run_id)=(a.user_id,a.source,a.run_id) and a.user_id=auth.uid() and a.source=p_source;
    update private.campus_anchors set state='revoked',ticket=null,expires=null,photo_sample=null,
        questions='{}',propositions='{}',tree=null,answers='[]'
      where user_id=auth.uid() and source=p_source;
    return '{"state":"revoked"}';
end $$;

-- A completion can already have reached the provider when a lease expires.
-- Never retry automatically or refund launch rights. Keep the existing
-- ledger's terminal-only settlement rule for this new type of profile debit.
create function private.anchor_settle() returns trigger language plpgsql security definer set search_path='' as $$
begin
    if exists(select from private.campus_anchors where attempt=old.attempt and state in ('queued','running')
              and (prepare_until is null or prepare_until>clock_timestamp())
              and valid_until>clock_timestamp() and (expires is null or expires>clock_timestamp()))
    then raise exception 'attempt still active'; end if;
    return new;
end $$;
create trigger anchor_settle before update of actual on private.campus_spend_ledger
    for each row when (old.lane='profile' and old.actual is null and new.actual is not null)
    execute function private.anchor_settle();

-- Add source work to the existing worker loop. The original claim still
-- checks all event, budget and heartbeat gates and gets first choice of work.
-- Only its authorized WAIT result can fall through to a source claim.
alter function private.campus_profile_pool_take(uuid) rename to campus_profile_pool_take_global;
alter function private.campus_profile_guard(uuid,text,integer) rename to campus_profile_guard_global;
alter function private.campus_profile_complete(uuid,jsonb) rename to campus_profile_complete_global;
revoke all on function private.campus_profile_pool_take_global(uuid),
    private.campus_profile_guard_global(uuid,text,integer),private.campus_profile_complete_global(uuid,jsonb)
    from public,anon,authenticated,service_role,written_profile_worker;

create function private.campus_profile_pool_take(p_event uuid) returns jsonb
language plpgsql security definer set search_path='' as $$
declare
    e private.campus_profile_pool;
    a private.campus_anchors;
    result jsonb;
    corrections jsonb;
    snap jsonb;
    t timestamptz;
    k uuid;
    active integer;
begin
    perform from private.campus_profile_dispatch where singleton for update;
    if not found then return null; end if;
    select * into e from private.campus_profile_pool where singleton and event_id=p_event for update;
    if not found then return null; end if;
    t:=clock_timestamp();
    update private.campus_anchors set state='held',ticket=null,expires=null,photo_sample=null
     where (state='running' and expires<=t)
        or (state='queued' and (valid_until<=t+interval '15 minutes' or prepare_until<=t));
    select (select count(*) from private.campus_profile_runs where state='running')
          +(select count(*) from private.campus_anchors where state='running') into active;
    begin
        result:=private.campus_profile_pool_take_global(p_event);
        if result is null then return null; end if;
        -- Roll back a tentative global lease if an anchor occupies its slot.
        if result<>'{}'::jsonb and active>=e.max_active then raise sqlstate 'P0562'; end if;
    exception when sqlstate 'P0562' then return '{}'::jsonb;
    end;
    if result<>'{}'::jsonb or active>=e.max_active or t<e.opens_at or t<e.next_start then return result; end if;
    select x.* into a from private.campus_anchors x
     where x.state='queued' and x.event_id=p_event and x.valid_until>t+interval '15 minutes'
       and (x.prepare_until is null or x.prepare_until>clock_timestamp())
       and private.anchor_current(x) and private.spend_current('profile',x.attempt)
     order by x.granted_at,x.run_id limit 1 for update skip locked;
    if not found then return '{}'::jsonb; end if;
    snap:=private.anchor_snapshot(a.user_id,a.source);
    t:=clock_timestamp();
    if private.anchor_revision(snap) is distinct from a.revision or a.valid_until<=t+interval '15 minutes'
    then return '{}'::jsonb; end if;
    k:=gen_random_uuid();
    corrections:=private.anchor_source_corrections(a.user_id,array[a.source]);
    update private.campus_anchors set state='running',ticket=k,expires=least(t+interval '120 seconds',prepare_until),
        corrections_hash=private.anchor_revision(corrections),photo_sample=null where run_id=a.run_id
        and (prepare_until is null or prepare_until>clock_timestamp());
    if not found then return '{}'::jsonb; end if;
    update private.campus_profile_dispatch set remaining=remaining-1 where singleton;
    update private.campus_profile_pool set next_start=t+interval '60 seconds'/e.starts_per_minute where singleton;
    return jsonb_build_object('ticket',k,'data',jsonb_build_object(
        'kind','source','owner',a.user_id,'source',a.source,'revision',a.revision,
        'corrections',corrections,'import',a.run_id,'pipeline','campus-us-sol61') ||
        case when a.source='photos' then jsonb_build_object('records','[]'::jsonb,'photo_sample',a.photo_sample)
             else jsonb_build_object('records',snap->'records') end);
end $$;

create function private.campus_profile_guard(p_ticket uuid,p_action text,p_phase integer default null)
returns boolean language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors;
begin
    select * into a from private.campus_anchors where ticket=p_ticket for update;
    if not found then return private.campus_profile_guard_global(p_ticket,p_action,p_phase); end if;
    if p_action='hold' then
        update private.campus_anchors set state='held',ticket=null,expires=null where ticket=p_ticket;
        return true;
    end if;
    if p_action is null or p_action not in ('current','refresh','send') or a.expires<=clock_timestamp()
       or private.anchor_current(a) is not true or not private.spend_current('profile',a.attempt)
       or a.corrections_hash is distinct from private.anchor_revision(private.anchor_source_corrections(a.user_id,array[a.source]))
    then return false; end if;
    if p_action='send' then
        update private.campus_anchors set calls=calls+1 where ticket=p_ticket and calls<2
          and expires>clock_timestamp() and valid_until>clock_timestamp();
        return found;
    elsif p_action='refresh' then
        update private.campus_anchors set expires=least(clock_timestamp()+interval '120 seconds',prepare_until)
         where ticket=p_ticket and expires>clock_timestamp() and valid_until>clock_timestamp();
        return found;
    end if;
    return true;
end $$;

-- Validate every path before exposing a root card. An answer can only take
-- a branch from the reviewed, bounded decision tree for this exact ticket.
create function private.anchor_tree_valid(node jsonb,questions jsonb,seen text[]) returns boolean
language plpgsql immutable set search_path='' as $$
declare k text:=node->>'id'; choice text;
begin
    if node='null'::jsonb then return true; end if;
    if jsonb_typeof(node) is distinct from 'object' or cardinality(seen)>=3 or k is null or k=any(seen)
       or not questions ? k or jsonb_typeof(node->'id') is distinct from 'string'
       or node-array['id','yes','no','skip']<>'{}'::jsonb then return false; end if;
    foreach choice in array array['yes','no','skip'] loop
        if not private.anchor_tree_valid(node->choice,questions,array_append(seen,k)) then return false; end if;
    end loop;
    return true;
end $$;

create function private.campus_profile_complete(p_ticket uuid,p_result jsonb)
returns boolean language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors; q jsonb; cards jsonb:='{}'; props jsonb:='{}'; decision jsonb:=p_result->'tree';
begin
    select * into a from private.campus_anchors where ticket=p_ticket;
    if not found then
        if exists(select from private.campus_profile_runs where ticket=p_ticket and anchor_ids is not null)
           and jsonb_array_length(p_result->'questions')>8 then return false; end if;
        return private.campus_profile_complete_global(p_ticket,p_result);
    end if;
    perform from public.source_connections where (user_id,source)=(a.user_id,a.source) for update;
    select * into a from private.campus_anchors where ticket=p_ticket for update;
    if not found or not private.campus_profile_guard(p_ticket,'current')
       or pg_column_size(p_result)>65536 or jsonb_typeof(p_result->'questions') is distinct from 'array'
       or decision is null or (decision<>'null'::jsonb and a.calls<>2)
    then return false; end if;
    for q in select value from jsonb_array_elements(p_result->'questions') loop
        if jsonb_typeof(q->'id') is distinct from 'string' or q->>'id' !~ '^[A-Za-z0-9_-]{1,64}$'
           or cards ? (q->>'id') or jsonb_typeof(q->'question') is distinct from 'string'
           or length(btrim(q->>'question')) not between 1 and 300 or q->>'question' ~ '[[:cntrl:]]'
        then return false; end if;
        cards:=cards||jsonb_build_object(q->>'id',q->>'question');
        if q ? 'proposition' then
            if jsonb_typeof(q->'proposition') is distinct from 'string' or q->>'proposition' !~ '^[a-f0-9]{64}$'
            then return false; end if;
            props:=props||jsonb_build_object(q->>'id',q->>'proposition');
        end if;
    end loop;
    if not private.anchor_tree_valid(decision,cards,'{}') then return false; end if;
    update private.campus_anchors set questions=case when decision='null'::jsonb then '{}'::jsonb else cards end,
        propositions=case when decision='null'::jsonb then '{}'::jsonb else props end,
        tree=nullif(decision,'null'::jsonb),state=case when decision='null'::jsonb then 'complete' else 'ready' end,
        ticket=null,expires=null
      where ticket=p_ticket and expires>clock_timestamp() and valid_until>clock_timestamp();
    return found;
end $$;

-- This is a separate opt-in from every source grant. The original admission
-- remains the sole authority for the import, owner, source list and budget.
-- Scope the marker to the locked private route and this import, inaccessible
-- through caller-controlled settings. Clear it on every normal return. Errors
-- roll the marker back together with the admission.
create function api.request_campus_anchor_profile(p_import_id uuid,p_photo_manifest jsonb,p_sources text[],p_policy text)
returns table(state text) language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid();
begin
    state:='denied';
    if me is null or p_import_id is null or p_policy is distinct from 'campus-anchors-us-v1'
    then return next; return; end if;
    perform from private.campus_profile_routes where user_id=me and anchors_enabled and not paused for update;
    if not found or exists(select from private.campus_profile_consent
                           where user_id=me and import_id=p_import_id and anchor_policy is null and revoked_at is null)
    then return next; return; end if;
    update private.campus_profile_routes set anchor_request=p_import_id where user_id=me;
    return query select g.state from api.request_campus_profile(
        p_import_id,p_photo_manifest,p_sources,'campus-profile-us-v1') g;
    update private.campus_profile_routes set anchor_request=null where user_id=me;
exception when lock_not_available then
    state:='unavailable'; return next;
end $$;

alter function private.campus_profile_eligible(private.campus_profile_runs) rename to campus_profile_eligible_base;
create function private.campus_profile_eligible(r private.campus_profile_runs) returns boolean
language sql stable set search_path='' as $$
    select private.campus_profile_eligible_base(r) and (r.anchor_ids is null or exists(
        select from private.campus_profile_routes a
        join private.campus_profile_consent c using(user_id)
        join private.campus_profile_pool e on e.singleton
        where (c.user_id,c.import_id)=(r.user_id,r.import_id) and a.anchors_enabled and not e.paused
          and c.anchor_policy='campus-anchors-us-v1'))
$$;

-- Freeze only IDs of current consented sources as part of ordinary global
-- admission. Close those decks to later answers. Do not copy answers into a
-- second store. Revoking a connection changes the existing pinned job digest.
-- The spend_profile AFTER trigger prices the final call_limit atomically.
create function private.anchor_global_admit() returns trigger
language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors;
begin
    new.anchor_ids:=null;
    if not exists(select from private.campus_profile_routes
                  where user_id=new.user_id and anchors_enabled and anchor_request=new.import_id)
    then return new; end if;
    if not exists(select from private.campus_profile_pool where singleton and not paused)
    then raise sqlstate 'P0550'; end if;
    -- The empty array selects the new global path even when all cards were
    -- skipped or no source has finished. NULL remains the old client path.
    new.anchor_ids:='{}';
    for a in select x.* from private.campus_anchors x
              where x.user_id=new.user_id and x.source=any(new.sources)
                and x.state in ('ready','complete') and x.valid_until>clock_timestamp()+interval '15 minutes'
                and private.anchor_current(x)
              order by x.source for update
    loop
        new.anchor_ids:=array_append(new.anchor_ids,a.run_id);
        new.authorized_until:=least(new.authorized_until,a.valid_until);
    end loop;
    -- Stop unfinished source work at the cutoff. A model response arriving
    -- later cannot reopen the deck, send again or amend the global payload.
    update private.campus_anchors set state='complete',tree=null,questions='{}',propositions='{}',ticket=null,expires=null,
        photo_sample=null
     where user_id=new.user_id and state in ('queued','running','ready','complete');
    if new.call_limit>=402 then raise sqlstate 'P0550'; end if;
    update private.campus_profile_budget set calls_left=calls_left-1 where singleton and calls_left>0;
    if not found then raise sqlstate 'P0550'; end if;
    update private.campus_profile_consent set reserved_calls=reserved_calls+1,anchor_policy='campus-anchors-us-v1'
      where (user_id,import_id,reserved_calls)=(new.user_id,new.import_id,new.call_limit) and revoked_at is null;
    if not found then raise sqlstate 'P0550'; end if;
    new.call_limit:=new.call_limit+1;
    return new;
end $$;
create trigger anchor_global_admit before insert on private.campus_profile_runs
    for each row execute function private.anchor_global_admit();

alter function private.campus_profile_payload(private.campus_profile_runs) rename to campus_profile_payload_base;
create function private.campus_profile_payload(r private.campus_profile_runs) returns jsonb
language sql stable set search_path='' set timezone='UTC' as $$
    select private.campus_profile_payload_base(r) ||
        case when r.anchor_ids is null then '{}'::jsonb else jsonb_build_object('anchors',coalesce((
            select jsonb_agg(v.item||jsonb_build_object('source',a.source,'revision',a.revision) order by a.source,v.ord)
              from private.campus_anchors a cross join lateral jsonb_array_elements(a.answers) with ordinality v(item,ord)
             where a.user_id=r.user_id and a.run_id=any(r.anchor_ids) and a.source=any(r.sources)
               and a.state='complete' and private.anchor_current(a)
        ),'[]'),
        'corrections',private.anchor_source_corrections(r.user_id,r.sources),
        'global_corrections',coalesce((
            select jsonb_agg(jsonb_build_array(g.run_id,g.question_id,g.question,g.proof) order by g.question_id)
              from private.anchor_global_corrections(r.user_id) g where g.scope<@r.sources
        ),'[]')) end
$$;

revoke all on function private.anchor_retire(),private.anchor_snapshot(uuid,text),private.anchor_revision(jsonb),
    private.anchor_request(text,text,uuid,jsonb,integer),api.request_campus_photo_anchors(uuid,jsonb,integer,text),
    private.anchor_disconnect(),private.anchor_global_response(),private.anchor_source_corrections(uuid,text[]),
    private.anchor_global_corrections(uuid),api.campus_corrections(),api.retract_campus_correction(uuid),
    private.anchor_unseen(private.campus_anchors),private.anchor_current(private.campus_anchors),
    private.anchor_settle(),private.anchor_tree_valid(jsonb,jsonb,text[]),
    private.anchor_global_admit(),private.campus_profile_payload(private.campus_profile_runs),
    private.campus_profile_eligible(private.campus_profile_runs),api.request_campus_anchor_profile(uuid,jsonb,text[],text),
    private.campus_profile_pool_take(uuid),private.campus_profile_guard(uuid,text,integer),
    private.campus_profile_complete(uuid,jsonb),api.request_campus_anchors(text,text),api.campus_anchors_status(text),
    api.answer_campus_anchor(uuid,text,text),api.revoke_campus_anchors(text)
    from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function private.campus_profile_pool_take(uuid),private.campus_profile_guard(uuid,text,integer),
    private.campus_profile_complete(uuid,jsonb) to written_profile_worker;
grant execute on function api.campus_corrections(),api.retract_campus_correction(uuid),
    api.request_campus_photo_anchors(uuid,jsonb,integer,text),
    api.request_campus_anchor_profile(uuid,jsonb,text[],text),
    api.request_campus_anchors(text,text),api.campus_anchors_status(text),
    api.answer_campus_anchor(uuid,text,text),api.revoke_campus_anchors(text) to authenticated;
notify pgrst,'reload schema';
commit;
