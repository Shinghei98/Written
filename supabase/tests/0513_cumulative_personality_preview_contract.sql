-- Disposable synthetic queue. No model or phone required.
begin;
set local lock_timeout = '3s';

create function pg_temp.cards(who uuid, reply uuid, rev text, n text, parent text default null)
returns jsonb language sql immutable as $$
    with params as (
        select 'Q'||repeat(n,24) as q,'C'||repeat(n,32) as k,
               case when parent is null then 'Have you tried activity '||n||'?'
                    else 'Do you like activity '||parent||'?' end as wording,
               jsonb_build_object('policy_version','written-card-policy-v2','category','activity')||
                    case when parent is null then '{}'::jsonb
                         else jsonb_build_object('requires_yes','Q'||repeat(parent,24)) end as pol
    )
    select jsonb_build_array(pol||jsonb_build_object(
        'id',q,'question',wording,'concept_key',k,'sources',array['chatgpt'],
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'import_id',reply,'revision',rev,
            'prediction_sha256',null,'stage','preview','selection',pol->>'policy_version',
            'question_id',q,'intent',case when parent is null then 'activity_experience'
                                          else 'activity_preference' end,
            'concept_key',k,'policy',pol,'dependencies',array['chatgpt'],
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','receipt',encode(sha256(convert_to(q||rev,'UTF8')),'hex'),
            'evidence_ids',array['E'||n],'skip_if_yes','[]'::jsonb
        ))) from params
$$;
create function pg_temp.displays(cards jsonb) returns jsonb language sql immutable as $$
    select jsonb_agg(jsonb_build_object('receipt',c#>>'{provenance,receipt}',
           'evidence',jsonb_build_array(jsonb_build_object(
            'id',c#>>'{provenance,evidence_ids,0}','source','chatgpt','action','wrote',
            'date','','context','Synthetic evidence')))) from jsonb_array_elements(cards) a(c)
$$;

create function pg_temp.game(who uuid, reply uuid, rev text, n text, gated boolean)
returns jsonb language sql immutable as $$
    with a as (
        select pg_temp.cards(who,reply,rev,n)->0 as c,
               case when n='7' then 'Have you ever played Cloud Bay?' else 'Do you like Cloud Bay?' end as wording,
               jsonb_build_object('category','game','policy_version','written-card-policy-v2')||
                  case when gated then jsonb_build_object('requires_yes','Q'||repeat('7',24))
                       else '{}'::jsonb end as pol
    )
    select jsonb_build_array(c||pol||jsonb_build_object('question',wording,'provenance',
       (c->'provenance')||jsonb_build_object('policy',pol,'receipt',repeat(case when gated then 'f' else n end,64),
             'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
             'intent',case when n='7' then 'game_experience' else 'game_preference' end)))
      from a
$$;
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    one jsonb;
    two jsonb;
    more jsonb;
    bad jsonb;
    token text;
    second text;
    stamp timestamptz;
    prior jsonb;
begin
    if has_function_privilege('authenticated','private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb)','execute')
       or has_function_privilege('anon','private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb)','execute')
    then raise exception 'Client can merge'; end if;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');

    rev := private.personality_preview_revision(who);
    one := pg_temp.cards(who,reply,rev,'1')||pg_temp.cards(who,reply,rev,'2','1');
    two := pg_temp.cards(who,reply,rev,'3');
    more := pg_temp.cards(who,reply,rev,'4');
    if private.merge_personality_preview(who,reply,rev,one-0,pg_temp.displays(one-0)) is not null
       or private.merge_personality_preview(who,reply,rev,one,'[]') is not null
       or private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 1
    then raise exception 'Invalid first merge or orphan accepted'; end if;
    select id into strict token from api.personality_questions(reply);
    select changed_at into strict stamp from public.personality_question_signals where user_id=who;
    if private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 1
       or private.merge_personality_preview(who,reply,rev,'[]','[]') is distinct from 1
       or stamp is distinct from (select changed_at from public.personality_question_signals where user_id=who)
    then raise exception 'Unchanged retry rewrote queue'; end if;

    if private.merge_personality_preview(who,reply,rev,two,pg_temp.displays(two)) is distinct from 2
       or private.merge_personality_preview(who,reply,rev,one||two,pg_temp.displays(one||two)) is distinct from 2
       or (select id from api.personality_questions(reply) where "position"=1) is distinct from token
    then raise exception 'Appending a group replaced the pending parent'; end if;
    select id into strict second from api.personality_questions(reply) where "position"=3;
    -- Different review packet, identical action and underlying witnesses.
    more := jsonb_set(two,'{0,provenance,receipt}',to_jsonb(repeat('a',64)));
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 2
       or (select id from api.personality_questions(reply) where "position"=3) is distinct from second
       or not exists (select from private.personality_questions q where q.user_id=who and q.card_id=second
                       and q.provenance=two#>'{0,provenance}')
    then raise exception 'Same evidence rotated a pending token'; end if;
    -- A new witness, however, requires a new token.
    more := jsonb_set(more,'{0,provenance,evidence_ids}','["E3b"]');
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 2
       or api.answer_personality_question(reply,second,true)
    then raise exception 'Stale receipt still playable'; end if;
    two := more;
    more := pg_temp.cards(who,reply,rev,'4');
    select id into strict second from api.personality_questions(reply) where "position"=3;
    bad := jsonb_set(two,'{0,provenance,dependencies}','["photos"]');
    if private.merge_personality_preview(who,reply,rev,bad,pg_temp.displays(bad)) is not null
       or private.merge_personality_preview(who,reply,rev,two,
            jsonb_set(pg_temp.displays(two),'{0,evidence,0,context}','"changed"')) is not null
       or private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(two)) is not null
       or private.merge_personality_preview(who,gen_random_uuid(),rev,more,pg_temp.displays(more)) is not null
       or (select count(*) from api.personality_questions(reply))<>2
    then raise exception 'Incompatible evidence or owner accepted'; end if;

    if not api.answer_personality_question(reply,token,true)
       or not api.neutral_personality_question(reply,second)
    then raise exception 'Stable swipe tokens failed'; end if;
    select to_jsonb(h) into strict prior from private.personality_response_history h
      where h.user_id=who and h.response='yes';
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 2
       or not exists (select from api.personality_questions(reply) where "position"=2)
    then raise exception 'Answered parent failed to unlock child'; end if;
    -- Aliases must collapse after gating, even across independently generated groups.
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,'Q'||repeat('5',24),'C'||repeat('4',32));
    more := pg_temp.cards(who,reply,rev,'5');
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 2
    then raise exception 'Repeated visible concept'; end if;

    insert into private.personality_preview_refreshes(user_id,import_id,input_revision,policy_version)
    values(who,reply,private.personality_revision(who),'written-card-policy-v2');
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is not null
    then raise exception 'Operator pin ignored'; end if;
    update public.source_connections set last_distilled_at=now()+interval '1 minute'
      where user_id=who and source='chatgpt';
    if private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is not null
       or exists (select from api.personality_questions(reply))
    then raise exception 'Stale group accepted'; end if;
    rev := private.personality_preview_revision(who);
    one := pg_temp.cards(who,reply,rev,'1')||pg_temp.cards(who,reply,rev,'2','1');
    more := pg_temp.cards(who,reply,rev,'6');
    if private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 1
       or private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 2
    then raise exception 'Stale parent contaminated current graph'; end if;
    if prior is distinct from (select to_jsonb(h) from private.personality_response_history h
                                where h.user_id=who and h.response='yes')
       or not exists(select from private.personality_question_evidence e
                      where e.user_id=who and e.receipt=prior#>>'{provenance,receipt}')
    then raise exception 'Original swipe or evidence lost'; end if;

    -- Independent scopes can disagree about the need for a play parent.
    one := pg_temp.game(who,reply,rev,'8',false);
    two := pg_temp.game(who,reply,rev,'7',false)||pg_temp.cards(who,reply,rev,'9');
    more := (two-1)||pg_temp.game(who,reply,rev,'8',true);
    if private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 3
       or private.merge_personality_preview(who,reply,rev,two,pg_temp.displays(two)) is distinct from 4
       or private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 4
       or private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is distinct from 4
       or private.merge_personality_preview(who,reply,rev,one,pg_temp.displays(one)) is distinct from 4
       or exists (select from api.personality_questions(reply) where question='Do you like Cloud Bay?')
    then raise exception 'Play gate lost or unrelated cards blocked'; end if;
    select id into strict token from api.personality_questions(reply) where question='Have you ever played Cloud Bay?';
    if not api.answer_personality_question(reply,token,true)
    then raise exception 'Cannot answer game experience'; end if;
    if not exists (select from api.personality_questions(reply) where question='Do you like Cloud Bay?')
    then raise exception 'Gated game preference no longer reachable'; end if;

    if not api.request_personality_analysis(reply) then raise exception 'Enqueue failed'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',repeat('a',64)),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if private.merge_personality_preview(who,reply,rev,more,pg_temp.displays(more)) is not null
    then raise exception 'Preview supplanted sealed result'; end if;
end;
$test$;
rollback;
