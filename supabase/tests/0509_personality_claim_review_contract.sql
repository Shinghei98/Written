-- Disposable owners only. Read each write back through the phone's page.
begin;
set local lock_timeout = '3s';

create function pg_temp.review_item(reply uuid, key text) returns jsonb
language sql volatile as $$
    select item from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=key
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    first uuid := gen_random_uuid();
    second uuid := gen_random_uuid();
    edit uuid := gen_random_uuid();
    q text := 'Q'||repeat('1',24);
    child text := 'Q'||repeat('2',24);
    neutral text := 'Q'||repeat('3',24);
    k text := 'K'||repeat('a',32);
    u text := 'U'||repeat('b',32);
    digest text := repeat('a',64);
    preview text;
    rev text;
    proof jsonb;
    cards jsonb;
    displays jsonb;
    evidence jsonb := '[{"id":"E1","source":"chatgpt","action":"wrote","date":"","context":"Synthetic ceramics note"}]';
    claims jsonb;
    extra jsonb;
    page jsonb;
    item jsonb;
    token text;
    stale text;
    ids text[];
    bad text;
    tbl text;
begin
    foreach tbl in array array['private.personality_claim_reports','private.personality_claims',
        'private.personality_question_evidence','private.personality_claim_edits'] loop
        if not (select relrowsecurity from pg_class where oid=tbl::regclass)
           or has_table_privilege('authenticated',tbl,'select,insert,update,delete')
           or has_table_privilege('anon',tbl,'select,insert,update,delete')
        then raise exception 'Private facts exposed'; end if;
    end loop;
    if has_function_privilege('authenticated','private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])','execute')
       or has_function_privilege('authenticated','private.publish_personality_question_evidence(uuid,uuid,jsonb)','execute')
       or has_function_privilege('authenticated','private.personality_effective_responses(uuid)','execute')
       or has_function_privilege('anon','api.personality_claim_review(uuid)','execute')
       or has_function_privilege('anon','api.personality_claim_evidence(uuid,text,text)','execute')
       or has_function_privilege('anon','api.edit_personality_claim(uuid,text,text,text,text,uuid)','execute')
    then raise exception 'Private review functions exposed'; end if;
    insert into auth.users(id,email)
        values(who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(other,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    select x,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',first),
           now(),now()-interval '2 minutes' from unnest(array[who,other]) x;
    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',x::text||'/internal-import.json',x::text,'1' from unnest(array[who,other]) x;
    perform set_config('request.jwt.claim.sub',who::text,true);
    preview := private.personality_preview_revision(who);
    rev := private.personality_revision(who);
    proof := jsonb_build_object(
        'schema','written-swipe-v1','owner',who,'import_id',first,'revision',preview,
        'prediction_sha256',null,'stage','preview','question_id',q,
        'wording_sha256',encode(sha256(convert_to('Do you like ceramics?','UTF8')),'hex'),
        'model','preview-model','receipt',repeat('1',64),'evidence_ids',array['E1']);
    cards := jsonb_build_array(
        jsonb_build_object('id',q,'question','Do you like ceramics?','sources',array['chatgpt'],
                           'concept_key','C'||repeat('1',32),'provenance',proof),
        jsonb_build_object('id',child,'question','Do you like glazing?','sources',array['chatgpt'],
                           'skip_if_yes',array[q]),
        jsonb_build_object('id',neutral,'question','Do you like watercolors?','sources',array['chatgpt']));
    displays := jsonb_build_array(jsonb_build_object('receipt',proof->>'receipt','evidence',evidence));
    if not private.replace_personality_questions(who,first,preview,cards,null)
       or private.publish_personality_claims(who,first,preview,null,'[]')
       or private.publish_personality_question_evidence(who,first,'[]')
       or private.publish_personality_question_evidence(who,first,jsonb_set(displays,'{0,evidence,0,id}','"wrong"'))
       or not private.publish_personality_question_evidence(who,first,displays)
       or private.publish_personality_question_evidence(who,first,jsonb_set(displays,'{0,evidence,0,date}','"changed"'))
    then raise exception 'Preview accepted missing, swapped or altered evidence'; end if;

    set local role authenticated;
    select payload into strict page from api.personality_claim_review(first);
    select array_agg(id order by "position") into ids from api.personality_questions(first);
    if page is distinct from '{"ready":false,"unavailable":false,"items":[]}'::jsonb
       or not api.answer_personality_question(first,ids[1],true)
       or not api.neutral_personality_question(first,ids[3])
    then raise exception 'Incorrect preview state'; end if;
    if exists(select from api.personality_questions(first)) then raise exception 'Unexpected preview child'; end if;
    item := pg_temp.review_item(first,q);
    token := item->>'receipt';
    if item->>'answer' is distinct from 'yes' or item->>'question' is distinct from 'true'
       or (select payload->'evidence' from api.personality_claim_evidence(first,q,token)) is distinct from evidence
       or pg_temp.review_item(first,neutral)->>'answer' is distinct from 'neutral'
       or (select payload->'evidence' from api.personality_claim_evidence(
            first,neutral,pg_temp.review_item(first,neutral)->>'receipt')) is distinct from '[]'::jsonb
       or exists(select from api.personality_claim_evidence(first,neutral,token))
       or api.edit_personality_claim(first,q,token,'correct','Unrelated statement',gen_random_uuid())
    then raise exception 'Missing or misattributed swipe'; end if;
    if not api.edit_personality_claim(first,q,token,'no','',edit)
       or not api.edit_personality_claim(first,q,token,'no','',edit)
       or api.edit_personality_claim(first,q,token,'neutral','',edit)
       or api.edit_personality_claim(first,q,token,'yes','',gen_random_uuid())
    then raise exception 'A stale or changed edit was accepted'; end if;
    if (select id from api.personality_questions(first)) is distinct from ids[2]
       or pg_temp.review_item(first,q)->>'answer' is distinct from 'no'
    then raise exception 'Swipe correction failed to reopen a child, duplicated or went stale'; end if;
    reset role;
    if (select count(*) from private.personality_claim_edits where user_id=who)<>1
       or not exists(select from private.personality_response_history where user_id=who and question_id=q
                      and provenance=proof and response='yes')
       or not exists(select from private.personality_claim_edits where user_id=who and question_id=q
                      and receipt=proof->>'receipt' and revision=preview and original_import_id=first
                      and model='preview-model' and evidence_ids=array['E1'] and prediction_sha256 is null)
    then raise exception 'History or original attribution corrupted'; end if;
    update private.personality_concept_aliases set concept_key='C'||repeat('d',32)
     where user_id=who and question_id=q;
    if not api.edit_personality_claim(first,q,pg_temp.review_item(first,q)->>'receipt','hide','',gen_random_uuid())
    then raise exception 'Hide refused'; end if;
    if not exists(select from private.personality_effective_responses(who)
                      where concept_key='C'||repeat('d',32) and response='no' and hidden and recency=1)
       or not api.edit_personality_claim(first,q,pg_temp.review_item(first,q)->>'receipt','reset','',gen_random_uuid())
    then raise exception 'Visibility lost a corrected alias'; end if;
    if pg_temp.review_item(first,q)->>'hidden' is distinct from 'true'
       or exists(select from api.personality_questions(first))
       or not api.edit_personality_claim(first,q,pg_temp.review_item(first,q)->>'receipt','restore','',gen_random_uuid())
    then raise exception 'Visibility replaced a verdict or lost the corrected alias'; end if;

    foreach bad in array array['not json','null','[]','{}','{"kind":"other","label":"  "}',
        '{"kind":"custom","label":"bad"}','{"kind":"other","label":123}',
        '{"kind":"other","label":"x","model":"fake"}',
        jsonb_build_object('kind','other','label',repeat('x',321))::text] loop
        if api.edit_personality_claim(first,u,'','add',bad,gen_random_uuid())
        then raise exception 'Invalid addition accepted'; end if;
    end loop;
    if not api.edit_personality_claim(first,u,'','add','{"kind":"interest","label":"  Jazz  "}',gen_random_uuid())
       or api.edit_personality_claim(first,'U'||repeat('a',32),'','add','{"kind":"interest","label":"jazz"}',gen_random_uuid())
       or not api.edit_personality_claim(first,u,pg_temp.review_item(first,u)->>'receipt','correct','Bebop',gen_random_uuid())
       or not api.edit_personality_claim(first,u,pg_temp.review_item(first,u)->>'receipt','reset','',gen_random_uuid())
    then raise exception 'Addition, duplicate or reset failed'; end if;
    if pg_temp.review_item(first,u)->>'label' is distinct from 'Jazz'
       or (select label from private.personality_latest_claim_edits(who) where claim_id=u) is distinct from 'Jazz'
       or exists(select from private.personality_claim_edits where user_id=who and claim_id=u
                  and (receipt is not null or model is not null or revision is distinct from preview))
    then raise exception 'User addition, duplicate check, reset or attribution failed'; end if;

    if not api.request_personality_analysis(first) then raise exception 'Sealing failed'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',first,'prediction_sha256',digest),now(),now()-interval '1 minute');
    update private.personality_jobs set completed_at=now() where user_id=who;
    select payload into strict page from api.personality_claim_review(first);
    if page->>'unavailable' is distinct from 'true' or page->>'ready' is distinct from 'false'
    then raise exception 'Legacy sealed report still pending'; end if;
    claims := jsonb_build_array(jsonb_build_object('id',k,'kind','interest','label','Ceramics',
        'reason','Wrote about ceramics','confidence','tentative','model','report-v1',
        'receipt',repeat('b',64),'evidence',evidence));
    extra := (claims->0)||jsonb_build_object('id','K'||repeat('0',32),'kind','experience',
                                              'label',repeat('長',321),'receipt',repeat('c',64));
    if private.publish_personality_claims(who,first,preview,digest,claims)
       or private.publish_personality_claims(who,first,rev,repeat('b',64),claims)
       or not private.publish_personality_claims(who,first,rev,digest,'[]')
    then raise exception 'Invalid claim scope accepted or empty report refused'; end if;
    if (select payload->>'ready' from api.personality_claim_review(first)) is distinct from 'true'
       or not private.publish_personality_claims(who,first,rev,digest,claims||extra)
       or private.publish_personality_claims(who,first,rev,digest,claims||claims)
       or private.publish_personality_claims(who,first,rev,digest,jsonb_set(claims,'{0,evidence}','[]'))
       or private.publish_personality_claims(who,first,rev,digest,jsonb_set(claims,'{0,evidence}',evidence||evidence))
       or private.publish_personality_claims(who,first,rev,digest,jsonb_set(claims,'{0,evidence,0,action}','""'))
       or private.publish_personality_claims(who,first,rev,digest,jsonb_set(claims,'{0,evidence,0,raw}','"private"'))
    then raise exception 'Report validation or sealed publication failed'; end if;
    set local role authenticated;
    select payload into strict page from api.personality_claim_review(first);
    item := pg_temp.review_item(first,k);
    token := item->>'receipt';
    if jsonb_array_length(page->'items')<>5 or page->'items'->1->>'id' is distinct from k
       or item->'answer' is distinct from 'null'::jsonb or item ?| array['evidence','model','provenance','revision']
       or (select payload->'evidence' from api.personality_claim_evidence(first,k,token)) is distinct from evidence
       or pg_temp.review_item(first,q)->>'evidence_count' is distinct from '1'
    then raise exception 'Model rank or on-demand evidence wrong, or swipe assigned to unrelated claim'; end if;
    perform set_config('request.jwt.claim.sub',other::text,true);
    if exists(select from api.personality_claim_evidence(first,k,token))
       or api.edit_personality_claim(first,k,token,'yes','',gen_random_uuid())
       or (select payload from api.personality_claim_review(first)) is distinct from
          '{"ready":false,"unavailable":false,"items":[]}'::jsonb
    then raise exception 'Cross-owner read or write'; end if;
    perform set_config('request.jwt.claim.sub',who::text,true);
    if not api.edit_personality_claim(first,k,token,'yes','',gen_random_uuid())
       or api.edit_personality_claim(first,k,token,'no','',gen_random_uuid())
    then raise exception 'A stale model verdict was accepted'; end if;
    if exists(select from api.personality_claim_evidence(first,k,token))
       or not api.edit_personality_claim(first,k,pg_temp.review_item(first,k)->>'receipt','correct','I make pottery',gen_random_uuid())
       or api.edit_personality_claim(first,k,pg_temp.review_item(first,k)->>'receipt','yes','',gen_random_uuid())
       or not api.edit_personality_claim(first,k,pg_temp.review_item(first,k)->>'receipt','hide','',gen_random_uuid())
    then raise exception 'Model change accepted stale or misleading verdict'; end if;
    item := pg_temp.review_item(first,k);
    stale := item->>'receipt';
    reset role;
    if item->>'hidden' is distinct from 'true' or item->>'correction' is distinct from 'I make pottery'
       or item->>'answer' is not null or private.personality_revision(who)<>rev
       or not exists(select from private.personality_latest_claim_edits(who) where claim_id=k and operation='correct'
                      and revision=rev and prediction_sha256=digest and model='report-v1' and receipt=repeat('b',64))
       or (select count(*) from private.personality_response_history where user_id=who)<>2
    then raise exception 'Correction changed input, lost attribution, or invented a swipe'; end if;

    -- A replacement reply changes visibility of the sealed report, not
    -- explicit additions or answers. Bind the next edit to the new receipt.
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_v4','current','Synthetic replacement',
            jsonb_build_object('import_id',second),now(),now());
    if not api.request_personality_analysis(second)
       or exists(select from api.personality_claim_review(first))
       or api.edit_personality_claim(first,k,stale,'restore','',gen_random_uuid())
       or pg_temp.review_item(second,k) is not null or pg_temp.review_item(second,u) is null
       or pg_temp.review_item(second,neutral)->>'answer' is distinct from 'neutral'
    then raise exception 'Replacement leaked an old report or lost a user fact'; end if;
    digest := repeat('d',64);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',second,'prediction_sha256',digest),now(),clock_timestamp()+interval '1 second');
    update private.personality_jobs set completed_at=now() where user_id=who;
    claims := jsonb_set(claims,'{0,receipt}',to_jsonb(repeat('e',64)));
    if not private.publish_personality_claims(who,second,rev,digest,claims)
       or api.edit_personality_claim(second,k,stale,'restore','',gen_random_uuid())
       or pg_temp.review_item(second,k)->>'hidden' is distinct from 'true'
       or pg_temp.review_item(second,k)->>'correction' is distinct from 'I make pottery'
       or not api.edit_personality_claim(second,k,pg_temp.review_item(second,k)->>'receipt','restore','',gen_random_uuid())
       or not api.edit_personality_claim(second,k,pg_temp.review_item(second,k)->>'receipt','reset','',gen_random_uuid())
       or not api.edit_personality_claim(second,k,pg_temp.review_item(second,k)->>'receipt','no','',gen_random_uuid())
    then raise exception 'Replacement failed to preserve an owner correction or reset'; end if;
    if not exists(select from private.personality_latest_claim_edits(who) where claim_id=k and operation='no'
                      and original_import_id=second and receipt=repeat('e',64) and prediction_sha256=digest)
    then raise exception 'Stable edits or new model attribution lost'; end if;
    -- The original evidence can be withdrawn independently of the answer.
    token := pg_temp.review_item(second,q)->>'receipt';
    if private.publish_personality_claims(who,second,rev,digest,claims,array['E1'])
       or not private.publish_personality_claims(who,second,rev,digest,'[]',array['E1'])
    then raise exception 'Excluded report evidence was accepted or withdrawal failed'; end if;
    if exists(select from api.personality_claim_evidence(second,q,token))
       or pg_temp.review_item(second,q)->>'evidence_count' is distinct from '0'
       or not exists(select from private.personality_response_history where user_id=who and question_id=q
                      and provenance=proof and response='yes')
       or not api.edit_personality_claim(second,q,pg_temp.review_item(second,q)->>'receipt','neutral','',gen_random_uuid())
    then raise exception 'Excluded display available or original swipe lost'; end if;
    if not exists (select from private.personality_latest_claim_edits(who) where question_id=q and import_id=second
                    and original_import_id=first and receipt=proof->>'receipt' and revision=preview)
    then raise exception 'New page rewrote the delivery of a historical answer'; end if;
    begin
        update private.personality_claim_edits set value='rewritten' where user_id=who;
        raise exception 'Edit could be rewritten';
    exception when check_violation then null;
    end;
    begin
        delete from private.personality_claim_edits where user_id=who;
        raise exception 'Edit could be deleted';
    exception when check_violation then null;
    end;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists(select from private.personality_claim_reports where user_id=who)
       or exists(select from private.personality_claims where user_id=who)
       or exists(select from private.personality_question_evidence where user_id=who)
       or exists(select from private.personality_claim_edits where user_id=who)
       or exists(select from api.personality_claim_review(second))
    then raise exception 'Review data survived disconnect'; end if;
end;
$test$;
rollback;
