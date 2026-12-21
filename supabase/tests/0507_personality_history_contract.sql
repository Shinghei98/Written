-- Disposable synthetic data. Exercise the same build 79 RPCs on both sides
-- of a new import, a wording change and the handoff to a sealed report.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    first uuid := gen_random_uuid();
    second uuid := gen_random_uuid();
    preview text;
    digest text := repeat('a',64);
    cards jsonb;
    next_cards jsonb;
    tokens text[];
    stale text;
    retry text;
    pending text;
    original_time timestamptz;
    privilege_table text;
begin
    foreach privilege_table in array array[
        'private.personality_response_history', 'private.personality_concept_aliases',
        'private.personality_question_deferrals'
    ] loop
        if has_table_privilege('anon',privilege_table,'select,insert,update,delete')
           or has_table_privilege('authenticated',privilege_table,'select,insert,update,delete')
        then raise exception 'Private question data exposed'; end if;
    end loop;
    if has_function_privilege('anon','private.visible_personality_questions(uuid,uuid)','execute')
       or has_function_privilege('authenticated','private.visible_personality_questions(uuid,uuid)','execute')
    then raise exception 'Private queue helper exposed'; end if;
    insert into auth.users(id,email) values
        (who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values (who,'chatgpt'),(other,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    select u,'chatgpt','personality_v4','current','Synthetic reply',
           jsonb_build_object('import_id',first),now(),now()-interval '2 minutes'
      from unnest(array[who,other]) u;
    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',u::text||'/internal-import.json',u::text,'1' from unnest(array[who,other]) u;
    perform set_config('request.jwt.claim.sub',who::text,true);
    preview := private.personality_preview_revision(who);
    select jsonb_agg(jsonb_build_object('id','Q'||repeat(i,24),'question',wording,
                    'concept_key','C'||repeat(i,32),'sources',jsonb_build_array('chatgpt')) order by i)
      into cards from (values
        ('1','Do you like jazz?'), ('2','Do you like climbing?'), ('3','Do you like poetry?'),
        ('4','Have you ever been to Bergen?'), ('5','Do you like cycling?')
      ) as t(i,wording);
    -- Older workers can publish a question before its concept is available.
    cards := jsonb_set(cards,'{3}',(cards->3)-'concept_key');
    if private.replace_personality_questions(who,first,preview,
            jsonb_build_array((cards->0)||'{"concept_key":"bad"}'::jsonb),null)
       or not private.replace_personality_questions(who,first,preview,cards,null)
    then raise exception 'Invalid concept accepted or legacy preview blocked'; end if;

    set local role authenticated;
    select array_agg(id order by "position") into tokens from api.personality_questions(first);
    if cardinality(tokens) is distinct from 5
       or exists (select from api.personality_questions(first) q
                   where to_jsonb(q)-array['id','position','question','skip_if_yes'] <> '{}'::jsonb)
    then raise exception 'Wrong preview size or extra private fields'; end if;
    if not api.answer_personality_question(first,tokens[1],true)
       or not api.answer_personality_question(first,tokens[2],false)
       or not api.neutral_personality_question(first,tokens[3])
       or not api.answer_personality_question(first,tokens[4],false)
    then raise exception 'Initial responses refused'; end if;
    reset role;
    select answered_at into strict original_time from private.personality_response_history
     where user_id=who and import_id=first and question_id=cards->0->>'id' and response='yes';
    if original_time is null or not api.answer_personality_question(first,tokens[1],true)
       or not api.neutral_personality_question(first,tokens[3])
       or api.answer_personality_question(first,tokens[1],false)
       or api.answer_personality_question(first,tokens[3],true)
       or (select array_agg(response order by question_id) from private.personality_response_history
            where user_id=who) is distinct from array['yes','no','neutral','no']
    then raise exception 'Retry changed an answer or recorded a pending row'; end if;

    -- The same import and concept identifiers on another account are independent.
    perform set_config('request.jwt.claim.sub',other::text,true);
    if not private.replace_personality_questions(other,first,private.personality_preview_revision(other),cards,null)
    then raise exception 'Second owner preview rejected'; end if;
    if (select count(*) from api.personality_questions(first))<>5
       or api.answer_personality_question(first,tokens[1],true)
    then raise exception 'Cross-owner suppression or tap accepted'; end if;
    select id into strict pending from api.personality_questions(first) where "position"=1;
    if not api.answer_personality_question(first,pending,false)
    then raise exception 'Independent answer refused'; end if;

    -- The catalog resolves the old jazz label to the new concept. The two
    -- other preference questions have new wording but unchanged concept keys.
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,cards->0->>'id','C'||repeat('a',32))
    on conflict(user_id,question_id) do update set concept_key=excluded.concept_key;
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_v4','current','Synthetic replacement',
            jsonb_build_object('import_id',second),now(),now());
    if not api.request_personality_analysis(second)
    then raise exception 'New import refused'; end if;
    preview := private.personality_preview_revision(who);
    select jsonb_agg(jsonb_build_object('id','Q'||repeat(i,24),'question',wording,
               'concept_key','C'||repeat(k,32),'sources',jsonb_build_array('chatgpt'),
               'skip_if_yes',case when parent is null then '[]'::jsonb
                                  else jsonb_build_array('Q'||repeat(parent,24)) end) order by i)
      into next_cards from (values
        ('6','a','Do you like jazz music?',null), ('7','2','Do you like rock climbing?',null),
        ('8','3','Do you like reading poetry?',null), ('9','9','Do you like local jazz nights?','6'),
        ('a','b','Do you like indoor climbing?','7'), ('b','c','Do you like haiku?','8'),
        ('c','d','Have you ever tried climbing?',null), ('d','d','Have you ever gone climbing?',null)
      ) as t(i,k,wording,parent);
    next_cards := next_cards || jsonb_build_array(cards->3,cards->4);
    if not private.replace_personality_questions(who,second,preview,next_cards,null)
       or exists(select from api.personality_questions(first))
       or api.answer_personality_question(first,tokens[5],true)
    then raise exception 'Import replacement failed to retire old tokens'; end if;
    if (select array_agg("position" order by "position") from api.personality_questions(second))
        is distinct from array[5,6,7,10]
       or exists(select from api.personality_questions(second) where cardinality(skip_if_yes)>0)
    then raise exception 'History, exact ID, duplicate, or follow-up filtering failed'; end if;
    select card_id into strict stale from private.personality_questions where user_id=who and ordinal=8;
    if api.answer_personality_question(second,stale,false) or api.neutral_personality_question(second,stale)
    then raise exception 'Stale duplicate tap accepted'; end if;

    -- Defer a repeat with no surviving answer in this import only.
    select id into strict stale from api.personality_questions(second) where "position"=10;
    insert into private.personality_question_deferrals(user_id,import_id,question_id)
      values (who,second,cards->4->>'id'), (who,first,next_cards->5->>'id');
    if api.neutral_personality_question(second,stale)
       or (select array_agg("position" order by "position") from api.personality_questions(second))
            is distinct from array[5,6,7]
       or (select count(*) from private.personality_response_history where user_id=who)<>4
    then raise exception 'Deferral fabricated an answer or escaped its import'; end if;
    select id into strict retry from api.personality_questions(second) where "position"=7;
    select id into strict pending from api.personality_questions(second) where "position"=6;
    if not api.answer_personality_question(second,retry,true)
    then raise exception 'Distinct participation was suppressed by a preference'; end if;
    -- A later worker can attach a concept to an answered legacy question.
    -- Its new wording must also disappear as soon as the mapping arrives.
    next_cards := jsonb_set(next_cards,'{8,concept_key}',to_jsonb('C'||repeat('4',32)));
    next_cards := next_cards || jsonb_build_array(jsonb_build_object(
        'id','Q'||repeat('44a',8),'question','Have you ever visited Bergen?',
        'concept_key','C'||repeat('4',32)));
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',second,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if not private.replace_personality_questions(who,second,private.personality_revision(who),next_cards,digest)
       or not api.answer_personality_question(second,retry,true)
       or not api.neutral_personality_question(second,pending)
    then raise exception 'Seal invalidated the preview tokens'; end if;
    if (select array_agg("position") from api.personality_questions(second)) is distinct from array[5]
       or (select count(*) from private.personality_response_history where user_id=who)<>6
       or (select answered_at from private.personality_response_history where user_id=who
             and import_id=first and question_id=cards->0->>'id') is distinct from original_time
    then raise exception 'Seal resurrected a card, invalidated a retry or rewrote history'; end if;

    -- A child can point at a spelling that was collapsed into an earlier
    -- parent. The device needs the surviving token, once, in ancestor order.
    select jsonb_agg(jsonb_build_object('id',id,'question',wording,'concept_key','C'||repeat(k,32),
                                        'skip_if_yes',parents) order by n)
      into cards from (values
        (1,'Q'||repeat('e',24),'e','Do you like gardening?',array[]::text[]),
        (2,'Q'||repeat('f',24),'e','Do you enjoy gardening?',array[]::text[]),
        (3,'Q'||repeat('0',24),'f','Do you like growing herbs?',array['Q'||repeat('f',24)]),
        (4,'Q'||repeat('ef',12),'0','Do you like growing basil?',
            array['Q'||repeat('e',24),'Q'||repeat('f',24),'Q'||repeat('0',24)])
      ) as t(n,id,k,wording,parents);
    if not private.replace_personality_questions(who,second,private.personality_revision(who),cards,digest)
    then raise exception 'Spelling variants rejected'; end if;
    select array_agg(id order by "position") into tokens from api.personality_questions(second);
    if cardinality(tokens) is distinct from 3
       or (select skip_if_yes from api.personality_questions(second) where "position"=3)
            is distinct from array[tokens[1]]
       or (select skip_if_yes from api.personality_questions(second) where "position"=4)
            is distinct from array[tokens[1],tokens[2]]
    then raise exception 'Parent token duplicated or dropped'; end if;

    -- An unresolved tie between recovered answers retires the parent only.
    -- A more recent dated Yes retires all its conditional descendants.
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,origin)
    select who,first,item->>'id',item->>'question',item->>'concept_key',choice,'backfill'
      from (values (cards->0,'yes'),(cards->1,'neutral')) as t(item,choice);
    if (select array_agg(id order by "position") from api.personality_questions(second))
            is distinct from array[tokens[2],tokens[3]]
       or api.answer_personality_question(second,tokens[1],false)
    then raise exception 'Conflicting answers were treated as a definite Yes or allowed a retry'; end if;
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,answered_at,origin)
    values (who,gen_random_uuid(),cards->0->>'id',cards->0->>'question',cards->0->>'concept_key',
            'yes',now(),'backfill');
    if exists(select from api.personality_questions(second))
       or api.neutral_personality_question(second,tokens[3])
       or (select count(*) from private.personality_response_history where user_id=who)<>9
    then raise exception 'Newer answer lost or descendants still available'; end if;

    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists(select from private.personality_response_history where user_id=who)
       or exists(select from private.personality_concept_aliases where user_id=who)
       or exists(select from private.personality_question_deferrals where user_id=who)
       or (select count(*) from private.personality_response_history where user_id=other)<>1
    then raise exception 'Disconnect failed to erase only the owner history'; end if;
end;
$test$;
rollback;
