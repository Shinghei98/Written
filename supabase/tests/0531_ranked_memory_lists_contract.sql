-- The same ranked projection serves completed reports and appended private Memories.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    k text := 'K'||repeat('1',32);
    other_owner uuid := gen_random_uuid();
    appended text := 'K'||repeat('2',32);
    previous text := 'K'||repeat('3',32);
    claims jsonb;
    page jsonb;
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
    -- Older workers can publish a claim with neither display field.
    claims := jsonb_build_array(
        (claims->0)||jsonb_build_object('memory_lists',jsonb_build_array('Composers','Performers'),'evidence_score',83),
        (claims->0)||jsonb_build_object('id',previous,'receipt',repeat('d',64),'label','Legacy Memory'));
    if private.publish_personality_claims(who,reply,rev,digest,claims) is not true
    then raise exception 'Claim publication failed'; end if;
    insert into private.personality_claims
        (user_id,claim_id,ordinal,kind,label,reason,confidence,model,receipt,evidence_ids,evidence,
         memory_report_sha256,memory_lists,evidence_score)
    select user_id,appended,3,kind,'Synthetic film',reason,confidence,model,repeat('e',64),evidence_ids,evidence,
        repeat('f',64),'["Works & franchises"]'::jsonb,56 from private.personality_claims
        where user_id=who and claim_id=k;
    begin
        update private.personality_claims set memory_lists='[23]' where user_id=who and claim_id=k;
        raise exception 'Invalid list persisted';
    exception when check_violation then null;
    end;
    begin
        update private.personality_claims set evidence_score=-2 where user_id=who and claim_id=k;
        raise exception 'Invalid score persisted';
    exception when check_violation then null;
    end;

    set local role authenticated;
    select payload into strict page from api.personality_claim_review(reply);
    select i into strict item from jsonb_array_elements(page->'items') i where i->>'id'=k;
    if (item->'memory_lists',item->>'evidence_score') is distinct from ('["Composers","Performers"]'::jsonb,'83'::text)
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,k,item->>'receipt'))
          is distinct from 'E1'
    then raise exception 'Ranked membership or edit receipt mismatch'; end if;
    if api.edit_personality_claim(reply,k,item->>'receipt','correct','A different subject',gen_random_uuid()) is not true
    then raise exception 'Correction failed'; end if;
    select i into strict item from api.personality_claim_review(reply) p, jsonb_array_elements(p.payload->'items') i
        where i->>'id'=k;
    if item->>'correction' is distinct from 'A different subject'
       or item->'memory_lists' is distinct from '[]'::jsonb or item->>'evidence_score' is not null
    then raise exception 'Correction inherited old evidence ranking'; end if;
    select i into strict item from jsonb_array_elements(page->'items') i where i->>'id'=previous;
    if item->'memory_lists' is distinct from '[]'::jsonb or item->>'evidence_score' is not null
    then raise exception 'Missing display metadata forced a classification'; end if;
    select i into strict item from jsonb_array_elements(page->'items') i where i->>'id'=appended;
    if (item->'memory_lists',item->>'evidence_score') is distinct from ('["Works & franchises"]'::jsonb,'56'::text)
    then raise exception 'Appended Memory rank missing'; end if;
    perform set_config('request.jwt.claim.sub',other_owner::text,true);
    if exists(select from api.personality_claim_review(reply) p,jsonb_array_elements(p.payload->'items'))
    then raise exception 'Another owner could read the ranked list'; end if;
    reset role;
end;
$test$;
rollback;
