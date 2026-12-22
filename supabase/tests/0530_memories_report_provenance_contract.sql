-- A new Memories-only finding retains its evidence and independent edit lineage.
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
    insert into private.personality_claims
        (user_id,claim_id,ordinal,kind,label,reason,confidence,model,receipt,evidence_ids,evidence,memory_report_sha256)
    select user_id,'K'||repeat('2',32),2,kind,'Synthetic creator',reason,confidence,model,repeat('e',64),
        evidence_ids,evidence,repeat('f',64) from private.personality_claims where user_id=who and claim_id=k;
    set local role authenticated;
    select i into strict item from api.personality_claim_review(reply) p,
        jsonb_array_elements(p.payload->'items') i where i->>'id'='K'||repeat('2',32);
    if (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,item->>'id',item->>'receipt'))
          is distinct from 'E1'
       or api.edit_personality_claim(reply,item->>'id',item->>'receipt','hide','',gen_random_uuid()) is not true
       or exists(select from api.personality_questions(reply))
    then raise exception 'Unexpected Memories-only projection'; end if;
    reset role;
    if (select prediction_sha256 from private.personality_claim_edits where user_id=who) is distinct from repeat('f',64)
       or (select prediction_sha256 from private.personality_claim_reports where user_id=who) is distinct from digest
       or (select receipt from private.personality_claims where user_id=who and claim_id=k) is distinct from repeat('b',64)
    then raise exception 'Edit refers to the wrong report or changed the original deck'; end if;
end;
$test$;
rollback;
