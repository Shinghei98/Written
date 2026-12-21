-- Synthetic owner, source and game. Run after 0521. No worker or live receipts.
begin;
set local lock_timeout = '3s';
set local written.card_selection = 'written-cards-10';

create function pg_temp.template(who uuid,n text,wording text,kind text,intent text,
                                links jsonb default '{}',skips text[] default '{}')
returns jsonb language sql stable as $$
    with params as (
        select 'Q'||repeat(n,24) as q,'C'||repeat(n,32) as k,
               jsonb_build_object('policy_version','written-card-policy-v2','category',kind)||links as pol
    )
    select jsonb_build_array(pol||jsonb_build_object(
        'id',q,'question',wording,'concept_key',k,'sources',array['steam'],'skip_if_yes',skips,
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'prediction_sha256',null,'stage','preview',
            'selection',pol->>'policy_version','policy',pol,'question_id',q,'intent',intent,
            'concept_key',k,'dependencies',array['steam'],'skip_if_yes',skips,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','evidence_ids',array['E'||n],
            'ontology',jsonb_build_object('selection_version',private.personality_card_selection(),'selected',true,
                'proposition',encode(sha256(convert_to(q||who::text,'UTF8')),'hex'),
                'decision',case when links ? 'requires_yes' then 'conditional' else 'ready' end)
        ))) from params
$$;
create function pg_temp.bound(who uuid,reply uuid,rev text,templates jsonb)
returns jsonb language sql immutable as $$
    select jsonb_agg(c||jsonb_build_object('provenance',
           private.bind_personality_preview(who,reply,rev,c->'provenance')) order by n)
      from jsonb_array_elements(templates) with ordinality a(c,n)
$$;
create function pg_temp.displays(cards jsonb) returns jsonb language sql immutable as $$
    select jsonb_agg(jsonb_build_object('id',c->>'id','receipt',c#>>'{provenance,receipt}',
           'evidence',jsonb_build_array(jsonb_build_object('id',c#>>'{provenance,evidence_ids,0}',
            'source','steam','action','played','date','','context','Synthetic evidence'))) order by n)
      from jsonb_array_elements(cards) with ordinality a(c,n)
$$;

-- The upgrade runner seeds this before 0516, then exercises the new deck.
-- In the standalone post-migration contract, install the expected alias first.
create function pg_temp.enjoyment_key() returns text language sql immutable as $$
    select 'C'||left(encode(sha256(convert_to('activity_preference'||chr(31)||'C'||repeat('4',32),
                                              'UTF8')),'hex'),32)
$$;
create function pg_temp.seed_enjoyment(who uuid) returns void language plpgsql as $$
declare
    old_reply uuid := gen_random_uuid();
    old_card jsonb := pg_temp.template(who,'4','Do you enjoy climbing?','activity','activity_preference',
                                      jsonb_build_object('requires_yes','Q'||repeat('5',24)));
begin
    old_card := pg_temp.bound(who,old_reply,repeat('a',64),
        jsonb_set(old_card,'{0,provenance,ontology,selection_version}','"written-cards-4"'))->0;
    insert into private.personality_response_history
        (user_id,import_id,question_id,question,concept_key,response,answered_at,provenance)
    values(who,old_reply,old_card->>'id',old_card->>'question',old_card->>'concept_key',
           'yes',now(),old_card->'provenance');
end;
$$;
create function pg_temp.check_enjoyment(who uuid,reply uuid) returns void language plpgsql as $$
declare
    rev text := private.personality_preview_revision(who);
    cards jsonb;
    participation text;
    interest text;
begin
    if (select concept_key from private.personality_concept_aliases
          where user_id=who and question_id='Q'||repeat('4',24)) is distinct from pg_temp.enjoyment_key()
       or not exists(select from private.personality_response_history where user_id=who
                      and question_id='Q'||repeat('4',24) and concept_key='C'||repeat('4',32)
                      and response='yes' and provenance->>'concept_key'=concept_key)
    then raise exception 'Old enjoyment alias or signed vote changed incorrectly'; end if;
    cards := pg_temp.template(who,'5','Have you tried climbing?','activity','activity_experience')||
             pg_temp.template(who,'4','Do you enjoy climbing?','activity','activity_preference',
                              jsonb_build_object('requires_yes','Q'||repeat('5',24)))||
             pg_temp.template(who,'6','Are you interested in climbing?','topic','concept_preference');
    cards := jsonb_set(jsonb_set(cards,'{1,concept_key}',to_jsonb(pg_temp.enjoyment_key())),
                      '{1,provenance,concept_key}',to_jsonb(pg_temp.enjoyment_key()));
    cards := jsonb_set(jsonb_set(cards,'{2,concept_key}',to_jsonb('C'||repeat('4',32))),
                      '{2,provenance,concept_key}',to_jsonb('C'||repeat('4',32)));
    if not private.replace_personality_questions(who,reply,rev,pg_temp.bound(who,reply,rev,cards),null)
    then raise exception 'Activity publication failed'; end if;
    select id into strict participation from api.personality_questions(reply) where "position"=1;
    select id into strict interest from api.personality_questions(reply) where "position"=3;
    if not api.answer_personality_question(reply,participation,false)
    then raise exception 'Participation No refused'; end if;
    if (select id from api.personality_questions(reply)) is distinct from interest
    then raise exception 'Participation No retired general interest'; end if;
end;
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    next_reply uuid := gen_random_uuid();
    aggregate_packet text := repeat('f',64);
    played text := 'Q'||repeat('1',24);
    detail text := 'K'||repeat('b',32);
    play jsonb := pg_temp.template(who,'1','Have you ever played Cloud Bay?','game','game_experience');
    like_game jsonb := pg_temp.template(who,'2','Do you like Cloud Bay?','game','game_preference',
                                       jsonb_build_object('requires_yes',played));
    other_game jsonb := pg_temp.template(who,'3','Have you ever played Day Hill?','game','game_experience');
    legacy jsonb := jsonb_set(play,'{0,provenance,ontology,selection_version}','"written-cards-4"') ||
                    jsonb_set(other_game,'{0,provenance,ontology,selection_version}','"written-cards-9"');
    rev text;
    src_version text;
    bad jsonb;
    cards jsonb;
    old_token text;
    child_token text;
    edit_token text;
    original jsonb;
    answered jsonb;
begin
    if private.personality_card_selection() is distinct from 'written-cards-10'
       or has_function_privilege('authenticated','private.replace_personality_questions(uuid,uuid,text,jsonb,text)','execute')
       or has_function_privilege('authenticated','private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)','execute')
       or has_function_privilege('authenticated','private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb)','execute')
       or has_function_privilege('authenticated','private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb,text[])','execute')
    then raise exception 'Wrong selector or public writer'; end if;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'steam');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    rev := private.personality_preview_revision(who);
    src_version := private.personality_source_version(who,array['steam']);
    if rev is null or src_version is null then raise exception 'Missing synthetic input'; end if;

    -- Simulate an upgrade in place. One v4 Yes already has immutable history.
    -- The other card still has a token held by an older client.
    cards := pg_temp.bound(who,reply,rev,legacy);
    insert into private.personality_questions(user_id,import_id,revision,question_id,card_id,ordinal,
                                             question,concept_key,provenance,answer,answered_at)
    select who,reply,rev,c->>'id','Q'||repeat(n::text,24),n,c->>'question',c->>'concept_key',c->'provenance',
           case when n=1 then true end,case when n=1 then now() end
      from jsonb_array_elements(cards) with ordinality a(c,n);
    insert into private.personality_card_policies(user_id,question_id,revision,ordinal,policy,skip_if_yes,selection_version)
    select user_id,question_id,revision,ordinal,provenance->'policy',skip_if_yes,
           case when answer is null then 'written-cards-9' end
      from private.personality_questions where user_id=who;
    insert into private.personality_staged_previews(user_id,sources,packet,version,cards,items,expires_at,
                                                   activated_import_id,activated_revision,selection_version)
    values(who,array['steam'],'primary',src_version,legacy,pg_temp.displays(legacy),now()+interval '1 hour',
           reply,rev,'written-cards-9');
    if private.activate_personality_previews(who,reply) is distinct from 0
    then raise exception 'Earlier activation counted a stale staged packet'; end if;
    select card_id into strict old_token from private.personality_questions where user_id=who and answer is null;
    select to_jsonb(h) into strict original from private.personality_response_history h where h.user_id=who;
    set local role authenticated;
    if exists(select from api.personality_questions(reply))
       or api.answer_personality_question(reply,old_token,true)
       or api.neutral_personality_question(reply,old_token)
    then raise exception 'Old pending card can still be shown or answered'; end if;
    reset role;

    -- All inputs have consistent policy and provenance. These previously valid
    -- policies must be rejected even when submitted beside a current card.
    foreach bad in array array[
        legacy, play||(legacy-0), play#-'{0,provenance,ontology,selection_version}',
        jsonb_set(play,'{0,provenance,_refresh}','true'),
        pg_temp.template(who,'8','Have you ever played Star Way?','game','game_experience',
                         '{"policy_version":"written-card-policy-v1"}'),
        pg_temp.template(who,'4','Do you like Cloud Bay?','game','game_preference'),
        pg_temp.template(who,'5','Have you visited Mist Hill?','city','place_visit',
                         jsonb_build_object('inherit_ids',array[detail])),
        pg_temp.template(who,'6','Do you like Band B?','artist','person_preference',
                         jsonb_build_object('artist_type','group','auto_verify_ids',array[detail])),
        play||pg_temp.template(who,'7','Do you like racing?','topic','concept_preference','{}',array[played])
    ] loop
        cards := pg_temp.bound(who,reply,rev,bad);
        if private.replace_personality_questions(who,reply,rev,cards,null) is distinct from false
        then raise exception 'Legacy replacement accepted: %',bad; end if;
        if private.merge_personality_preview(who,reply,rev,cards,pg_temp.displays(cards)) is not null
        then raise exception 'Legacy merge accepted: %',bad; end if;
        if private.stage_personality_preview(who,array['steam'],src_version,bad,pg_temp.displays(bad)) is distinct from false
        then raise exception 'Legacy staging accepted: %',bad; end if;
    end loop;

    -- A fresh merge must discard the stale pending card while preserving the
    -- old play receipt. Only the independently reviewed preference can appear.
    cards := pg_temp.bound(who,reply,rev,play||like_game);
    if private.merge_personality_preview(who,reply,rev,cards,pg_temp.displays(cards)) is distinct from 1
    then raise exception 'Current merge failed or old direct answer lost'; end if;
    -- A direct preview replacement must retain the new policy separately
    -- from the historical answer for the next independent staged append.
    if not private.replace_personality_questions(who,reply,rev,cards,null)
    then raise exception 'Current direct replacement failed'; end if;
    if not private.publish_personality_question_evidence(who,reply,pg_temp.displays(cards))
    then raise exception 'Current direct replacement evidence failed'; end if;
    set local role authenticated;
    select id into strict child_token from api.personality_questions(reply) where question='Do you like Cloud Bay?';
    select item->>'receipt' into strict edit_token from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=played and item->>'answer'='yes';
    if not api.edit_personality_claim(reply,played,edit_token,'neutral','',gen_random_uuid())
    then raise exception 'Direct play edit refused'; end if;
    if exists(select from api.personality_questions(reply))
       or api.answer_personality_question(reply,child_token,true)
    then raise exception 'Neutral failed to retire the parent or close the child'; end if;
    select item->>'receipt' into strict edit_token from api.personality_claim_review(reply) r,
        jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=played;
    if not api.edit_personality_claim(reply,played,edit_token,'yes','',gen_random_uuid())
    then raise exception 'Correction refused'; end if;
    if not api.answer_personality_question(reply,child_token,false)
    then raise exception 'Explicit correction did not reopen an independently answerable child'; end if;
    if exists(select from api.personality_questions(reply))
    then raise exception 'Answered child returned'; end if;
    reset role;
    if not private.stage_personality_preview(who,array['steam'],src_version,other_game,pg_temp.displays(other_game))
    then raise exception 'Current stage refused'; end if;
    if private.activate_personality_previews(who,reply) is distinct from 1
    then raise exception 'Current stage did not activate'; end if;
    if (select question from api.personality_questions(reply)) is distinct from 'Have you ever played Day Hill?'
       or (select id from api.personality_questions(reply))=old_token
       or (select count(*) from private.personality_response_history where user_id=who)<>2
       or original is distinct from (select to_jsonb(h) from private.personality_response_history h
                                    where h.user_id=who and h.question_id=played)
    then raise exception 'Current staged card missing, old token reused, or direct history changed'; end if;

    -- An empty delta leaves the card alone. An empty completed review for
    -- this source retires it without removing either vote or its edits.
    select jsonb_agg(h order by h.question_id) into answered
      from private.personality_response_history h where h.user_id=who;
    if private.merge_personality_preview(who,reply,rev,'[]','[]') is distinct from 1
    then raise exception 'Empty delta withdrew current cards'; end if;
    if private.merge_personality_preview(who,reply,rev,'[]','[]',array['steam']) is distinct from 0
    then raise exception 'Empty completed scope retained a pending card'; end if;
    if exists(select from api.personality_questions(reply))
    then raise exception 'Direct scope withdrawal left a playable card'; end if;

    -- The aggregate takes precedence over a primary packet, including after
    -- an empty replacement and another import which rebinds both packets.
    if not private.stage_personality_preview(who,array['steam'],src_version,other_game,
                                             pg_temp.displays(other_game),aggregate_packet)
    then raise exception 'Current aggregate refused'; end if;
    if private.activate_personality_previews(who,reply) is distinct from 2
    then raise exception 'Current aggregate did not activate'; end if;
    if (select count(*) from api.personality_questions(reply))<>1
    then raise exception 'Current aggregate lost its card'; end if;
    if not private.stage_personality_preview(who,array['steam'],src_version,'[]','[]',aggregate_packet)
    then raise exception 'Empty aggregate refused'; end if;
    if private.activate_personality_previews(who,reply) is distinct from 2
    then raise exception 'Empty aggregate did not activate'; end if;
    if exists(select from api.personality_questions(reply))
    then raise exception 'Empty aggregate failed to retire a pending card'; end if;
    -- Source readers can finish out of order. Replaying a changed primary
    -- cannot resurrect a question withdrawn by a complete covering review.
    if not private.stage_personality_preview(who,array['steam'],src_version,play||other_game,
                                             pg_temp.displays(play||other_game))
    then raise exception 'Updated primary refused'; end if;
    if private.activate_personality_previews(who,reply) is distinct from 2
    then raise exception 'Updated primary or existing aggregate did not activate'; end if;
    if exists(select from api.personality_questions(reply))
    then raise exception 'Late primary resurrected a card retired by the completed aggregate'; end if;
    -- No worker stamp travels with a phone upload. The deferred trigger can
    -- activate a checked packet, but cannot stamp the enclosing transaction.
    set local written.card_selection = '';
    set constraints activate_staged_personality_previews immediate;
    update public.distilled_records set extra=jsonb_build_object('import_id',next_reply)
     where user_id=who and source='chatgpt' and data_type='personality_v4';
    if private.current_personality_writer()
       or (select count(*) from private.personality_staged_previews
         where user_id=who and activated_import_id=next_reply)<>2
       or exists(select from api.personality_questions(next_reply))
       or exists(select from private.personality_questions where user_id=who and answer is null and neutral_at is null)
       or answered is distinct from (select jsonb_agg(h order by h.question_id)
                                      from private.personality_response_history h where h.user_id=who)
       or (select count(*) from private.personality_claim_edits where user_id=who)<>2
    then raise exception 'Withdrawal left pending rows or changed answer history'; end if;
    set local written.card_selection = 'written-cards-10';
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,'Q'||repeat('4',24),pg_temp.enjoyment_key());
    perform pg_temp.seed_enjoyment(who);
    perform pg_temp.check_enjoyment(who,next_reply);
end;
$test$;

-- Only an edit of the exact typed proposition can answer its question.
-- An old label key with identical display text must stay independent.
do $typed$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    fingerprint text := repeat('c',64);
    rev text;
    cards jsonb;
    claims jsonb;
    typed_key text;
    old_key text := 'K'||repeat('e',32);
    step record;
    edit_token text;
    visible integer[];
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'steam');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    if not api.request_personality_analysis(reply) then raise exception 'Enqueue failed'; end if;
    rev := private.personality_revision(who);
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',fingerprint),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    cards := pg_temp.template(who,'1','Have you ever played Cloud Bay?','game','game_experience')||
             pg_temp.template(who,'2','Do you like Cloud Bay?','game','game_preference',
                              jsonb_build_object('requires_yes','Q'||repeat('1',24)));
    select jsonb_agg(c||jsonb_build_object('provenance',proof||jsonb_build_object(
           'receipt',encode(sha256(convert_to(private.personality_receipt_json(proof),'UTF8')),'hex'))) order by n)
      into cards from jsonb_array_elements(cards) with ordinality a(c,n)
      cross join lateral (values ((c->'provenance')||jsonb_build_object(
          'stage','sealed','import_id',reply,'revision',rev,'prediction_sha256',fingerprint))) b(proof);
    typed_key := 'K'||left(cards#>>'{0,provenance,ontology,proposition}',32);
    select jsonb_agg(jsonb_build_object('id',k,'kind','experience','label','Played Cloud Bay',
           'reason','Synthetic evidence','confidence','tentative','model','synthetic',
           'receipt',encode(sha256(convert_to(k,'UTF8')),'hex'),'evidence',pg_temp.displays(cards)#>'{0,evidence}'))
      into claims from unnest(array[typed_key,old_key]) a(k);
    if private.replace_personality_questions(who,reply,rev,
          jsonb_set(cards,'{0,provenance,stage}','"refresh"'),fingerprint) is distinct from false
    then raise exception 'Retired operator seal was admitted'; end if;
    if not private.replace_personality_questions(who,reply,rev,cards,fingerprint)
       or not private.publish_personality_question_evidence(who,reply,pg_temp.displays(cards))
       or not private.publish_personality_claims(who,reply,rev,fingerprint,claims)
    then raise exception 'Sealed typed inventory rejected'; end if;

    set local role authenticated;
    for step in select * from (values
        (old_key,'yes',array[1]), (typed_key,'hide',array[1]), (typed_key,'restore',array[1]),
        (typed_key,'yes',array[2]), (typed_key,'neutral','{}'::integer[]),
        (typed_key,'yes',array[2]), (typed_key,'no','{}'::integer[]),
        (typed_key,'yes',array[2]), (typed_key,'correct','{}'::integer[]),
        (typed_key,'reset',array[1])
    ) steps(k,op,expected) loop
        select item->>'receipt' into strict edit_token from api.personality_claim_review(reply) r,
            jsonb_array_elements(r.payload->'items') a(item) where item->>'id'=step.k;
        if api.edit_personality_claim(reply,step.k,edit_token,step.op,
              case when step.op='correct' then 'I watched a friend play.' else '' end,gen_random_uuid())
           is distinct from true then raise exception 'Edit rejected for %',step.op; end if;
        select array(select "position" from api.personality_questions(reply) order by 1) into visible;
        if visible is distinct from step.expected
        then raise exception 'After % expected %, found %',step.op,step.expected,visible; end if;
    end loop;
    reset role;
    if exists(select from private.personality_response_history where user_id=who)
    then raise exception 'Claim edit invented a swipe'; end if;
end;
$typed$;
rollback;
