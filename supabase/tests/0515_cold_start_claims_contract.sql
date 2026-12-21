-- A legacy v2 group card and a strong independent claim. Neither the
-- group's answer nor the model's original rating can confirm another claim.
begin;
set local lock_timeout = '3s';

create function pg_temp.item(reply uuid,key text) returns jsonb language sql volatile as $$
    select item from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=key
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    member text := 'K'||repeat('1',32);
    trip text := 'K'||repeat('2',32);
    band text := 'Q'||repeat('3',24);
    concept text := 'C'||repeat('4',32);
    wording text := 'Do you like Band B?';
    policy jsonb := jsonb_build_object('policy_version','written-card-policy-v2','category','artist',
                                       'artist_type','group','auto_verify_ids',array[member]);
    card jsonb;
    claims jsonb;
    token text;
    detail jsonb;
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not api.request_personality_analysis(reply) then raise exception 'Enqueue failed'; end if;
    rev := private.personality_revision(who);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    card := policy||jsonb_build_object('id',band,'question',wording,'concept_key',concept,
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',rev,
            'prediction_sha256',digest,'stage','sealed','selection',policy->>'policy_version',
            'question_id',band,'intent','person_preference','concept_key',concept,'policy',policy,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','receipt',repeat('b',64),'evidence_ids',array['E1'],'skip_if_yes','[]'::jsonb));
    select jsonb_agg(jsonb_build_object('id',k,'kind',kind,'label',label,'reason','Synthetic reason',
        'confidence','supported','model','synthetic','receipt',encode(sha256(convert_to(k,'UTF8')),'hex'),
        'evidence','[{"id":"E1","source":"chatgpt","action":"wrote","date":"","context":"Synthetic note"}]'::jsonb))
    into claims from (values (member,'interest','Artist A'),(trip,'experience','Visited Cloud Bay')) v(k,kind,label);
    if not private.replace_personality_questions(who,reply,rev,jsonb_build_array(card),digest)
       or not private.publish_personality_claims(who,reply,rev,digest,claims)
    then raise exception 'Legacy report refused'; end if;

    set local role authenticated;
    select id into strict token from api.personality_questions(reply);
    if not api.answer_personality_question(reply,token,true)
       or pg_temp.item(reply,band)->>'answer' is distinct from 'yes'
    then raise exception 'Direct swipe lost'; end if;
    detail := pg_temp.item(reply,member);
    if detail->>'answer' is not null or detail->>'link_status' is not null
       or detail->>'reason' is distinct from 'Synthetic reason'
       or detail->>'confidence' is distinct from 'tentative'
       or pg_temp.item(reply,trip)->>'confidence' is distinct from 'tentative'
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,member,detail->>'receipt'))
          is distinct from 'E1'
    then raise exception 'A suggestion became confirmed or lost its evidence'; end if;
    if not api.edit_personality_claim(reply,member,detail->>'receipt','no','',gen_random_uuid())
       or pg_temp.item(reply,member)->>'answer' is distinct from 'no'
       or pg_temp.item(reply,band)->>'answer' is distinct from 'yes'
       or not api.edit_personality_claim(reply,member,pg_temp.item(reply,member)->>'receipt','reset','',gen_random_uuid())
       or pg_temp.item(reply,member)->>'confidence' is distinct from 'tentative'
       or pg_temp.item(reply,member)->>'answer' is not null
    then raise exception 'Independent edit or reset failed'; end if;
    reset role;
    if (select count(*) from private.personality_response_history where user_id=who)<>1
       or (select count(*) from private.personality_claims where user_id=who and confidence='supported')<>2
    then raise exception 'Read projection changed original swipes or sealed claims'; end if;
end;
$test$;
rollback;
