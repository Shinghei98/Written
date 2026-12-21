-- Run on a disposable database after 0500. No external worker or real files.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    replacement uuid := gen_random_uuid();
    capture uuid := gen_random_uuid();
    stamp timestamptz := now() - interval '4 minutes';
    file_name text := who::text || '/' || repeat('a',32) || '.jpg';
    original private.personality_jobs%rowtype;
    rev text;
begin
    if has_function_privilege('anon','api.request_personality_analysis(uuid)','execute')
        or not has_function_privilege('authenticated','api.request_personality_analysis(uuid)','execute')
        or has_function_privilege('authenticated','private.enqueue_personality_analysis(uuid,uuid)','execute')
        or has_function_privilege('authenticated','private.personality_revision(uuid)','execute')
        or has_table_privilege('authenticated','private.personality_jobs','select,insert,update,delete')
        or has_table_privilege('anon','private.personality_jobs','select,insert,update,delete')
    then raise exception 'Unexpected job access'; end if;

    insert into auth.users(id,email) values
        (who, who::text||'@example.invalid'), (other, other::text||'@example.invalid');
    insert into public.source_connections(user_id,source,connected_at,last_distilled_at,record_count)
    values (who,'chatgpt',stamp,stamp,1), (who,'photos',stamp,stamp,1), (who,'twitter',stamp,stamp,1);
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_v4','current','["e01",null,null,null,"chat","Synthetic fixture"]',
            jsonb_build_object('import_id',reply,'provider','claude'),stamp,stamp);
    if private.enqueue_personality_analysis(who,reply)
    then raise exception 'Missing marker accepted'; end if;
    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',who::text||'/internal-import.json',who::text,'1'),
        ('library-photos',who::text||'/manifest.json',who::text,'1'),
        ('library-photos',file_name,who::text,'1');
    insert into public.x_replay_archives(user_id,run_id,captured_at,account_id,username,report)
    values (who,capture,stamp,'12001','fixture','{}');
    insert into public.x_replay_archive_pages
    values (who,capture,'likes',1,1,'{"data":[{"id":"12002"}]}',array['12002'],array['12001']);

    perform set_config('request.jwt.claim.sub',other::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',other,'role','authenticated')::text,true);
    set local role authenticated;
    if api.request_personality_analysis(reply) then raise exception 'Other account accepted'; end if;
    perform set_config('request.jwt.claim.sub',who::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',who,'role','authenticated')::text,true);
    if api.request_personality_analysis(replacement) or api.request_personality_analysis(null)
    then raise exception 'Stale or null reply accepted'; end if;
    if api.request_personality_analysis(reply) is not true then raise exception 'Current reply refused'; end if;
    reset role;
    select * into strict original from private.personality_jobs where user_id=who;
    if original.ready_at <> now() or original.completed_at is not null or original.import_id <> reply
       or original.revision !~ '^[0-9a-f]{64}$'
    then raise exception 'Backfill not immediately ready'; end if;

    -- Clock display, repeated marker writes and the withheld self-report never
    -- invalidate the evidence. A duplicate must not touch a completed job.
    set local timezone = 'America/New_York';
    update storage.objects set version='2' where bucket_id='library-photos'
        and name in (who::text||'/internal-import.json',who::text||'/manifest.json');
    insert into public.source_connections(user_id,source) values(who,'user')
        on conflict (user_id,source) do update set last_distilled_at=now();
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_result','current',
        jsonb_build_object('import_id',reply,'provider','claude','prediction_sha256',repeat('a',64)),now(),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if not private.enqueue_personality_analysis(who,reply) or private.personality_revision(who) <> original.revision
    then raise exception 'Duplicate failed'; end if;
    if not exists (select from private.personality_jobs where user_id=who and completed_at=now()
                   and ready_at=original.ready_at and revision=original.revision)
       or not exists (select from public.summary_distilled_records where user_id=who
                      and data_type='personality_result' and removed_at is null)
    then raise exception 'Duplicate request reset completion'; end if;

    insert into public.source_connections(user_id,source,connected_at,last_distilled_at)
    values (who,'steam',now(),now());
    if not private.enqueue_personality_analysis(who,reply) then raise exception 'Refresh refused'; end if;
    if not exists (select from private.personality_jobs where user_id=who and completed_at is null
                   and ready_at=now()+interval '30 seconds' and revision<>original.revision)
       or not exists (select from public.summary_distilled_records where user_id=who
                      and data_type='personality_result' and removed_at is not null)
       or (select count(*) from public.distilled_records where user_id=who and data_type='personality_result')<>2
       or (select last_distilled_at from public.source_connections where user_id=who and source='chatgpt')<>stamp
    then raise exception 'Refresh did not debounce and append exactly one removal'; end if;

    rev := private.personality_revision(who);
    update public.x_replay_archive_pages set raw_body='{"data":[{"id":"12002","text":"edit"}]}'
      where user_id=who;
    if private.personality_revision(who)=rev then raise exception 'Missed same-count X edit'; end if;
    rev := private.personality_revision(who);
    update storage.objects set version='2' where bucket_id='library-photos' and name=file_name;
    if private.personality_revision(who)=rev then raise exception 'Missed JPEG replacement'; end if;
    rev := private.personality_revision(who);
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',who::text||'/recall-consent.json',who::text,'1');
    if private.personality_revision(who)=rev then raise exception 'Missed decision'; end if;
    rev := private.personality_revision(who);
    update storage.objects set version='2' where bucket_id='library-photos' and name=who::text||'/recall-consent.json';
    if private.personality_revision(who)=rev then raise exception 'Missed decision revision'; end if;

    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values (who,'chatgpt','personality_v4','current','["e01",null,null,null,"chat","New fixture"]',
            jsonb_build_object('import_id',replacement),now());
    if private.enqueue_personality_analysis(who,reply) or not private.enqueue_personality_analysis(who,replacement)
    then raise exception 'Current import check failed'; end if;
    if not exists (select from private.personality_jobs where user_id=who and import_id=replacement)
    then raise exception 'Job not replaced'; end if;
    update auth.users set banned_until=now()+interval '1 hour' where id=who;
    if private.enqueue_personality_analysis(who,replacement) then raise exception 'Ineligible owner accepted'; end if;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists (select from private.personality_jobs where user_id=who)
    then raise exception 'Job survived disconnect'; end if;
end;
$test$;
rollback;
