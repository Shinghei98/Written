-- Synthetic jobs, rolled back including all current-report rows.
begin;
do $test$
declare
    owner_id uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    report_id uuid := gen_random_uuid();
    row_status record;
begin
    insert into auth.users(id,email) values(owner_id,owner_id::text||'@example.invalid'),
                                            (other_id,other_id::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(owner_id,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,name,extra,collected_at)
    values(owner_id,'chatgpt','personality_v4','current','ChatGPT',
           jsonb_build_object('import_id',report_id,'provider','chatgpt'),now());
    insert into private.personality_jobs(user_id,import_id,revision,ready_at)
    values(owner_id,report_id,repeat('a',64),now());
    perform set_config('request.jwt.claim.sub',owner_id::text,true);
    set local role authenticated;
    select * into strict row_status from api.personality_story_status(report_id);
    if (row_status.phase,row_status.completed) is distinct from (1::smallint,false)
       or row_status.provider <> 'chatgpt' then raise exception 'Wrong starting state'; end if;
    if exists(select from api.personality_story_status(gen_random_uuid())) then raise exception 'Wrong import'; end if;
    perform set_config('request.jwt.claim.sub',other_id::text,true);
    if exists(select from api.personality_story_status(report_id)) then raise exception 'Cross-account read'; end if;
    reset role;
    update private.personality_jobs set story_phase=4 where user_id=owner_id;
    update private.personality_jobs set story_phase=2 where user_id=owner_id and story_phase<2;
    perform set_config('request.jwt.claim.sub',owner_id::text,true);
    select * into strict row_status from api.personality_story_status(report_id);
    if (row_status.phase,row_status.completed) is distinct from (4::smallint,false) then raise exception 'Premature completion or retreat'; end if;
    update private.personality_jobs set revision=repeat('b',64) where user_id=owner_id;
    select * into strict row_status from api.personality_story_status(report_id);
    if row_status.phase<>1 or row_status.revision<>repeat('b',64) then raise exception 'Reused old milestone'; end if;
    update private.personality_jobs set story_phase=4,completed_at=now() where user_id=owner_id;
    if (select completed from api.personality_story_status(report_id)) then raise exception 'Missing receipt accepted'; end if;
    update private.personality_jobs set completed_at=null where user_id=owner_id;
    if (select phase from api.personality_story_status(report_id))<>1 then raise exception 'Repair did not reset'; end if;
end;
$test$;
rollback;
