-- Synthetic fixtures only. Run on a disposable database.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    next_reply uuid := gen_random_uuid();
    preview text;
    digest text := repeat('d',64);
    a jsonb := jsonb_build_object('id','Q'||repeat('1',24),'question','Do you like pottery?',
                                  'sources',jsonb_build_array('chatgpt'));
    b jsonb := jsonb_build_object('id','Q'||repeat('2',24),'question','Do you like stoneware?',
                                  'sources',jsonb_build_array('chatgpt'),'skip_if_yes',jsonb_build_array(a->>'id'));
    c jsonb := jsonb_build_object('id','Q'||repeat('3',24),'question','Do you like stoneware bowls?',
                                  'sources',jsonb_build_array('chatgpt'),'skip_if_yes',jsonb_build_array(a->>'id',b->>'id'));
    d jsonb := jsonb_build_object('id','Q'||repeat('4',24),'question','Have you ever fired a kiln?',
                                  'sources',jsonb_build_array('chatgpt'));
    root_token text;
    child_token text;
    leaf_token text;
    independent_token text;
    neutral_stamp timestamptz;
    invalid jsonb;
begin
    if has_function_privilege('anon','api.personality_questions(uuid)','execute')
       or has_function_privilege('anon','api.neutral_personality_question(uuid,text)','execute')
       or has_function_privilege('authenticated','private.record_personality_response(uuid,text,boolean)','execute')
       or has_function_privilege('authenticated','private.replace_personality_questions(uuid,uuid,text,jsonb,text)','execute')
       or has_table_privilege('authenticated','private.personality_questions','select,insert,update,delete')
    then raise exception 'Question privileges widened'; end if;

    -- Intentionally reuse the import UUID across two accounts.
    insert into auth.users(id,email) values (who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values (who,'chatgpt'),(other,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    select u,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now()
      from unnest(array[who,other]) u;
    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',u::text||'/internal-import.json',u::text,'1' from unnest(array[who,other]) u;
    perform set_config('request.jwt.claim.sub',who::text,true);
    preview := private.personality_preview_revision(who);
    if not private.replace_personality_questions(who,reply,preview,jsonb_build_array(a,b,c,d),null)
    then raise exception 'Preview rejected'; end if;

    -- A currently pending row dropped from the payload cannot become a parent.
    for invalid in select value from jsonb_array_elements(jsonb_build_array(
        jsonb_build_array(b),
        jsonb_build_array(b,a),
        jsonb_build_array(a,b || jsonb_build_object('skip_if_yes',jsonb_build_array(b->>'id'))),
        jsonb_build_array(a || jsonb_build_object('skip_if_yes',jsonb_build_array(b->>'id')),b),
        jsonb_build_array(a,b || jsonb_build_object('skip_if_yes',jsonb_build_array(a->>'id',a->>'id'))),
        jsonb_build_array(a,b || '{"skip_if_yes":[null]}'::jsonb),
        jsonb_build_array(a,b || '{"skip_if_yes":null}'::jsonb),
        jsonb_build_array(a,b || '{"skip_if_yes":"invalid"}'::jsonb)
    )) loop
        if private.replace_personality_questions(who,reply,preview,invalid,null)
        then raise exception 'Invalid dependency accepted'; end if;
    end loop;

    set local role authenticated;
    select id into strict root_token from api.personality_questions(reply) where "position"=1;
    select id into strict child_token from api.personality_questions(reply) where "position"=2;
    select id into strict leaf_token from api.personality_questions(reply) where "position"=3;
    select id into strict independent_token from api.personality_questions(reply) where "position"=4;
    if root_token = a->>'id'
       or (select skip_if_yes from api.personality_questions(reply) where id=leaf_token)
            is distinct from array[root_token,child_token]
       or (select skip_if_yes from api.personality_questions(reply) where id=independent_token)
            is distinct from '{}'::text[]
    then raise exception 'Preview dependencies are not scoped tap tokens'; end if;
    if not api.answer_personality_question(reply,root_token,true)
       or not api.answer_personality_question(reply,root_token,true)
    then raise exception 'First answer or retry failed'; end if;
    if (select array_agg(id) from api.personality_questions(reply)) is distinct from array[independent_token]
       or api.answer_personality_question(reply,child_token,false)
       or api.answer_personality_question(reply,leaf_token,true)
       or api.neutral_personality_question(reply,child_token)
       or api.neutral_personality_question(reply,root_token)
    then raise exception 'Redundant descendants still accessible'; end if;
    reset role;

    -- A later review may find independent evidence for an unchanged card.
    if not private.replace_personality_questions(who,reply,preview,jsonb_build_array(a,b - 'skip_if_yes',c,d),null)
    then raise exception 'Link-only update rejected'; end if;
    if (select array_agg(id order by "position") from api.personality_questions(reply))
        is distinct from array[child_token,independent_token]
    then raise exception 'Independent question did not return with its token'; end if;

    -- An already answered parent need not be repeated when the full deck arrives.
    if not api.request_personality_analysis(reply) then raise exception 'Enqueue failed'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if not private.replace_personality_questions(who,reply,private.personality_revision(who),
                                                  jsonb_build_array(b,c,d),digest)
    then raise exception 'Retained parent rejected'; end if;
    if (select array_agg(id) from api.personality_questions(reply)) is distinct from array[independent_token]
       or (select count(*) from private.personality_questions where user_id=who and answer is null) <> 3
       or not api.answer_personality_question(reply,independent_token,true)
    then raise exception 'Sealing lost a swipe, invented an answer or resurrected a card'; end if;

    perform set_config('request.jwt.claim.sub',other::text,true);
    preview := private.personality_preview_revision(other);
    if private.replace_personality_questions(other,reply,preview,jsonb_build_array(b),null)
       or not private.replace_personality_questions(other,reply,preview,jsonb_build_array(a,b,c),null)
    then raise exception 'Owner isolation failed'; end if;
    select id into strict root_token from api.personality_questions(reply) where "position"=1;
    select id into strict child_token from api.personality_questions(reply) where "position"=2;
    if not api.answer_personality_question(reply,root_token,false)
    then raise exception 'Negative answer failed'; end if;
    if (select count(*) from api.personality_questions(reply)) <> 2
       or not api.answer_personality_question(reply,child_token,true)
    then raise exception 'Negative answer suppressed a narrower choice'; end if;
    if exists (select from api.personality_questions(reply))
    then raise exception 'Narrower positive answer did not hide its follow-up'; end if;

    -- A new set of subjects has its own links. Reuse of a known subject
    -- across imports is covered separately by the history contract.
    a := a || jsonb_build_object('id','Q'||repeat('5',24),'question','Do you like hiking?');
    b := b || jsonb_build_object('id','Q'||repeat('6',24),'question','Do you like day hikes?',
                                 'skip_if_yes',jsonb_build_array(a->>'id'));
    c := c || jsonb_build_object('id','Q'||repeat('7',24),'question','Do you like local day hikes?',
                                 'skip_if_yes',jsonb_build_array(a->>'id',b->>'id'));
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (other,'chatgpt','personality_v4','current','New reply',jsonb_build_object('import_id',next_reply),
            now(),now() + interval '1 second');
    if private.replace_personality_questions(other,next_reply,preview,jsonb_build_array(c),null)
       or not private.replace_personality_questions(other,next_reply,preview,jsonb_build_array(a,b,c),null)
    then raise exception 'Wrong import accepted or next import rejected'; end if;
    if (select count(*) from api.personality_questions(next_reply)) <> 3
       or exists (select from api.personality_questions(reply))
    then raise exception 'Previous answers or links leaked across imports'; end if;

    -- A neutral swipe is final for this card. It makes no factual assertion.
    set local role authenticated;
    select id into strict root_token from api.personality_questions(next_reply) where "position"=1;
    select id into strict child_token from api.personality_questions(next_reply) where "position"=2;
    perform set_config('request.jwt.claim.sub',who::text,true);
    if api.neutral_personality_question(next_reply,root_token)
    then raise exception 'Foreign neutral accepted'; end if;
    perform set_config('request.jwt.claim.sub',other::text,true);
    if api.neutral_personality_question(reply,root_token)
       or api.answer_personality_question(next_reply,root_token,null)
    then raise exception 'Stale neutral or missing boolean accepted'; end if;
    if not api.neutral_personality_question(next_reply,root_token)
       or api.answer_personality_question(next_reply,root_token,false)
       or api.answer_personality_question(next_reply,root_token,true)
    then raise exception 'Neutral failed or was overwritten'; end if;
    if (select count(*) from api.personality_questions(next_reply)) <> 2
       or (select skip_if_yes from api.personality_questions(next_reply) where id=child_token)
            is distinct from '{}'::text[]
    then raise exception 'Neutral suppressed a child or leaked an answered parent'; end if;
    reset role;
    select neutral_at into strict neutral_stamp from private.personality_questions
     where user_id=other and card_id=root_token and answer is null and answered_at is null;
    if neutral_stamp is null then raise exception 'Neutral was lost'; end if;

    -- Omit the neutral parent in the next delivery, then seal with it included.
    if not private.replace_personality_questions(other,next_reply,preview,jsonb_build_array(b,c),null)
       or not api.request_personality_analysis(next_reply)
    then raise exception 'Neutral was not retained'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values (other,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',next_reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=other;
    if not private.replace_personality_questions(other,next_reply,private.personality_revision(other),
                                                  jsonb_build_array(a,b,c),digest)
       or not api.neutral_personality_question(next_reply,root_token)
       or not api.neutral_personality_question(next_reply,child_token)
    then raise exception 'Neutral acknowledgement lost at seal'; end if;
    if (select count(*) from api.personality_questions(next_reply)) <> 1
       or (select neutral_at from private.personality_questions where user_id=other and card_id=root_token)
            is distinct from neutral_stamp
    then raise exception 'Neutral retry changed history'; end if;
    insert into public.source_connections(user_id,source) values (other,'steam');
    if not api.request_personality_analysis(next_reply)
    then raise exception 'Revision refresh failed'; end if;
    if (select count(*) from private.personality_questions where user_id=other and neutral_at is not null) <> 2
    then raise exception 'Revision change discarded neutral responses'; end if;
end;
$test$;
rollback;
