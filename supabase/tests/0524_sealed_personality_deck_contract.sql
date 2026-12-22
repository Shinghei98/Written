-- Synthetic, transaction-local checks. Apply 0500 through 0524 first.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    digest text := repeat('d',64);
    rev text;
    cards jsonb;
    items jsonb;
    claims jsonb;
    card text;
    child text;
    children jsonb;
    tap text;
    detail jsonb;
    answer_count integer;
    fault text;
begin
    if to_regclass('private.personality_staged_previews') is not null
       or to_regclass('public.personality_question_signals') is not null
       or to_regprocedure('private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb)') is not null
       or to_regprocedure('private.store_personality_questions_0508(uuid,uuid,text,jsonb,text)') is not null
       or exists (select from pg_proc where pronamespace='private'::regnamespace
                   and proname like '%personality%preview%')
       or has_function_privilege('anon','api.personality_questions(uuid)','execute')
       or has_function_privilege('authenticated','private.personality_policy_cards(uuid,uuid)','execute')
       or has_function_privilege('authenticated','private.active_personality_input(uuid,uuid)','execute')
    then raise exception 'Unexpected publication surface'; end if;

    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'apple_music');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic',jsonb_build_object('import_id',reply),now());
    set constraints all immediate;
    if exists (select from private.personality_jobs where user_id=who)
       or exists (select from api.personality_questions(reply))
    then raise exception 'An upload started a job or released a card'; end if;

    set local role authenticated;
    if api.request_personality_analysis(gen_random_uuid()) is not false
       or api.request_personality_analysis(reply) is not true
    then raise exception 'Incorrect request scope'; end if;
    reset role;
    select revision into strict rev from private.personality_jobs
     where user_id=who and ready_at<=now() and completed_at is null;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    if private.replace_personality_questions(who,reply,rev,'[]',digest) is not false
       or exists (select from api.personality_questions(reply))
    then raise exception 'A result without a completed job was accepted'; end if;
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;

    with examples(n,wording,kind,intent) as (values
        (1,'Have you ever tried indoor climbing?','activity','activity_experience'),
        (2,'Do you enjoy indoor climbing?','activity','activity_preference'),
        (3,'Do you like Artist A?','artist','person_preference'),
        (4,'Do you like Artist B?','artist','person_preference'),
        (5,'Have you been to Cloud Bay?','city','place_visit')
    ), terms as (
        select n,wording,intent,'Q'||lpad(to_hex(n),24,'0') as q,'C'||lpad(to_hex(n),32,'0') as k,
               jsonb_build_object('category',kind,'policy_version','written-card-policy-v2')
               ||case when kind='artist' then '{"artist_type":"solo"}'::jsonb
                       when n=2 then jsonb_build_object('requires_yes','Q'||lpad('1',24,'0'))
                       else '{}'::jsonb end as policy,
               jsonb_build_array(jsonb_build_object('id','E'||n,'source','chatgpt','action','wrote',
                    'date','','context','Synthetic note')) as evidence
          from examples
    )
    select jsonb_agg(policy||jsonb_build_object(
        'id',q,'question',wording,'concept_key',k,
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',rev,
            'prediction_sha256',digest,'stage','sealed','selection',policy->>'policy_version',
            'question_id',q,'intent',intent,'concept_key',k,'policy',policy,'skip_if_yes','[]'::jsonb,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','receipt',lpad(to_hex(n),64,'0'),'evidence_ids',array['E'||n],
            'ontology',jsonb_build_object('selection_version',private.personality_card_selection(),
                     'selected',true,'decision',case when n=2 then 'conditional' else 'ready' end,
                     'proposition',lpad(to_hex(n),64,'0'))
        )||case when n in (3,4) then jsonb_build_object('music_rank',
             jsonb_build_object('session','this','strategy','overlap','action','like',
                                'role','modern.performer','private_field','secret'))
                else '{}'::jsonb end) order by n),
        jsonb_agg(jsonb_build_object('receipt',lpad(to_hex(n),64,'0'),'evidence',evidence)),
        jsonb_agg(jsonb_build_object('id','K'||lpad(to_hex(n),32,'0'),'kind','interest',
            'label','Synthetic interest','reason','Synthetic reason','confidence','tentative',
            'model','synthetic','receipt',repeat('b',64),'evidence',evidence)) filter (where n=3)
      into cards,items,claims from terms;

    perform set_config('written.card_selection',case private.personality_card_selection()
        when 'written-cards-13' then 'written-cards-12'
        when 'written-cards-12' then 'written-cards-11' else 'written-cards-10' end,true);
    if private.replace_personality_questions(who,reply,rev,cards,digest) is not false
       or private.replace_personality_questions(who,reply,rev,'[]',digest) is not false
       or private.publish_personality_question_evidence(who,reply,'[]') is not false
       or private.publish_personality_claims(who,reply,rev,digest,'[]') is not false
    then raise exception 'Retired writer accepted'; end if;
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    if private.replace_personality_questions(who,reply,rev,
            jsonb_set(cards,'{0,provenance,ontology,selection_version}','"written-cards-10"'),digest) is not false
       or private.replace_personality_questions(who,reply,rev,'[]',null) is not false
       or private.replace_personality_questions(who,reply,rev,
            jsonb_set(cards,'{0,provenance,stage}','"preview"'),digest) is not false
       or private.replace_personality_questions(who,reply,rev,cards-0,digest) is not false
       or private.replace_personality_questions(who,reply,rev,cards,repeat('e',64)) is not false
    then raise exception 'Partial deck, invalid parent or wrong receipt accepted'; end if;
    if private.replace_personality_questions(who,reply,rev,cards,digest) is not true
    then raise exception 'Verified deck refused'; end if;
    if private.publish_personality_question_evidence(who,reply,'[]') is not false
       or exists (select from api.personality_questions(reply))
    then raise exception 'Missing evidence accepted'; end if;
    if private.publish_personality_question_evidence(who,reply,items) is not true
    then raise exception 'Verified evidence refused'; end if;
    if exists (select from api.personality_questions(reply))
    then raise exception 'Questions escaped before claim report'; end if;
    if private.publish_personality_claims(who,reply,rev,digest,claims) is not true
    then raise exception 'Verified claim report refused'; end if;
    if private.replace_personality_questions(who,reply,rev,'[]',digest) is not false
    then raise exception 'Same report published twice'; end if;

    set local role authenticated;
    if (select count(*) from api.personality_questions(reply))<>4
       or exists(select from api.personality_questions(gen_random_uuid()))
    then raise exception 'Incorrect playable set'; end if;
    select id,follow_ups into strict card,children from api.personality_questions(reply) where "position"=1;
    child:=children#>>'{0,id}';
    if jsonb_array_length(children)<>1 or child is null or children#>>'{0,position}'<>'2'
       or (children->0)-array['id','question','position']<>'{}'
       or api.answer_personality_question(reply,child,true) is not false
    then raise exception 'Child privacy or prior-answer gate failed'; end if;
    if api.answer_personality_question(reply,card,true) is not true
       or api.answer_personality_question(reply,card,true) is not true
       or api.answer_personality_question(reply,card,false) is not false
    then raise exception 'Parent answer or retry failed'; end if;
    if not exists (select from api.personality_questions(reply) where id=child)
       or api.neutral_personality_question(reply,child) is not true
    then raise exception 'Conditional child unavailable'; end if;
    select id into strict tap from api.personality_questions(reply) where "position"=3;
    if api.answer_personality_question(reply,tap,false) is not true
    then raise exception 'Music swipe failed'; end if;
    select music_rank into strict detail from api.personality_questions(reply) where "position"=4;
    if detail#>>'{answered,0,answer}' is distinct from 'no' or detail ? 'private_field'
    then raise exception 'Music ranking restoration failed'; end if;

    select payload#>'{items,0}' into strict detail from api.personality_claim_review(reply);
    if (select payload#>>'{evidence,0,id}' from api.personality_claim_evidence(
          reply,detail->>'id',detail->>'receipt')) is distinct from 'E3'
       or api.edit_personality_claim(reply,detail->>'id',detail->>'receipt','hide','',gen_random_uuid()) is not true
    then raise exception 'Claim evidence or edit failed'; end if;
    select id into strict tap from api.personality_questions(reply) where "position"=5;
    perform set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
    if exists(select from api.personality_questions(reply))
       or api.answer_personality_question(reply,tap,true) is not false
    then raise exception 'Wrong owner'; end if;
    reset role;
    perform set_config('request.jwt.claim.sub',who::text,true);
    if api.request_personality_analysis(reply) is not true
       or not exists (select from private.personality_jobs where user_id=who and completed_at is not null)
    then raise exception 'Retry restarted a complete job'; end if;

    update public.source_connections set last_distilled_at=clock_timestamp()+interval '1 second'
     where user_id=who and source='apple_music';
    if exists (select from api.personality_questions(reply))
       or api.answer_personality_question(reply,tap,true) is not false
    then raise exception 'A stale result remained playable'; end if;
    if api.request_personality_analysis(reply) is not true then raise exception 'Refresh failed'; end if;
    select revision into strict rev from private.personality_jobs
     where user_id=who and ready_at<=now() and completed_at is null;
    digest:=repeat('e',64);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values(who,'chatgpt','personality_result','current',jsonb_build_object('import_id',reply,
            'prediction_sha256',digest),now(),clock_timestamp()+interval '1 second');
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;
    if private.replace_personality_questions(who,reply,rev,'[]',digest) is not true
       or private.publish_personality_question_evidence(who,reply,'[]') is not true
       or private.publish_personality_claims(who,reply,rev,digest,'[]') is not true
    then raise exception 'An empty final deck could not be sealed'; end if;
    -- Even without an input change, a restored phone must refresh stale or
    -- incomplete results. A matching empty report is ready, never a retry loop.
    foreach fault in array array['old release','missing report','provider','digest','missing receipt'] loop
        if api.request_personality_analysis(reply) is not true
           or not exists (select from private.personality_jobs where user_id=who and completed_at is not null)
        then raise exception 'Reusable empty result was requeued'; end if;
        if fault='old release' then
            update private.personality_claim_reports set selection_version='written-cards-10' where user_id=who;
        elsif fault='missing report' then
            delete from private.personality_claim_reports where user_id=who;
        else
            insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,
                                                 distilled_at,removed_at,removed_reason)
            select who,'chatgpt','personality_result','current',jsonb_build_object(
                'import_id',reply,'provider',case when fault='provider' then 'gemini' else 'chatgpt' end,
                'prediction_sha256',case when fault='digest' then repeat('a',64) else digest end),
                now(),max(distilled_at)+interval '1 second',
                case when fault='missing receipt' then clock_timestamp() end,
                case when fault='missing receipt' then 'superseded' end
            from public.distilled_records where user_id=who;
        end if;
        if api.request_personality_analysis(reply) is not true then raise exception 'Retry denied'; end if;
        if not exists(select from private.personality_jobs where user_id=who and completed_at is null)
           or exists(select from public.summary_distilled_records
                      where user_id=who and data_type='personality_result' and removed_at is null)
        then raise exception 'Stale result was reused for %',fault; end if;

        insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
        select who,'chatgpt','personality_result','current',
               jsonb_build_object('import_id',reply,'prediction_sha256',digest),
               now(),max(distilled_at)+interval '1 second'
          from public.distilled_records where user_id=who;
        update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;
        if private.replace_personality_questions(who,reply,rev,'[]',digest) is not true
           or private.publish_personality_question_evidence(who,reply,'[]') is not true
           or private.publish_personality_claims(who,reply,rev,digest,'[]') is not true
        then raise exception 'A repaired same-digest publication failed for %',fault; end if;
    end loop;
    select count(*) into answer_count from private.personality_response_history
     where user_id=who and provenance->>'stage'='sealed';
    if exists (select from api.personality_questions(reply))
       or (select payload->>'ready' from api.personality_claim_review(reply)) is distinct from 'true'
       or answer_count<>3 or (select count(*) from private.personality_claim_edits where user_id=who)<>1
       or not exists (select from private.personality_source_generations where user_id=who and source='@feedback')
    then raise exception 'Empty result, answers, feedback or edit lost'; end if;
end;
$test$;
rollback;
