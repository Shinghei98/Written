-- Synthetic owner and connected game import. Run after 0521, no network.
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

create function pg_temp.manifest(cards jsonb) returns jsonb language sql immutable as $$
    select coalesce(jsonb_agg(jsonb_build_object('id',c->>'id','receipt',c#>>'{provenance,receipt}')
                              order by n),'[]')
      from jsonb_array_elements(cards) with ordinality a(c,n)
$$;

-- A retained row that was rewritten (even to the same value) gets a new ctid.
create function pg_temp.positions(who uuid, qid text) returns text[] language sql stable as $$
    select array[q.ctid::text,p.ctid::text,e.ctid::text,a.ctid::text,q.card_id]
      from private.personality_questions q
      join private.personality_card_policies p using(user_id,question_id)
      join private.personality_question_evidence e using(user_id,question_id)
      join private.personality_concept_aliases a using(user_id,question_id)
     where q.user_id=who and q.question_id=qid and q.provenance->>'receipt'=e.receipt
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    played text := 'Q'||repeat('1',24);
    play jsonb := pg_temp.template(who,'1','Have you ever played Cloud Bay?','game','game_experience');
    like_game jsonb := pg_temp.template(who,'2','Do you like Cloud Bay?','game','game_preference',
                                       jsonb_build_object('requires_yes',played));
    other_game jsonb := pg_temp.template(who,'3','Have you ever played Day Hill?','game','game_experience');
    rev text;
    full_rev text;
    cards jsonb;
    first_card jsonb;
    next_cards jsonb;
    manifest jsonb;
    templates jsonb;
    changed jsonb;
    other_before text[];
    before_rows text[];
    stamp tid;
    token text;
    original jsonb;
    rejected jsonb;
    generation text;
begin
    if has_function_privilege('authenticated',
       'private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb)','execute')
    then raise exception 'Unexpected API access'; end if;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'steam');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    rev := private.personality_preview_revision(who);
    full_rev := private.personality_revision(who);
    if rev is null or full_rev is null or rev=full_rev then raise exception 'Missing synthetic input'; end if;
    first_card := pg_temp.bound(who,reply,rev,play);
    next_cards := pg_temp.bound(who,reply,rev,like_game||other_game);
    cards := first_card||next_cards;
    manifest := pg_temp.manifest(cards);

    if private.apply_personality_preview(who,reply,rev,manifest,next_cards,pg_temp.displays(next_cards))
        is distinct from -1
    then raise exception 'Missing base was accepted'; end if;
    if private.apply_personality_preview(who,reply,rev,pg_temp.manifest(first_card),first_card,
        pg_temp.displays(first_card)) is distinct from 1
    then raise exception 'Initial publication'; end if;
    before_rows := pg_temp.positions(who,played);
    if before_rows is null or private.apply_personality_preview(who,reply,rev,manifest,next_cards,
        pg_temp.displays(next_cards)) is distinct from 2
    then raise exception 'Append count ignored parent gate'; end if;
    if before_rows is distinct from pg_temp.positions(who,played)
    then raise exception 'Append rewrote retained data'; end if;

    select ctid into strict stamp from public.personality_question_signals where user_id=who;
    -- A current worker must not rebind an old or operator-created card.
    foreach rejected in array array[
        jsonb_set(play,'{0,provenance,ontology,selection_version}','"written-cards-9"'),
        play#-'{0,provenance,ontology,selection_version}',
        jsonb_set(play,'{0,provenance,_refresh}','true')
    ] loop
        rejected := pg_temp.bound(who,reply,rev,rejected);
        if private.apply_personality_preview(who,reply,rev,pg_temp.manifest(rejected),
                                              rejected,pg_temp.displays(rejected)) is not null
        then raise exception 'Obsolete or unversioned delta accepted'; end if;
    end loop;
    -- An obsolete process cannot reorder, clear or restage without sending
    -- any receipts, even when it happens to know the active manifest.
    foreach generation in array array['','written-cards-9'] loop
        perform set_config('written.card_selection',generation,true);
        if private.apply_personality_preview(who,reply,rev,manifest-2,'[]','[]') is not null
           or private.apply_personality_preview(who,reply,rev,'[]','[]','[]') is not null
           or private.replace_personality_questions(who,reply,rev,'[]',null) is distinct from false
           or private.merge_personality_preview(who,reply,rev,'[]','[]',array['steam']) is not null
           or private.stage_personality_preview(who,array['steam'],
               private.personality_source_version(who,array['steam']),'[]','[]',repeat('e',64))
              is distinct from false
        then raise exception 'An older worker could withdraw or restage cards'; end if;
    end loop;
    set local written.card_selection = 'written-cards-10';
    if private.apply_personality_preview(who,reply,rev,manifest,'[]','[]') is distinct from 2
       or private.apply_personality_preview(who,reply,rev,manifest,cards,pg_temp.displays(cards))
          is distinct from 2
       or private.apply_personality_preview(who,reply,rev,manifest||manifest,'[]','[]') is not null
       or private.apply_personality_preview(who,reply,rev,manifest-0,'[]','[]') is not null
       or private.apply_personality_preview(who,reply,rev,manifest,first_card,'[]') is not null
       or private.apply_personality_preview(who,reply,rev,manifest,first_card,
              jsonb_set(pg_temp.displays(first_card),'{0,evidence,0,context}','"Changed"')) is not null
       or private.apply_personality_preview(who,reply,rev,
              jsonb_set(manifest,'{0,receipt}',to_jsonb(repeat('a',64))),'[]','[]') is distinct from -1
       or private.apply_personality_preview(who,gen_random_uuid(),rev,'[]','[]','[]') is not null
    then raise exception 'Invalid order, retained receipt, evidence or import'; end if;
    if stamp is distinct from (select ctid from public.personality_question_signals where user_id=who)
       or before_rows is distinct from pg_temp.positions(who,played)
    then raise exception 'Retry or rejection changed projection'; end if;

    -- A new supporting record changes only its own token and display. An old
    -- client cannot accidentally answer the new question with a stale token.
    other_before := pg_temp.positions(who,'Q'||repeat('3',24));
    changed := pg_temp.bound(who,reply,rev,jsonb_set(other_game,'{0,provenance,evidence_ids}','["E4"]'));
    if private.apply_personality_preview(who,reply,rev,(manifest-2)||pg_temp.manifest(changed),
          changed,pg_temp.displays(changed)#-'{0,id}')
        is distinct from 2
    then raise exception 'Changed receipt rejected'; end if;
    if before_rows is distinct from pg_temp.positions(who,played)
       or other_before[5] is not distinct from (pg_temp.positions(who,'Q'||repeat('3',24)))[5]
       or api.answer_personality_question(reply,other_before[5],true)
       or private.apply_personality_preview(who,reply,rev,manifest,'[]','[]') is distinct from -1
       or (select count(*) from private.personality_question_evidence where user_id=who)<>3
    then raise exception 'Receipt change failed to isolate old token or stale display'; end if;
    token := before_rows[5];
    if not api.answer_personality_question(reply,token,true) then raise exception 'Answer rejected'; end if;
    select to_jsonb(q) into strict original from private.personality_questions q
     where q.user_id=who and q.question_id=played;
    if private.apply_personality_preview(who,reply,rev,
        pg_temp.manifest(changed)||(manifest-2),'[]','[]')
        is distinct from 2
    then raise exception 'Reorder lost unlocked child'; end if;

    -- Photo-inclusive receipt rebinds the projection but cannot rewrite a tap.
    select jsonb_agg((jsonb_set(c,'{provenance,dependencies}','[]')-'sources') order by n)
      into templates from jsonb_array_elements(play||like_game||other_game) with ordinality a(c,n);
    cards := pg_temp.bound(who,reply,full_rev,templates);
    manifest := pg_temp.manifest(cards);
    if private.apply_personality_preview(who,reply,full_rev,manifest,'[]','[]') is distinct from -1
       or private.apply_personality_preview(who,reply,full_rev,manifest,cards,pg_temp.displays(cards))
          is distinct from 2
       or private.apply_personality_preview(who,reply,full_rev,manifest-2,'[]','[]') is distinct from 1
    then raise exception 'Full-revision switch or delta lost active ancestor'; end if;
    insert into private.personality_preview_refreshes(user_id,import_id,input_revision,policy_version)
    values(who,reply,full_rev,private.personality_card_selection());
    if private.apply_personality_preview(who,reply,rev,'[]','[]','[]') is not null
       or private.apply_personality_preview(who,reply,full_rev,'[]','[]','[]') is not null
    then raise exception 'Protected operator refresh overwritten'; end if;
    delete from private.personality_preview_refreshes where user_id=who;
    if private.apply_personality_preview(who,reply,full_rev,'[]','[]','[]') is distinct from 0
    then raise exception 'Empty projection rejected'; end if;
    if original is distinct from (select to_jsonb(q) from private.personality_questions q
                                   where q.user_id=who and q.question_id=played)
       or exists (select from private.personality_card_policies where user_id=who)
       or (select count(*) from private.personality_question_evidence where user_id=who)<>1
       or (select count(*) from private.personality_response_history where user_id=who)<>1
    then raise exception 'Withdrawal leaked pending data or lost answered receipt'; end if;
end;
$test$;
rollback;
