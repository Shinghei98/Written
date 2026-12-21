-- Synthetic owner only. Run after 0521, alongside the 0516 and 0518 contracts.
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
    suggestion text := 'K'||repeat('1',32);
    corrected text := 'K'||repeat('2',32);
    answered text := 'K'||repeat('3',32);
    swipe text := 'Q'||repeat('4',24);
    addition text := 'U'||repeat('5',32);
    claims jsonb;
    page jsonb;
    token text;
    generation text;
    step record;
    edits jsonb;
begin
    if private.personality_card_selection() is distinct from 'written-cards-10'
       or has_function_privilege('authenticated',
           'private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])','execute')
       or has_function_privilege('authenticated','private.current_personality_writer()','execute')
       or has_function_privilege('anon','api.personality_claim_review(uuid)','execute')
    then raise exception 'Unexpected selector or access'; end if;

    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not api.request_personality_analysis(reply) then raise exception 'Failed synthetic enqueue'; end if;
    rev := private.personality_revision(who);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    insert into private.personality_response_history(user_id,import_id,question_id,question,response)
    values(who,reply,swipe,'Have you tried climbing?','yes');

    select jsonb_agg(jsonb_build_object('id',k,'kind','interest','label',label,'reason','Synthetic evidence',
        'confidence','tentative','model','synthetic','receipt',encode(sha256(convert_to(k,'UTF8')),'hex'),
        'evidence','[{"id":"E1","source":"chatgpt","action":"wrote","date":"","context":"A note"}]'::jsonb))
      into claims from (values(suggestion,'Racing'),(corrected,'Cycling'),(answered,'Knitting')) v(k,label);
    set local written.card_selection = 'written-cards-10';
    if private.publish_personality_claims(who,reply,rev,digest,claims) is distinct from true
    then raise exception 'Current report refused'; end if;
    if (select selection_version from private.personality_claim_reports where user_id=who)
       is distinct from 'written-cards-10'
    then raise exception 'Unversioned current report'; end if;

    -- A phone never provides a writer stamp. Its edits must still work.
    set local written.card_selection = '';
    set local role authenticated;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'ready' is distinct from 'true' or jsonb_array_length(page->'items')<>4
       or pg_temp.item(reply,suggestion)->>'confidence' is distinct from 'tentative'
    then raise exception 'Current claims missing'; end if;
    token := pg_temp.item(reply,suggestion)->>'receipt';
    for step in select * from (values
        (1,answered,'no',''),(2,answered,'hide',''),(3,corrected,'correct','I repair bicycles.'),
        (4,addition,'add','{"kind":"experience","label":"Kayaking"}')
    ) v(n,k,op,val) order by n loop
        if api.edit_personality_claim(reply,step.k,
            coalesce(pg_temp.item(reply,step.k)->>'receipt',''),step.op,step.val,gen_random_uuid())
            is distinct from true
        then raise exception 'User change refused: %',step.op; end if;
    end loop;
    reset role;
    select jsonb_agg(e order by seq) into edits from private.personality_claim_edits e where user_id=who;

    -- Simulate earlier reports under an otherwise identical import and digest.
    foreach generation in array array[null::text,'written-cards-9'] loop
        update private.personality_claim_reports set selection_version=generation where user_id=who;
        perform set_config('written.card_selection',coalesce(generation,''),true);
        if private.store_personality_questions_0508(who,reply,rev,'[]',null) is distinct from false
           or private.publish_personality_claims(who,reply,rev,digest,'[]') is distinct from false
           or private.publish_personality_claims(who,reply,rev,digest,claims) is distinct from false
        then raise exception 'Stale worker could replace the report'; end if;
        set local role authenticated;
        select payload into strict page from api.personality_claim_review(reply);
        if page->>'ready' is distinct from 'false' or page->>'unavailable' is distinct from 'true'
           or pg_temp.item(reply,suggestion) is not null
           or exists(select from api.personality_claim_evidence(reply,suggestion,token))
           or api.edit_personality_claim(reply,suggestion,token,'yes','',gen_random_uuid())
        then raise exception 'Obsolete model suggestion is still actionable'; end if;
        if pg_temp.item(reply,swipe)->>'answer' is distinct from 'yes'
           or pg_temp.item(reply,addition)->>'label' is distinct from 'Kayaking'
           or pg_temp.item(reply,corrected)->>'correction' is distinct from 'I repair bicycles.'
           or pg_temp.item(reply,answered)->>'answer' is distinct from 'no'
           or pg_temp.item(reply,answered)->>'hidden' is distinct from 'true'
           or (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(
                   reply,corrected,pg_temp.item(reply,corrected)->>'receipt')) is distinct from 'E1'
        then raise exception 'An explicit answer, correction, control or citation was lost'; end if;
        reset role;
    end loop;
    if edits is distinct from (select jsonb_agg(e order by seq) from private.personality_claim_edits e
                               where user_id=who)
       or (select count(*) from private.personality_claims where user_id=who)<>3
       or (select count(*) from private.personality_response_history where user_id=who)<>1
       or exists(select from private.personality_jobs where user_id=who and completed_at is null)
    then raise exception 'Visibility changes rewrote history or requeued the report'; end if;

    -- An empty current inventory still has its own report header.
    set local written.card_selection = 'written-cards-10';
    if private.publish_personality_claims(who,reply,rev,digest,'[]') is distinct from true
    then raise exception 'Current empty report rejected'; end if;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'ready' is distinct from 'true' or pg_temp.item(reply,suggestion) is not null
       or pg_temp.item(reply,swipe)->>'answer' is distinct from 'yes'
       or pg_temp.item(reply,addition)->>'label' is distinct from 'Kayaking'
       or edits is distinct from (select jsonb_agg(e order by seq) from private.personality_claim_edits e
                                  where user_id=who)
    then raise exception 'Empty report changed history or revived a suggestion'; end if;
end;
$test$;
rollback;
