-- Disposable synthetic data only. Exercise the existing phone RPCs against
-- an old worker, changing previews and a completed worker publication.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    preview text;
    full_rev text;
    digest text := repeat('f',64);
    legacy jsonb;
    cards jsonb;
    sealed jsonb;
    first_receipt jsonb;
    changed jsonb;
    bad jsonb;
    original text;
    tokens text[];
    replaced text;
    restored text;
    last_token text;
    alias_key text := 'C'||repeat('a',32);
    tbl text;
begin
    foreach tbl in array array['private.personality_questions','private.personality_response_history'] loop
        if not (select relrowsecurity from pg_class where oid=tbl::regclass)
           or has_column_privilege('anon',tbl,'provenance','select,insert,update')
           or has_column_privilege('authenticated',tbl,'provenance','select,insert,update')
        then raise exception 'Private card provenance exposed'; end if;
    end loop;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values (who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values ('library-photos',who::text||'/internal-import.json',who::text,'1');
    preview := private.personality_preview_revision(who);
    select jsonb_agg(jsonb_build_object(
        'id','Q'||repeat(i,24),'question',wording,'concept_key','C'||repeat(i,32),
        'sources',array['chatgpt'],'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,
            'revision',preview,'prediction_sha256',null,'stage','preview','question_id','Q'||repeat(i,24),
            'concept_key','C'||repeat(i,32),'skip_if_yes','[]'::jsonb,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'receipt',repeat(i,64),'model','fixture-v1','evidence_ids',array['item-'||i]
        )) order by i)
      into cards from (values ('1','Do you like cafés?'),('2','Do you like jazz?'),
                              ('3','Do you like hiking?'),('4','Do you enjoy baking?')) as t(i,wording);
    first_receipt := cards->0->'provenance';
    legacy := jsonb_build_array((cards->0)-'provenance',(cards->3)-'provenance');
    if not private.replace_personality_questions(who,reply,preview,legacy,null)
    then raise exception 'Legacy publication failed'; end if;
    select array_agg(id order by "position") into tokens from api.personality_questions(reply);
    original := tokens[1];
    if not api.answer_personality_question(reply,tokens[2],false)
    then raise exception 'Legacy response rejected'; end if;

    -- An invalid item must fail the whole batch before replacing any rows.
    for bad in select value from jsonb_array_elements(jsonb_build_array(
        null, '[]'::jsonb, '{}'::jsonb, first_receipt-'prediction_sha256',
        first_receipt||'{"schema":"other"}'::jsonb,
        first_receipt||jsonb_build_object('owner',gen_random_uuid()),
        first_receipt||jsonb_build_object('import_id',gen_random_uuid()),
        first_receipt||jsonb_build_object('revision',digest),
        first_receipt||jsonb_build_object('prediction_sha256',digest),
        first_receipt||jsonb_build_object('question_id',cards->1->>'id'),
        first_receipt||jsonb_build_object('wording_sha256',digest),
        first_receipt||jsonb_build_object('concept_key',alias_key),
        first_receipt||jsonb_build_object('skip_if_yes',array[cards->1->>'id']),
        first_receipt||'{"stage":"sealed"}'::jsonb,
        first_receipt||jsonb_build_object('receipt',repeat('A',64)),
        first_receipt||'{"model":"  "}'::jsonb, first_receipt||'{"model":1}'::jsonb,
        first_receipt||'{"evidence_ids":null}'::jsonb, first_receipt||'{"evidence_ids":[]}'::jsonb,
        first_receipt||'{"evidence_ids":[1]}'::jsonb, first_receipt||'{"evidence_ids":[" "]}'::jsonb,
        first_receipt||'{"evidence_ids":["x","x"]}'::jsonb
    )) loop
        if private.replace_personality_questions(who,reply,preview,jsonb_set(cards,'{0,provenance}',bad),null)
        then raise exception 'Invalid provenance accepted'; end if;
    end loop;
    if private.replace_personality_questions(who,reply,preview,cards||legacy,null)
       or private.replace_personality_questions(who,reply,preview,
            jsonb_set(cards,'{1,provenance,receipt}',first_receipt->'receipt'),null)
       or (select id from api.personality_questions(reply)) is distinct from original
       or exists (select from private.personality_concept_aliases where user_id=who and question_id=cards->1->>'id')
    then raise exception 'Ambiguous receipt accepted or invalid batch changed state'; end if;

    if not private.replace_personality_questions(who,reply,preview,cards,null)
       or api.answer_personality_question(reply,original,true)
    then raise exception 'A pending legacy swipe inherited a receipt'; end if;
    set local role authenticated;
    select array_agg(id order by "position") into tokens from api.personality_questions(reply);
    if cardinality(tokens) is distinct from 3
       or exists (select from api.personality_questions(reply) q
                   where to_jsonb(q)-array['id','question','position','skip_if_yes'] <> '{}'::jsonb
                      or id !~ '^Q[0-9a-f]{24}$')
    then raise exception 'Phone contract changed'; end if;
    reset role;

    -- Same import, revision, question ID and wording. A -> B -> A and
    -- removal followed by reinsertion must each retire the prior token.
    changed := jsonb_set(cards,'{0,provenance}',first_receipt||jsonb_build_object(
        'receipt',repeat('b',64),'model','fixture-v2','evidence_ids',array['another-item']));
    if not private.replace_personality_questions(who,reply,preview,changed,null)
       or api.neutral_personality_question(reply,tokens[1])
    then raise exception 'Old swipe redirected to a different model'; end if;
    select id into strict replaced from api.personality_questions(reply) where "position"=1;
    if not private.replace_personality_questions(who,reply,preview,cards,null)
       or api.answer_personality_question(reply,replaced,false)
       or api.answer_personality_question(reply,tokens[1],true)
    then raise exception 'An old token was reused'; end if;
    select id into strict restored from api.personality_questions(reply) where "position"=1;
    if not private.replace_personality_questions(who,reply,preview,cards-0,null)
       or not private.replace_personality_questions(who,reply,preview,cards,null)
       or api.neutral_personality_question(reply,restored)
       or not private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'A removed token survived'; end if;
    select id into strict restored from api.personality_questions(reply) where "position"=1;
    update private.personality_concept_aliases set concept_key=alias_key
     where user_id=who and question_id=cards->0->>'id';
    set local role authenticated;
    if not api.answer_personality_question(reply,restored,true)
       or not api.neutral_personality_question(reply,tokens[2])
       or not api.request_personality_analysis(reply)
    then raise exception 'Preview, unchanged token or neutral response failed'; end if;
    reset role;

    full_rev := private.personality_revision(who);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    select jsonb_agg(jsonb_set(item,'{provenance}',(item->'provenance')||jsonb_build_object(
                  'revision',full_rev,'prediction_sha256',digest,'stage','sealed','model','fixture-v3',
                  'receipt',repeat('a'||ord::text,32))) order by ord)
      into sealed from jsonb_array_elements(cards) with ordinality a(item,ord);
    if private.replace_personality_questions(who,reply,full_rev,cards,digest)
       or not private.replace_personality_questions(who,reply,full_rev,sealed,digest)
       or api.answer_personality_question(reply,tokens[3],false)
       or not api.answer_personality_question(reply,restored,true)
       or not api.neutral_personality_question(reply,tokens[2])
       or api.answer_personality_question(reply,restored,false)
    then raise exception 'Seal accepted a stale swipe or invalidated a retry'; end if;
    select id into strict last_token from api.personality_questions(reply);
    if not api.answer_personality_question(reply,last_token,false)
       or not api.answer_personality_question(reply,last_token,false)
    then raise exception 'Sealed swipe or retry failed'; end if;

    -- Only the third answer used the seal. The last card was answered by
    -- the old client before any binding existed. No receipt may be inferred.
    if (select count(*) from private.personality_response_history where user_id=who) <> 4
       or exists (
          select from (values
              (cards->0, 'yes', first_receipt, alias_key),
              (cards->1, 'neutral', cards->1->'provenance', cards->1->>'concept_key'),
              (cards->2, 'no', sealed->2->'provenance', cards->2->>'concept_key'),
              (cards->3, 'no', null, cards->3->>'concept_key')
          ) as expected(card,choice,proof,concept)
          left join private.personality_response_history h on h.user_id=who
              and h.import_id=reply and h.question_id=card->>'id'
          where h.answered_at is null or (h.response,h.provenance,h.concept_key,h.question,h.origin)
              is distinct from (choice,proof,concept,card->>'question','live'::text)
       )
    then raise exception 'An answer did not match its original delivery'; end if;
    begin
        update private.personality_response_history set provenance=null
         where user_id=who and question_id=cards->0->>'id';
        raise exception 'Receipt could be removed';
    exception when check_violation then null;
    end;
    begin
        update private.personality_response_history set provenance=sealed->3->'provenance'
         where user_id=who and question_id=cards->3->>'id';
        raise exception 'Legacy answer could be relabeled';
    exception when check_violation then null;
    end;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists (select from private.personality_response_history where user_id=who)
       or exists (select from private.personality_questions where user_id=who)
    then raise exception 'Receipts survived disconnect'; end if;
end;
$test$;
rollback;
