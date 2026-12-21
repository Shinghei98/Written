-- A fictional v1 game answer, a v2 follow-up and an independent taste.
begin;
set local lock_timeout = '3s';

create function pg_temp.deck(who uuid, reply uuid, rev text, items jsonb,
                             ver text default 'written-card-policy-v2')
returns jsonb language sql immutable as $$
    select jsonb_agg((c-'intent') || jsonb_build_object(
        'policy_version',ver,'concept_key',key,'sources',array['chatgpt'],
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',rev,
            'prediction_sha256',null,'stage','preview','selection',ver,
            'question_id',c->>'id','intent',c->>'intent','concept_key',key,
            'wording_sha256',encode(sha256(convert_to(c->>'question','UTF8')),'hex'),
            'model','synthetic','receipt',encode(sha256(convert_to(ver||c::text,'UTF8')),'hex'),
            'evidence_ids',array['E1'],'skip_if_yes',coalesce(c->'skip_if_yes','[]'),
            'policy',(c-array['intent','question','id','skip_if_yes']) ||
                     jsonb_build_object('policy_version',ver)
        )
    ) order by ord)
    from jsonb_array_elements(items) with ordinality a(c,ord)
    cross join lateral (values ('C'||md5(c->>'id'))) as k(key)
$$;

create function pg_temp.positions(reply uuid) returns integer[] language sql volatile as $$
    select array(select "position" from api.personality_questions(reply) order by 1)
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    played text := 'Q'||repeat('1',24);
    other text := 'Q'||repeat('2',24);
    liked text := 'Q'||repeat('3',24);
    known text := 'Q'||repeat('4',24);
    solo text := 'Q'||repeat('5',24);
    earlier_solo text := 'Q'||repeat('6',24);
    rev text;
    raw jsonb;
    bad jsonb;
    cards jsonb;
    prior jsonb;
    tokens text[];
    token text;
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),
           now(),now()-interval '2 minutes');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    perform set_config('request.jwt.claim.sub',who::text,true);
    rev := private.personality_preview_revision(who);
    raw := jsonb_build_array(
        jsonb_build_object('id',played,'question','Have you ever played Cloud Bay?','category','game',
                           'intent','game_experience'),
        jsonb_build_object('id',other,'question','Have you ever played Day Hill?','category','game',
                           'intent','game_experience'),
        jsonb_build_object('id',liked,'question','Do you like Cloud Bay?','category','game',
                           'intent','game_preference','requires_yes',played),
        jsonb_build_object('id',known,'question','Do you like Leaf Town?','category','game',
                           'intent','game_preference'),
        jsonb_build_object('id',solo,'question','Do you like Artist S?','category','artist',
                           'intent','person_preference','artist_type','solo'));
    if not private.replace_personality_questions(who,reply,rev,
            pg_temp.deck(who,reply,rev,jsonb_build_array(raw->0),'written-card-policy-v1'),null)
    then raise exception 'v1 play question refused'; end if;
    select id into strict token from api.personality_questions(reply);
    if not api.answer_personality_question(reply,token,true)
    then raise exception 'v1 play answer refused'; end if;
    select to_jsonb(h) into strict prior from private.personality_response_history h where h.user_id=who;

    foreach bad in array array[
        raw#-'{2,requires_yes}', raw-0, raw#-'{4,artist_type}',
        jsonb_set(raw,'{2,requires_yes}',to_jsonb(other)),
        jsonb_set(raw,'{2,question}','"Do you like Another Game?"'),
        jsonb_set(raw,'{2,intent}','"game_experience"'),
        jsonb_set(raw,'{3,category}','"topic"'),
        jsonb_set(raw,'{3,requires_yes}',to_jsonb(liked)),
        jsonb_set(raw,'{4,requires_yes}',to_jsonb(played))
    ] loop
        if private.replace_personality_questions(who,reply,rev,pg_temp.deck(who,reply,rev,bad),null)
        then raise exception 'Invalid game or artist policy accepted'; end if;
    end loop;
    cards := pg_temp.deck(who,reply,rev,raw);
    if private.replace_personality_questions(who,reply,rev,
            pg_temp.deck(who,reply,rev,raw-4,'written-card-policy-v1'),null)
       or private.replace_personality_questions(who,reply,rev,
            pg_temp.deck(who,reply,rev,jsonb_build_array(raw->4),'written-card-policy-v1'),null)
       or not private.replace_personality_questions(who,reply,rev,cards,null)
    then raise exception 'Invalid policy version handling'; end if;
    select array_agg(q.card_id order by p.ordinal) into tokens
      from private.personality_questions q join private.personality_card_policies p using(user_id,question_id)
     where q.user_id=who;
    set local role authenticated;
    if tokens[1]<>token or pg_temp.positions(reply)<>array[2,3,4,5]
       or not api.answer_personality_question(reply,tokens[2],true)
    then raise exception 'Prior play answer lost, or standalone card unavailable'; end if;
    select item->>'receipt' into strict token from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=played;
    if not api.edit_personality_claim(reply,played,token,'neutral','',gen_random_uuid())
       or pg_temp.positions(reply)<>array[4,5]
       or api.answer_personality_question(reply,tokens[3],true)
       or api.neutral_personality_question(reply,tokens[3])
    then raise exception 'Another game or neutral opened the follow-up'; end if;
    select item->>'receipt' into strict token from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=played;
    if not api.edit_personality_claim(reply,played,token,'reset','',gen_random_uuid())
       or pg_temp.positions(reply)<>array[3,4,5]
       or not api.answer_personality_question(reply,tokens[3],false)
       or pg_temp.positions(reply)<>array[4,5]
    then raise exception 'A preference could not receive a separate answer'; end if;
    reset role;
    if prior is distinct from (select to_jsonb(h) from private.personality_response_history h
                                where h.user_id=who and h.question_id=played)
       or not exists(select from private.personality_response_history h
                      where h.user_id=who and h.question_id=liked and h.response='no'
                        and h.provenance->>'intent'='game_preference')
    then raise exception 'History or original receipt was changed'; end if;

    -- A deferred earlier wording still retires this artist for this import.
    -- A deferral from another import cannot suppress the known game's taste.
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,earlier_solo,cards#>>'{4,concept_key}');
    insert into private.personality_question_deferrals(user_id,import_id,question_id)
    values(who,reply,earlier_solo),(who,gen_random_uuid(),known);
    if not private.replace_personality_questions(who,reply,rev,cards,null)
    then raise exception 'Refresh with existing deferrals refused'; end if;
    set local role authenticated;
    if pg_temp.positions(reply)<>array[4]
       or api.answer_personality_question(reply,tokens[5],true)
       or api.neutral_personality_question(reply,tokens[5])
       or not api.neutral_personality_question(reply,tokens[4])
       or pg_temp.positions(reply)<>'{}'
    then raise exception 'Wrong deferral scope or stale tap accepted'; end if;
    reset role;
    if (select count(*) from private.personality_question_deferrals where user_id=who)<>2
       or exists(select from private.personality_response_history where user_id=who
                 and question_id in (solo,earlier_solo))
    then raise exception 'Refresh changed a deferral or recorded a vote for it'; end if;
end;
$test$;
rollback;
