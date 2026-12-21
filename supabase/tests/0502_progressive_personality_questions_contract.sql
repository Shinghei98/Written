-- Disposable database only. Synthetic rows, no worker or cloud calls.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    stamp timestamptz := now() - interval '1 minute';
    rev text;
    prior text;
    digest text := repeat('f',64);
    a jsonb := jsonb_build_object('id','Q'||repeat('a',24),'question','Have you ever visited Oslo?');
    b jsonb := jsonb_build_object('id','Q'||repeat('b',24),'question','Have you ever studied pottery?');
    c jsonb := jsonb_build_object('id','Q'||repeat('c',24),'question','Have you ever made bread?');
    first_card text;
    stale_card text;
    latest_card text;
begin
    if has_function_privilege('authenticated','private.replace_personality_questions(uuid,uuid,text,jsonb,text)','execute')
       or has_table_privilege('authenticated','private.personality_questions','select,insert,update,delete')
       or has_table_privilege('authenticated','public.personality_question_signals','insert,update,delete')
       or has_table_privilege('anon','public.personality_question_signals','select')
    then raise exception 'Unexpected access'; end if;

    insert into auth.users(id,email) values
        (who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source,connected_at,last_distilled_at)
    values (who,'chatgpt',stamp,stamp);
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_v4','current','Synthetic reply',
            jsonb_build_object('import_id',reply,'provider','chatgpt'),stamp,stamp);
    rev := private.personality_revision(who);
    if private.replace_personality_questions(who,reply,rev,'[]',null)
    then raise exception 'Missing marker accepted'; end if;
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not private.replace_personality_questions(who,reply,rev,jsonb_build_array(a,b,a),null)
       or exists (select from private.personality_jobs where user_id=who)
    then raise exception 'Early queue needs a job'; end if;

    perform set_config('request.jwt.claim.sub',other::text,true);
    set local role authenticated;
    if exists (select from api.personality_questions(reply))
       or exists (select from public.personality_question_signals where user_id=who)
    then raise exception 'Cross-account access'; end if;
    perform set_config('request.jwt.claim.sub',who::text,true);
    if (select count(*) from api.personality_questions(reply)) <> 2
       or not exists (select from public.personality_question_signals where user_id=who and import_id=reply)
    then raise exception 'Missing signal or duplicate question'; end if;
    select id into strict first_card from api.personality_questions(reply) where "position"=1;
    select id into strict stale_card from api.personality_questions(reply) where "position"=2;
    if not api.answer_personality_question(reply,first_card,false)
    then raise exception 'First answer rejected'; end if;
    if not api.answer_personality_question(reply,first_card,false)
       or api.answer_personality_question(reply,first_card,true)
    then raise exception 'Answer retry was unsafe'; end if;
    reset role;

    if not private.enqueue_personality_analysis(who,reply)
    then raise exception 'Job refused'; end if;
    prior := rev;
    insert into public.source_connections(user_id,source) values (who,'steam');
    rev := private.personality_revision(who);
    if rev = prior or exists (select from api.personality_questions(reply))
       or private.replace_personality_questions(who,reply,prior,jsonb_build_array(b),null)
    then raise exception 'Revisions confused'; end if;
    if not private.replace_personality_questions(who,reply,rev,jsonb_build_array(b,c,a),null)
    then raise exception 'Refreshed preview refused'; end if;
    if not private.enqueue_personality_analysis(who,reply)
    then raise exception 'Refreshed job refused'; end if;
    if api.answer_personality_question(reply,stale_card,true)
    then raise exception 'Stale answer accepted'; end if;
    if (select count(*) from api.personality_questions(reply)) <> 2
    then raise exception 'Earlier answer was forgotten or new preview cleared'; end if;
    select id into strict latest_card from api.personality_questions(reply) where "position"=1;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',reply,'prediction_sha256',digest),now(),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if not private.replace_personality_questions(who,reply,rev,jsonb_build_array(a,b),digest)
       or private.replace_personality_questions(who,reply,rev,'[]',null)
       or private.replace_personality_questions(who,reply,rev,'[]',repeat('d',64))
    then raise exception 'Invalid completion binding'; end if;
    if (select count(*) from api.personality_questions(reply)) <> 1
    then raise exception 'Obsolete card survived'; end if;
    if not api.answer_personality_question(reply,latest_card,true)
    then raise exception 'Unchanged card failed'; end if;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists (select from private.personality_questions where user_id=who)
       or exists (select from public.personality_question_signals where user_id=who)
    then raise exception 'Queue survived disconnection'; end if;
end;
$test$;
rollback;
