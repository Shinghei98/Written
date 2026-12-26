-- Two experiences of one Work keep independent evidence, score and edit state.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    term text := repeat('e',64);
    watched text := 'K'||repeat('1',32);
    book text := 'K'||repeat('2',32);
    legacy text := 'K'||repeat('3',32);
    claims jsonb;
    first_claim jsonb;
    page jsonb;
    film_item jsonb;
    book_item jsonb;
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

    first_claim := jsonb_build_object(
        'id',watched,'kind','experience','label','North Tower','reason','Movie screening',
        'confidence','supported','model','synthetic','receipt',repeat('b',64),
        'evidence',jsonb_build_array(jsonb_build_object('id','E1','source','prime',
                        'action','watched','date','','context','Synthetic viewing')),
        'memory_lists',jsonb_build_array('Works & franchises'),'evidence_score',83,
        'term_id',term,'term_label','North Tower','term_action','watched');
    claims := jsonb_build_array(first_claim,
        first_claim || jsonb_build_object('id',book,'label','North Tower Winter','receipt',repeat('c',64),
            'term_action','read','reason','Book reading','evidence_score',56,
            'evidence',jsonb_build_array(jsonb_build_object('id','E2','source','library',
                       'action','read','date','','context','Synthetic book'))),
        (first_claim-array['term_id','term_label','term_action']) ||
            jsonb_build_object('id',legacy,'receipt',repeat('f',64)));
    if private.publish_personality_claims(who,reply,rev,digest,claims) is not true
    then raise exception 'Claim publication failed'; end if;
    update private.personality_claims set memory_report_sha256=repeat('d',64) where user_id=who and claim_id=book;
    begin
        update private.personality_claims set term_label=null where user_id=who and claim_id=book;
        raise exception 'Unpaired term metadata accepted';
    exception when check_violation then null;
    end;
    begin
        update private.personality_claims set term_action='' where user_id=who and claim_id=book;
        raise exception 'Experience lost its action';
    exception when check_violation then null;
    end;
    set local role authenticated;
    select payload into strict page from api.personality_claim_review(reply);
    if jsonb_array_length(page->'items')<>3 then raise exception 'Changed claim count'; end if;
    select i into strict film_item from jsonb_array_elements(page->'items') i where i->>'id'=watched;
    select i into strict book_item from jsonb_array_elements(page->'items') i where i->>'id'=book;
    if (film_item->>'term_id',film_item->>'term_label',film_item->>'term_action',film_item->>'evidence_score',
        book_item->>'term_id',book_item->>'term_label',book_item->>'term_action',book_item->>'evidence_score')
       is distinct from (term,'North Tower'::text,'watched'::text,'83'::text,
                         term,'North Tower'::text,'read'::text,'56'::text)
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,watched,film_item->>'receipt'))
          is distinct from 'E1'
       or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(reply,book,book_item->>'receipt'))
          is distinct from 'E2'
    then raise exception 'Term group crossed receipts or changed rank'; end if;
    if exists (select from jsonb_array_elements(page->'items') i where i->>'id'=legacy
                 and (i->>'term_id' is not null or i->>'term_label' is not null or i->>'term_action' is not null))
    then raise exception 'Assigned legacy claim by title alone'; end if;
    if api.edit_personality_claim(reply,book,film_item->>'receipt','yes','',gen_random_uuid()) is true
       or api.edit_personality_claim(reply,watched,film_item->>'receipt','correct','Different title',gen_random_uuid())
          is not true
    then raise exception 'Claim edit attached to the wrong receipt'; end if;
    select payload into strict page from api.personality_claim_review(reply);
    select i into strict film_item from jsonb_array_elements(page->'items') i where i->>'id'=watched;
    if film_item->>'correction' is distinct from 'Different title'
       or film_item->>'term_id' is not null or film_item->>'term_label' is not null or film_item->>'term_action' is not null
       or (select i from jsonb_array_elements(page->'items') i where i->>'id'=book) is distinct from book_item
    then raise exception 'Correction changed sibling claim or retained prior term'; end if;
    perform set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
    if exists(select from api.personality_claim_review(reply) p,jsonb_array_elements(p.payload->'items'))
    then raise exception 'Term metadata leaked across owners'; end if;
    reset role;
end;
$test$;
rollback;
