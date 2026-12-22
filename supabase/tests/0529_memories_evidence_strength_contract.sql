-- Exercise the phone's page on a disposable completed report with zero cards.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    k text := 'K'||repeat('1',32);
    claims jsonb;
    item jsonb;
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    set constraints all immediate;
    if api.request_personality_analysis(reply) is not true then raise exception 'No test job'; end if;
    select revision into strict rev from private.personality_jobs where user_id=who;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;
    perform set_config('written.card_selection',private.personality_card_selection(),true);

    claims := jsonb_build_array(jsonb_build_object(
        'id',k,'kind','interest','label','Synthetic composer','reason','Distinct selections',
        'confidence','supported','model','synthetic','receipt',repeat('b',64),
        'evidence',jsonb_build_array(jsonb_build_object('id','E1','source','apple_music',
                        'action','saved','date','','context','Synthetic credit'))));
    if private.publish_personality_claims(who,reply,rev,digest,claims) is not true
    then raise exception 'Claim publication failed'; end if;
    set local role authenticated;
    select payload#>'{items,0}' into strict item from api.personality_claim_review(reply);
    if item->>'id' is distinct from k or item->>'kind' is distinct from 'interest'
       or item->>'confidence' is distinct from 'supported' or item->>'answer' is not null
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,k,item->>'receipt'))
          is distinct from 'E1'
       or exists (select from api.personality_questions(reply))
    then raise exception 'Off-card evidence strength, review state or citations changed'; end if;
    if api.edit_personality_claim(reply,k,item->>'receipt','hide','',gen_random_uuid()) is not true
    then raise exception 'Hide failed'; end if;
    reset role;
    if private.publish_personality_claims(who,reply,rev,digest,claims) is not true
    then raise exception 'Private refresh failed'; end if;
    set local role authenticated;
    select payload#>'{items,0}' into strict item from api.personality_claim_review(reply);
    if item->>'hidden' is distinct from 'true' or item->>'answer' is not null
       or exists (select from api.personality_questions(reply))
    then raise exception 'Private refresh changed visibility, answer or cards'; end if;
    reset role;
end;
$test$;
rollback;
