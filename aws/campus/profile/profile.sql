-- Dedicated AWS worker API for 0548+ application databases. No routes, logins
-- or new authority for clients are created. Keep outside automatic migrations
-- until Mac routing and the campus enrollment flow are deployed together.
begin;
set local lock_timeout='3s';
create role written_profile_worker nologin;
grant usage on schema private to written_profile_worker;

-- A trusted admission service, never the worker, sets the exact owner, inputs,
-- authorized sources, model route, expiration and maximum calls. A grant is single use.
create table private.campus_profile_runs (
    user_id uuid primary key references private.personality_jobs(user_id) on delete cascade,
    import_id uuid not null,
    revision text not null check (revision ~ '^[a-f0-9]{64}$'),
    sources text[] not null check ('chatgpt'=any(sources) and array_position(sources,null) is null),
    authorized_until timestamptz not null,
    call_limit integer not null check(call_limit between 1 and 402),
    calls integer not null default 0 check(calls between 0 and call_limit),
    pipeline text not null check (pipeline in ('campus-v1','campus-us-sol61')),
    ticket uuid unique,
    expires timestamptz,
    pinned text,
    state text not null default 'queued' check(state in ('queued','running','held','complete')),
    receipt text check(receipt ~ '^[0-9a-f]{64}$'),
    check ((state='running')=(ticket is not null) and (expires is null)=(ticket is null)),
    check ((state='complete')=(receipt is not null))
);
alter table private.campus_profile_runs enable row level security;
revoke all on private.campus_profile_runs from public,anon,authenticated,service_role,written_profile_worker;

create function private.campus_profile_reset() returns trigger
language plpgsql security definer set search_path='' as $$
begin
    delete from private.campus_profile_runs where user_id=old.user_id;
    return new;
end $$;
create trigger campus_profile_reset after update on private.personality_jobs
    for each row when ((old.import_id,old.revision) is distinct from (new.import_id,new.revision)
                     or (old.completed_at is not null and new.completed_at is null))
    execute function private.campus_profile_reset();

-- No implicit adoption of the Mac queue or of a withdrawn legacy grant.
create function private.campus_profile_eligible(r private.campus_profile_runs) returns boolean
language sql stable security invoker set search_path='' as $$
    select r.authorized_until>clock_timestamp() and r.pipeline in ('campus-v1','campus-us-sol61')
       and private.personality_card_selection()='written-cards-15'
       and exists(select from private.personality_jobs j
         where (j.user_id,j.import_id,j.revision)=(r.user_id,r.import_id,r.revision)
           and j.completed_at is null and j.ready_at<=statement_timestamp()
           and j.revision=(select a.input_revision from private.active_personality_input(j.user_id,j.import_id) a))
       and not exists(select from storage.objects o where o.bucket_id='library-photos'
           and o.name=private.import_storage_root(r.user_id)||'/recall-consent.json')
       and ('photos'=any(r.sources))=exists(select from private.personality_photo_inputs i
            where (i.user_id,i.import_id)=(r.user_id,r.import_id))
       and not exists(select from public.source_connections c where c.user_id=r.user_id
            and c.source<>'user' and not c.source=any(r.sources))
$$;

create function private.campus_profile_current(p_ticket uuid) returns boolean
language sql stable strict security invoker set search_path='' as $$
    select exists(select from private.campus_profile_runs r where r.ticket=p_ticket
        and r.state='running' and r.expires>clock_timestamp() and private.campus_profile_eligible(r))
$$;

-- Canonical JSON covers in-place summary edits, feedback, removals, X pages,
-- control versions and the frozen photos. Late photo arrivals are excluded.
create function private.campus_profile_payload(r private.campus_profile_runs) returns jsonb
language sql stable security invoker set search_path='' set timezone='UTC' as $$
    select jsonb_build_object(
        'owner', r.user_id, 'import', r.import_id, 'revision',r.revision, 'sources',r.sources,
        'pipeline',r.pipeline,
        'root',private.import_storage_root(r.user_id), 'manifest',p.manifest,'versions',p.versions,
        'files',(select jsonb_object_agg(substr(o.name,length(base.path)+2),
                     jsonb_build_array(o.version::text,(o.metadata->>'size')::bigint))
                   from storage.objects o where o.bucket_id='library-photos'
                     and o.owner_id=r.user_id::text and (o.name=base.path||'/internal-import.json'
                       or exists(select from private.current_personality_photos i
                         where i.user_id=r.user_id and i.object_name=o.name))),
        'links',coalesce((select jsonb_agg(case when c.source='photos' then
                to_jsonb(c)||jsonb_build_object('last_distilled_at',c.connected_at,
                     'record_count',p.manifest->'count') else to_jsonb(c) end order by c.source)
            from public.source_connections c where c.user_id=r.user_id and c.source=any(r.sources)),'[]'),
        'records',coalesce((select jsonb_agg(to_jsonb(d)-'removed_reason' order by d.source,d.data_type,d.item_id)
            from public.summary_distilled_records d
            where d.user_id=r.user_id and d.source=any(r.sources)
              and d.source not in ('photos','twitter','user')
              and (d.source<>'chatgpt' or (d.data_type='personality_v4' and d.item_id='current'))
              and (d.removed_at is null or d.data_type='calendar')),'[]'),
        'pages',coalesce((select jsonb_agg(jsonb_build_object('user_id',x.user_id,'run_id',x.run_id,
               'captured_at',a.captured_at,'endpoint',x.endpoint,'items',coalesce(x.raw_body::jsonb->'data','[]'))
               order by x.endpoint,x.page_number)
            from public.x_replay_archive_pages x join public.x_replay_archives a using(user_id,run_id)
            join public.source_connections c on c.user_id=a.user_id and c.source='twitter'
            where x.user_id=r.user_id and 'twitter'=any(r.sources) and a.report is not null
                and a.captured_at=c.last_distilled_at
                and exists(select from private.x_replay_config where id and enabled and compliance_url is not null)),'[]'),
        'prior',coalesce((select jsonb_agg(jsonb_build_array(f.import_id,f.question_id,f.question,
                  f.favourite,h.provenance) order by f.question_id,f.import_id)
            from private.personality_confirmed_swipes(r.user_id) f
            join private.personality_response_history h
              on (h.user_id,h.import_id,h.question_id)=(r.user_id,f.import_id,f.question_id)
            join private.personality_question_evidence d
              on (d.user_id,d.import_id,d.question_id,d.receipt)=(h.user_id,h.import_id,h.question_id,f.receipt)),'[]'))
    from (select private.import_storage_root(r.user_id) as path) base
    left join private.personality_photo_cutoffs p on (p.user_id,p.import_id)=(r.user_id,r.import_id)
$$;

-- Never move work to another model on quota exhaustion. Existing callers
-- without a pipeline argument may claim only the original regional route.
create function private.campus_profile_take(p_pipeline text default 'campus-v1') returns jsonb
language plpgsql security definer set search_path='' as $$
declare
    r private.campus_profile_runs;
    payload jsonb;
    k uuid := gen_random_uuid();
begin
    select a.* into r from private.personality_jobs j join private.campus_profile_runs a using(user_id)
     where a.pipeline=p_pipeline and a.state='queued' and a.calls=0 and private.campus_profile_eligible(a)
     order by j.ready_at,j.user_id limit 1 for update of j,a skip locked;
    if not found then return null; end if;
    payload := private.campus_profile_payload(r);
    if pg_column_size(payload)>67108864 then raise exception 'profile-input-limit'; end if;
    update private.campus_profile_runs set state='running',ticket=k,
        expires=clock_timestamp()+interval '120 seconds',
        pinned=encode(sha256(convert_to(payload::text,'UTF8')),'hex')
        where user_id=r.user_id;
    return jsonb_build_object('ticket',k,'data',payload);
end $$;

-- A heartbeat refreshes only an unexpired lease. Revalidate the full pinned
-- data before each provider submission and once more under publication locks.
create function private.campus_profile_guard(p_ticket uuid,p_action text,p_phase integer default null)
returns boolean language plpgsql security definer set search_path='' as $$
declare
    r private.campus_profile_runs;
begin
    if p_action is null or p_action not in ('current','refresh','phase','send','hold') then return false; end if;
    if p_action='phase' then
        if p_phase is null or p_phase not between 2 and 4 then return false; end if;
        perform from private.personality_jobs j join private.campus_profile_runs a using(user_id)
            where a.ticket=p_ticket for update of j;
    end if;
    select * into r from private.campus_profile_runs where ticket=p_ticket for update;
    if not found then return false; end if;
    if p_action='hold' then
        update private.campus_profile_runs set ticket=null,expires=null,state='held' where ticket=p_ticket;
        return true;
    end if;
    if not private.campus_profile_current(p_ticket) then return false; end if;
    if p_action='send' then
        if r.calls>=r.call_limit or r.pinned is distinct from
          encode(sha256(convert_to(private.campus_profile_payload(r)::text,'UTF8')),'hex')
        then return false; end if;
        update private.campus_profile_runs set calls=calls+1
          where ticket=p_ticket and expires>clock_timestamp() and authorized_until>clock_timestamp();
        return found;
    elsif p_action='phase' then
        update private.personality_jobs set story_phase=greatest(story_phase,p_phase)
          where user_id=r.user_id and completed_at is null;
        return found;
    elsif p_action='refresh' then
        update private.campus_profile_runs set expires=clock_timestamp()+interval '120 seconds'
          where ticket=p_ticket and expires>clock_timestamp();
        return found;
    end if;
    return true;
end $$;

create function private.campus_profile_complete(p_ticket uuid,p_result jsonb)
returns boolean language plpgsql security definer set search_path='' set timezone='UTC' as $$
declare
    r private.campus_profile_runs;
    who uuid;
    digest text := p_result->>'digest';
    provider text := p_result->>'provider';
    expected_model text;
begin
    select user_id into who from private.campus_profile_runs where ticket=p_ticket;
    if not found then return false; end if;
    perform from public.source_connections where user_id=who and source<>'user' order by source for update;
    perform from private.personality_jobs where user_id=who for update;
    select * into r from private.campus_profile_runs where ticket=p_ticket for update;
    if not found or not private.campus_profile_current(p_ticket) or r.calls<1
       or (r.user_id::text,r.import_id::text,r.revision,private.personality_card_selection())
          is distinct from (p_result->>'owner',p_result->>'import_id',p_result->>'revision',p_result->>'selection')
       or r.pinned is distinct from encode(sha256(convert_to(private.campus_profile_payload(r)::text,'UTF8')),'hex')
       or digest is null or digest !~ '^[a-f0-9]{64}$'
       or not exists(select from public.summary_distilled_records d where d.user_id=who
              and d.source='chatgpt' and d.data_type='personality_v4' and d.item_id='current'
              and d.removed_at is null and d.extra->>'import_id'=r.import_id::text
              and coalesce(d.extra->>'provider','chatgpt')=provider
              and encode(sha256(convert_to(d.detail,'UTF8')),'hex')=p_result->>'detail_sha256')
    then return false; end if;
    -- The assistant supplying the import is separate from the investigator.
    -- The latter labels every published claim and sealed question receipt.
    expected_model := case r.pipeline when 'campus-v1' then 'gpt-6.2-sol'
                                      when 'campus-us-sol61' then 'gpt-6.1-sol' end;
    if expected_model is null or jsonb_typeof(p_result->'claims') is distinct from 'array'
            or jsonb_typeof(p_result->'questions') is distinct from 'array'
    then return false; end if;
    if exists(select from jsonb_array_elements(p_result->'claims') as a(c)
               where c->>'model' is distinct from expected_model)
       or exists(select from jsonb_array_elements(p_result->'questions') as a(q)
                  where q#>>'{provenance,model}' is distinct from expected_model)
    then return false; end if;
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    insert into public.distilled_records
        (user_id,source,data_type,item_id,name,creator,detail,extra,collected_at,distilled_at)
        values(who,'chatgpt','personality_result','current','Analysis complete','','',
            jsonb_build_object('import_id',r.import_id::text,'prediction_sha256',digest,'provider',provider),now(),now());
    update private.personality_jobs set completed_at=clock_timestamp(),story_phase=4
        where user_id=who and completed_at is null and revision=private.personality_revision(who);
    if not found then raise exception 'profile-superseded'; end if;
    if private.replace_personality_questions(who,r.import_id,r.revision,p_result->'questions',digest) is not true
        then raise exception 'profile-questions'; end if;
    update private.personality_concept_aliases a set concept_key=t.value
        from jsonb_each_text(p_result->'aliases') t
        where a.user_id=who and a.concept_key=t.key and a.concept_key<>t.value;
    if private.publish_personality_question_evidence(who,r.import_id,p_result->'evidence') is not true
        then raise exception 'profile-evidence'; end if;
    if private.publish_personality_claims(who,r.import_id,r.revision,digest,p_result->'claims',
         array(select jsonb_array_elements_text(p_result->'withheld'))) is not true
        then raise exception 'profile-claims'; end if;
    if p_result#>>'{origin,city}' is not null then
        update private.personality_claim_reports
           set origin_city=p_result#>>'{origin,city}',origin_country=p_result#>>'{origin,country}'
         where (user_id,import_id,revision,prediction_sha256)=(who,r.import_id,r.revision,digest);
        if not found then raise exception 'profile-origin'; end if;
    end if;
    update private.campus_profile_runs set state='complete',ticket=null,expires=null,receipt=digest
        where ticket=p_ticket and authorized_until>clock_timestamp() and expires>clock_timestamp();
    if not found then raise exception 'profile-expired'; end if;
    return true;
end $$;

revoke all on function private.campus_profile_reset(),private.campus_profile_eligible(private.campus_profile_runs),
    private.campus_profile_current(uuid),private.campus_profile_payload(private.campus_profile_runs),
    private.campus_profile_take(text),private.campus_profile_guard(uuid,text,integer),
    private.campus_profile_complete(uuid,jsonb) from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function private.campus_profile_take(text),private.campus_profile_guard(uuid,text,integer),
    private.campus_profile_complete(uuid,jsonb) to written_profile_worker;
commit;
