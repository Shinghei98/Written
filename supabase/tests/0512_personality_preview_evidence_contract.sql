-- Run on a disposable instance with the v2 card policy. The original result
-- predates Photos, and the same Personality reply stays connected throughout.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    preview text;
    cards jsonb;
    displays jsonb;
    token text;
    pending text;
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not api.request_personality_analysis(reply) then raise exception 'Initial enqueue failed'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',repeat('a',64)),now());
    update private.personality_jobs set completed_at=now() where user_id=who;

    preview := private.personality_preview_revision(who);
    with cases(n,wording) as (values ('1','Do you like ceramics?'),('2','Do you like astronomy?')),
    inputs as (
        select n,wording,'Q'||repeat(n,24) q,'C'||repeat(n,32) k,repeat(n,64) receipt,
               '{"policy_version":"written-card-policy-v2","category":"topic"}'::jsonb pol from cases
    )
    select jsonb_agg(pol||jsonb_build_object(
        'id',q,'question',wording,'concept_key',k,'sources',array['chatgpt'],
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',preview,
            'prediction_sha256',null,'stage','preview','selection',pol->>'policy_version',
            'question_id',q,'intent','concept_preference','concept_key',k,'policy',pol,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','receipt',receipt,'evidence_ids',array['E'||n],'skip_if_yes','[]'::jsonb
        )) order by n),
        jsonb_agg(jsonb_build_object('receipt',receipt,'evidence',jsonb_build_array(jsonb_build_object(
            'id','E'||n,'source','chatgpt','action','wrote','date','','context','Synthetic note '||n))) order by n)
      into cards,displays from inputs;

    if private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'Preview supplanted a current sealed report'; end if;
    insert into public.source_connections(user_id,source) values(who,'photos');
    if not private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'Current preview rejected after Photos reconnected'; end if;
    if private.publish_personality_question_evidence(who,reply,displays-1)
       or private.publish_personality_question_evidence(who,reply,jsonb_set(displays,'{1,evidence,0,id}','"E1"'))
    then raise exception 'Missing or mismatched citation accepted'; end if;
    if not private.publish_personality_question_evidence(who,reply,displays)
    then raise exception 'Current non-photo evidence rejected after Photos reconnected'; end if;

    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/'||repeat('b',32)||'.jpg',who::text,'1');
    if not private.publish_personality_question_evidence(who,reply,displays)
       or private.publish_personality_question_evidence(who,reply,jsonb_set(displays,'{0,evidence,0,context}','"changed"'))
    then raise exception 'Photo progress changed preview or its citations'; end if;
    set local role authenticated;
    select id into strict token from api.personality_questions(reply) where "position"=1;
    select id into strict pending from api.personality_questions(reply) where "position"=2;
    if not api.answer_personality_question(reply,token,true)
    then raise exception 'Preview swipe failed'; end if;
    reset role;
    update public.source_connections set last_distilled_at=now()+interval '1 minute'
     where user_id=who and source='chatgpt';
    if private.publish_personality_question_evidence(who,reply,displays)
       or exists(select from api.personality_questions(reply))
       or api.answer_personality_question(reply,pending,true)
    then raise exception 'Stale non-photo preview accepted'; end if;
    if not exists(select from private.personality_response_history h join private.personality_question_evidence d
                  using(user_id,import_id,question_id) where h.user_id=who and h.response='yes'
                  and h.provenance->>'receipt'=d.receipt and d.evidence=displays#>'{0,evidence}')
    then raise exception 'Original swipe evidence lost'; end if;
end;
$test$;
rollback;
