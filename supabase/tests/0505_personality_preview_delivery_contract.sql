-- Synthetic rows and a transactional guard against photo scans. Run only
-- on a disposable database. No worker, network or stored media required.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    preview text;
    full_rev text;
    digest text := repeat('d',64);
    first_card text;
    second_card text;
    last_card text;
    a jsonb := jsonb_build_object('id','Q'||repeat('1',24),'question','Have you ever made bread?',
                                  'sources',jsonb_build_array('chatgpt'));
    b jsonb := jsonb_build_object('id','Q'||repeat('2',24),'question','Have you ever visited Oslo?',
                                  'sources',jsonb_build_array('chatgpt'));
    c jsonb := jsonb_build_object('id','Q'||repeat('3',24),'question','Have you ever studied pottery?');
    full_function text := pg_get_functiondef('private.personality_revision(uuid)'::regprocedure);
begin
    insert into auth.users(id,email) values (who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values (who,'chatgpt'),(who,'photos');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values (who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not api.request_personality_analysis(reply) then raise exception 'Enqueue failed'; end if;
    if not exists (
        select from private.personality_jobs where user_id=who and ready_at > now() and completed_at is null)
    then raise exception 'Expected a job in the quiet period'; end if;
    preview := private.personality_preview_revision(who);
    full_rev := private.personality_revision(who);
    if not private.replace_personality_questions(who,reply,full_rev,jsonb_build_array(c),null)
    then raise exception 'First full batch failed'; end if;
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',who::text||'/'||repeat('a',32)||'.jpg',who::text,'1');

    -- A partial batch may supersede a stale mixed batch while queued.
    -- Make the test independent of machine speed and library size.
    execute $guard$
        create or replace function private.personality_revision(p_owner uuid) returns text
        language plpgsql stable strict security invoker set search_path = '' as $body$
        begin raise exception 'Preview waited for photo inventory'; end;
        $body$
    $guard$;
    if not private.replace_personality_questions(who,reply,preview,jsonb_build_array(a,b),null)
    then raise exception 'Active job blocked preview'; end if;
    select id into strict first_card from api.personality_questions(reply) where "position"=1;
    select id into strict second_card from api.personality_questions(reply) where "position"=2;
    if not api.answer_personality_question(reply,first_card,false)
    then raise exception 'First swipe failed'; end if;
    update public.source_connections set last_distilled_at=now() where user_id=who and source='photos';
    if not private.replace_personality_questions(who,reply,preview,jsonb_build_array(b,a),null)
    then raise exception 'Photo change blocked next batch'; end if;

    -- A new authenticated read rebuilds the deck from outstanding cards.
    set local role authenticated;
    perform set_config('request.jwt.claim.sub',other::text,true);
    if exists (select from api.personality_questions(reply))
       or api.answer_personality_question(reply,second_card,true)
    then raise exception 'Foreign session reached preview'; end if;
    perform set_config('request.jwt.claim.sub',who::text,true);
    select id into strict last_card from api.personality_questions(reply);
    if last_card <> second_card or not api.answer_personality_question(reply,first_card,false)
       or api.answer_personality_question(reply,first_card,true)
    then raise exception 'Retry or resume changed preview answers'; end if;
    reset role;
    update auth.users set banned_until=now() + interval '1 hour' where id=who;
    if exists (select from api.personality_questions(reply))
       or api.answer_personality_question(reply,second_card,true)
       or private.replace_personality_questions(who,reply,preview,jsonb_build_array(a),null)
    then raise exception 'Preview ignored account eligibility'; end if;
    update auth.users set banned_until=null where id=who;
    execute full_function;
    if has_function_privilege('authenticated','private.personality_question_scope(uuid,uuid,text)','execute')
       or has_function_privilege('anon','private.personality_question_scope(uuid,uuid,text)','execute')
    then raise exception 'Preview scope exposed'; end if;

    if not api.request_personality_analysis(reply) then raise exception 'Refresh failed'; end if;
    full_rev := private.personality_revision(who);
    update private.personality_jobs set completed_at=now() where user_id=who;
    if exists (select from api.personality_questions(reply))
       or api.answer_personality_question(reply,second_card,true)
       or private.replace_personality_questions(who,reply,preview,jsonb_build_array(a,b),null)
    then raise exception 'Missing receipt reopened a completed job'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    if not private.replace_personality_questions(who,reply,full_rev,jsonb_build_array(c,b,a),digest)
       or not api.answer_personality_question(reply,second_card,true)
       or not api.answer_personality_question(reply,first_card,false)
       or api.answer_personality_question(reply,first_card,true)
    then raise exception 'Pending swipe or acknowledged answer lost on sealing'; end if;
    select id into strict last_card from api.personality_questions(reply) where question=c->>'question';
    if (select count(*) from api.personality_questions(reply)) <> 1
       or not api.answer_personality_question(reply,last_card,false)
    then raise exception 'Final swipe failed'; end if;
    if exists (select from api.personality_questions(reply))
       or (select count(*) from private.personality_questions where user_id=who and answer is not null) <> 3
    then raise exception 'Reopened deck did not finish exactly once'; end if;
end;
$test$;
rollback;
