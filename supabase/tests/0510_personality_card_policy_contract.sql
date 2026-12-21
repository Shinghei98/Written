-- Disposable synthetic accounts. Simulate an unversioned preview already
-- on a second device, then exercise both RPC paths and Memories.
begin;
set local lock_timeout = '3s';

create function pg_temp.deck(who uuid,reply uuid,rev text,digest text,items jsonb)
returns jsonb language sql immutable as $$
    select coalesce(jsonb_agg((c-'intent') || jsonb_build_object(
        'policy_version','written-card-policy-v1','concept_key',key,'sources',array['chatgpt'],
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',rev,
            'prediction_sha256',digest,'stage',case when digest is null then 'preview' else 'sealed' end,
            'question_id',c->>'id','intent',c->>'intent','concept_key',key,
            'wording_sha256',encode(sha256(convert_to(c->>'question','UTF8')),'hex'),
            'model','synthetic','receipt',encode(sha256(convert_to(c::text,'UTF8')),'hex'),
            'evidence_ids',array['E1'],'skip_if_yes',coalesce(c->'skip_if_yes','[]'),
            'policy',(c-array['intent','question','id','skip_if_yes']) ||
                       jsonb_build_object('policy_version','written-card-policy-v1')
        )
    ) order by ord),'[]')
    from jsonb_array_elements(items) with ordinality a(c,ord)
    cross join lateral (values ('C'||md5(c->>'id'))) as k(key)
$$;

create function pg_temp.item(reply uuid,key text) returns jsonb language sql volatile as $$
    select item from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=key
$$;
create function pg_temp.edit(reply uuid,key text,operation text) returns boolean language sql volatile as $$
    select api.edit_personality_claim(reply,key,pg_temp.item(reply,key)->>'receipt',operation,'',gen_random_uuid())
$$;
create function pg_temp.positions(reply uuid) returns integer[] language sql volatile as $$
    select array(select "position" from api.personality_questions(reply) order by 1)
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    replacement uuid := gen_random_uuid();
    preview text;
    rev text;
    digest text := repeat('a',64);
    city text := 'Q'||repeat('1',24);
    activity text := 'Q'||repeat('2',24);
    enjoyment text := 'Q'||repeat('3',24);
    folk text := 'Q'||repeat('4',24);
    pop text := 'Q'||repeat('5',24);
    band text := 'Q'||repeat('6',24);
    solo text := 'Q'||repeat('7',24);
    cuisine text := 'Q'||repeat('8',24);
    fallback text := 'Q'||repeat('9',24);
    deferred text := 'Q'||repeat('a',24);
    nested text := 'Q'||repeat('b',24);
    pier text := 'K'||repeat('a',32);
    soup text := 'K'||repeat('b',32);
    member text := 'K'||repeat('c',32);
    experience text := 'K'||repeat('d',32);
    uncertain text := 'K'||repeat('e',32);
    old_card text := 'Q'||repeat('c',24);
    old_answer text := 'Q'||repeat('d',24);
    raw jsonb;
    cards jsonb;
    bad jsonb;
    claims jsonb;
    original jsonb;
    edits jsonb;
    tokens text[];
    token text;
    stale text;
    row_data jsonb;
begin
    if not (select relrowsecurity from pg_class where oid='private.personality_card_policies'::regclass)
       or has_table_privilege('authenticated','private.personality_card_policies','select,insert,update,delete')
       or has_table_privilege('anon','private.personality_card_policies','select,insert,update,delete')
       or has_function_privilege('authenticated','private.personality_policy_cards(uuid,uuid)','execute')
       or has_function_privilege('authenticated','private.replace_personality_questions(uuid,uuid,text,jsonb,text)','execute')
       or has_function_privilege('authenticated','private.store_personality_questions_0508(uuid,uuid,text,jsonb,text)','execute')
       or has_function_privilege('anon','private.personality_review_items_0509(uuid,uuid,text,text,text)','execute')
    then raise exception 'Private policy or implementation exposed'; end if;

    insert into auth.users(id,email)
        select x,x::text||'@example.invalid' from unnest(array[who,other]) x;
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(other,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    select x,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),
           now(),now()-interval '2 minutes' from unnest(array[who,other]) x;
    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',x::text||'/internal-import.json',x::text,'1' from unnest(array[who,other]) x;
    perform set_config('request.jwt.claim.sub',who::text,true);
    preview := private.personality_preview_revision(who);
    rev := private.personality_revision(who);
    raw := jsonb_build_array(
        jsonb_build_object('id',city,'question','Have you ever been to Cloud Bay?','category','city',
                           'intent','place_visit','inherit_ids',array[pier]),
        jsonb_build_object('id',activity,'question','Have you ever tried hiking?','category','activity',
                           'intent','activity_experience','requires_yes',city),
        jsonb_build_object('id',enjoyment,'question','Do you enjoy hiking?','category','activity',
                           'intent','activity_preference','requires_yes',activity),
        jsonb_build_object('id',folk,'question','Do you like folk?','category','genre','intent','concept_preference'),
        jsonb_build_object('id',pop,'question','Do you like pop?','category','genre','intent','concept_preference'),
        jsonb_build_object('id',band,'question','Do you like Band B?','category','artist','artist_type','group',
                           'intent','person_preference','requires_any_yes',array[folk,pop],
                           'auto_verify_ids',array[member,experience,uncertain]),
        jsonb_build_object('id',solo,'question','Do you like Singer S?','category','artist','artist_type','solo',
                           'intent','person_preference','requires_yes',folk),
        jsonb_build_object('id',cuisine,'question','Do you like Nordic food?','category','cuisine',
                           'intent','concept_preference','inherit_ids',array[soup]),
        jsonb_build_object('id',fallback,'question','Do you like Nordic soups?','category','topic',
                           'intent','concept_preference','skip_if_yes',array[cuisine]),
        jsonb_build_object('id',deferred,'question','Are you interested in nature?','category','topic',
                           'intent','concept_preference'),
        jsonb_build_object('id',nested,'question','Are you interested in live albums?','category','topic',
                           'intent','concept_preference','requires_yes',band)
    );
    cards := pg_temp.deck(who,reply,preview,null,raw);

    -- Old rows retain an immutable swipe even when they had no receipt.
    insert into private.personality_questions
        (user_id,import_id,revision,question_id,card_id,ordinal,question,answer,answered_at)
    values(who,reply,preview,city,old_answer,13,raw#>>'{0,question}',true,now()-interval '1 minute'),
          (who,reply,preview,activity,old_card,14,raw#>>'{1,question}',null,null);
    insert into private.personality_question_deferrals(user_id,import_id,question_id) values(who,reply,deferred);
    if exists(select from api.personality_questions(reply))
       or api.answer_personality_question(reply,old_card,true)
       or api.neutral_personality_question(reply,old_card)
       or private.replace_personality_questions(who,reply,preview,cards#-'{0,policy_version}',null)
       or private.replace_personality_questions(who,reply,preview,cards#-'{1,provenance}',null)
       or private.replace_personality_questions(who,reply,preview,cards#-'{1,provenance,policy}',null)
       or private.replace_personality_questions(who,reply,preview,cards#-'{1,requires_yes}',null)
       or private.replace_personality_questions(who,reply,preview,jsonb_set(cards,'{0,sources}','["photos"]'),null)
       or private.replace_personality_questions(who,reply,preview,jsonb_set(cards,'{2,provenance,receipt}','null'),null)
       or not private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'Unversioned queue, policy binding, preview source or receipt validation failed'; end if;

    foreach bad in array array[
        raw || (raw->0),raw-0,raw#-'{2,requires_yes}',raw#-'{5,artist_type}',raw#-'{6,requires_yes}',
        jsonb_set(raw,'{0,requires_yes}',to_jsonb(city)),
        jsonb_set(raw,'{1,requires_yes}',to_jsonb(enjoyment)),
        jsonb_set(raw,'{2,requires_yes}',to_jsonb(city)),
        jsonb_set(raw,'{3,category}','"invented"'),
        jsonb_set(raw,'{3,requires_any_yes}',to_jsonb(array[city])),
        jsonb_set(raw,'{5,requires_yes}',to_jsonb(folk)),
        jsonb_set(raw,'{5,requires_any_yes}',to_jsonb(array[pop,pop])),
        jsonb_set(raw,'{5,requires_any_yes}',to_jsonb(array[city])),
        jsonb_set(raw,'{5,requires_any_yes}','[]'),
        jsonb_set(raw,'{5,requires_any_yes}','null'),
        jsonb_set(raw,'{5,auto_verify_ids}','["bad"]'),
        jsonb_set(raw,'{5,artist_type}','"solo"'),
        jsonb_set(raw,'{6,auto_verify_ids}',to_jsonb(array[member])),
        jsonb_set(raw,'{6,requires_yes}',to_jsonb(city)),
        jsonb_set(raw,'{7,inherit_ids}',to_jsonb(array[pier])),
        jsonb_set(raw,'{8,inherit_ids}',to_jsonb(array[member])),
        jsonb_set(raw,'{8,requires_yes}',to_jsonb(cuisine))
    ] loop
        if private.replace_personality_questions(who,reply,preview,pg_temp.deck(who,reply,preview,null,bad),null)
        then raise exception 'Malformed gate accepted'; end if;
    end loop;
    select array_agg(q.card_id order by p.ordinal) into tokens
      from private.personality_questions q join private.personality_card_policies p using(user_id,question_id)
     where q.user_id=who;
    if tokens[1]<>old_answer or tokens[2]=old_card or cardinality(tokens)<>11
       or not exists(select from private.personality_questions q
                      where user_id=who and q.question_id=city and q.ordinal=13 and q.provenance is null and q.answer)
    then raise exception 'Old pending card revived, or earlier answer changed'; end if;

    set local role authenticated;
    if pg_temp.positions(reply)<>array[2,4,5,8,9]
       or (select skip_if_yes from api.personality_questions(reply) where id=tokens[9]) is distinct from array[tokens[8]]
       or api.answer_personality_question(reply,old_card,true)
       or api.answer_personality_question(reply,tokens[3],true)
       or api.neutral_personality_question(reply,tokens[6])
       or api.answer_personality_question(reply,tokens[10],false)
       or not api.answer_personality_question(reply,tokens[2],true)
       or not api.answer_personality_question(reply,tokens[2],true)
       or pg_temp.positions(reply)<>array[3,4,5,8,9]
    then raise exception 'Early delivery, deferral, retry, or participation gate failed'; end if;
    if not pg_temp.edit(reply,city,'no') or pg_temp.positions(reply)<>array[4,5,8,9]
       or api.answer_personality_question(reply,tokens[3],false)
       or not pg_temp.edit(reply,city,'neutral') or api.neutral_personality_question(reply,tokens[3])
       or not pg_temp.edit(reply,city,'reset') or pg_temp.positions(reply)<>array[3,4,5,8,9]
    then raise exception 'Unreachable child Yes reopened a descendant or reset failed'; end if;
    if not api.neutral_personality_question(reply,tokens[4])
       or pg_temp.positions(reply)<>array[3,5,8,9]
       or not api.answer_personality_question(reply,tokens[5],true)
       or pg_temp.positions(reply)<>array[3,6,8,9]
       or not api.answer_personality_question(reply,tokens[6],true)
       or pg_temp.positions(reply)<>array[3,8,9,11]
       or not pg_temp.edit(reply,pop,'no') or pg_temp.positions(reply)<>array[3,8,9]
       or api.answer_personality_question(reply,tokens[11],true)
       or not pg_temp.edit(reply,folk,'yes') or pg_temp.positions(reply)<>array[3,7,8,9,11]
       or not api.answer_personality_question(reply,tokens[8],true)
       or api.answer_personality_question(reply,tokens[9],true)
       or pg_temp.positions(reply)<>array[3,7,11]
    then raise exception 'Artist, alternate genre, nested or fallback gate failed'; end if;

    perform set_config('request.jwt.claim.sub',other::text,true);
    if exists(select from api.personality_questions(reply)) or api.neutral_personality_question(reply,tokens[3])
       or pg_temp.item(reply,city) is not null then raise exception 'Cross-owner read or write'; end if;
    perform set_config('request.jwt.claim.sub',who::text,true);
    reset role;
    select jsonb_agg(to_jsonb(h) order by question_id) into original
      from private.personality_response_history h where user_id=who;
    select jsonb_agg(to_jsonb(e) order by seq) into edits from private.personality_claim_edits e where user_id=who;
    if jsonb_array_length(original)<>6 or jsonb_array_length(edits)<>5
       or not private.replace_personality_questions(who,reply,preview,cards,null)
       or pg_temp.positions(reply)<>array[3,7,11]
       or not api.request_personality_analysis(reply)
    then raise exception 'Preview refresh or sealing failed'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now(),now()-interval '1 minute');
    update private.personality_jobs set completed_at=now() where user_id=who;
    cards := pg_temp.deck(who,reply,rev,digest,raw);
    if private.replace_personality_questions(who,reply,rev,cards#-'{0,policy_version}',digest)
       or not private.replace_personality_questions(who,reply,rev,cards,digest)
       or api.answer_personality_question(reply,tokens[3],true)
       or pg_temp.positions(reply)<>array[3,7,11]
       or original is distinct from (select jsonb_agg(to_jsonb(h) order by question_id)
                                       from private.personality_response_history h where user_id=who)
       or edits is distinct from (select jsonb_agg(to_jsonb(e) order by seq)
                                    from private.personality_claim_edits e where user_id=who)
    then raise exception 'Seal restored a stale token, lost answers or rewrote edits'; end if;

    select jsonb_agg(jsonb_build_object('id',k,'kind',case when k in (pier,experience) then 'experience' else 'interest' end,
        'label','Synthetic detail','reason','Synthetic reason',
        'confidence',case when k=uncertain then 'tentative' else 'supported' end,'model','sealed-model',
        'receipt',encode(sha256(convert_to(k,'UTF8')),'hex'),
        'evidence','[{"id":"E1","source":"chatgpt","action":"wrote","date":"","context":"Synthetic note"}]'::jsonb))
      into claims from unnest(array[pier,soup,member,experience,uncertain]) k;
    if not private.publish_personality_claims(who,reply,rev,digest,claims)
    then raise exception 'Sealed synthetic report rejected'; end if;
    set local role authenticated;
    row_data := pg_temp.item(reply,member);
    stale := row_data->>'receipt';
    if row_data->>'link_status' is distinct from 'automatically_verified' or row_data->>'answer' is not null
       or row_data->>'reason' not like '%Do you like Band B?%'
       or pg_temp.item(reply,experience)->>'link_status' is not null
       or pg_temp.item(reply,uncertain)->>'link_status' is not null
       or pg_temp.item(reply,pier)->>'link_status' is distinct from 'inherited'
       or pg_temp.item(reply,pier)->>'confidence' is distinct from 'tentative'
       or pg_temp.item(reply,pier)->>'answer' is not null
       or pg_temp.item(reply,soup)->>'link_status' is distinct from 'inherited'
       or pg_temp.item(reply,soup)->>'answer' is not null
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,member,stale)) is distinct from 'E1'
    then raise exception 'Derived detail missing or treated as direct response'; end if;
    if not pg_temp.edit(reply,folk,'neutral') or pg_temp.item(reply,member)->>'link_status' is not null
       or api.edit_personality_claim(reply,member,stale,'yes','',gen_random_uuid())
       or not pg_temp.edit(reply,pop,'yes')
       or pg_temp.item(reply,member)->>'link_status' is distinct from 'automatically_verified'
       or not pg_temp.edit(reply,member,'no') or pg_temp.item(reply,member)->>'answer' is distinct from 'no'
       or pg_temp.item(reply,member)->>'link_status' is not null
       or not pg_temp.edit(reply,soup,'neutral') or pg_temp.item(reply,soup)->>'link_status' is not null
       or not pg_temp.edit(reply,city,'no') or pg_temp.item(reply,pier)->>'link_status' is not null
    then raise exception 'Stale inherited detail, stale edit, or explicit answer lost'; end if;
    reset role;
    if original is distinct from (select jsonb_agg(to_jsonb(h) order by question_id)
                                    from private.personality_response_history h where user_id=who)
       or (select count(*) from private.personality_claim_edits where user_id=who and question_id is null)<>2
    then raise exception 'Derived detail became a learning vote'; end if;

    -- A later import with a rewritten genre resolves through the personal
    -- alias, including a correction to an old answer after this refresh.
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_v4','current','Synthetic replacement',
           jsonb_build_object('import_id',replacement),now(),now());
    preview := private.personality_preview_revision(who);
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,old_card,'C'||md5(pop));
    raw := jsonb_build_array((raw->4)||jsonb_build_object('id',old_card,'question','Do you like pop music?'),
                              (raw->6)||jsonb_build_object('requires_yes',old_card));
    if not private.replace_personality_questions(who,replacement,preview,pg_temp.deck(who,replacement,preview,null,raw),null)
       or pg_temp.positions(replacement)<>array[2] or exists(select from api.personality_questions(reply))
    then raise exception 'Alias from a prior import did not open the correct card'; end if;
    select id into strict token from api.personality_questions(replacement);
    if not pg_temp.edit(replacement,pop,'neutral') or pg_temp.positions(replacement)<>'{}'
       or api.answer_personality_question(replacement,token,true)
       or not pg_temp.edit(replacement,pop,'yes') or pg_temp.positions(replacement)<>array[2]
    then raise exception 'Cross-import edit left a stale gate'; end if;
    if not private.replace_personality_questions(who,replacement,preview,'[]'::jsonb,null)
       or pg_temp.positions(replacement)<>'{}'
    then raise exception 'An empty policy review left pending questions'; end if;
    insert into private.personality_preview_refreshes(user_id,import_id,input_revision,policy_version)
        values(who,replacement,private.personality_revision(who),'written-card-policy-v1');
    if has_table_privilege('authenticated','private.personality_preview_refreshes','select')
       or has_table_privilege('anon','private.personality_preview_refreshes','insert')
    then raise exception 'Private preview revision exposed'; end if;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists(select from private.personality_preview_refreshes where user_id=who)
    then raise exception 'Empty review marker outlived disconnect'; end if;
    if exists(select from private.personality_card_policies where user_id=who)
    then raise exception 'Policy graph outlived disconnect'; end if;
end;
$test$;
rollback;
