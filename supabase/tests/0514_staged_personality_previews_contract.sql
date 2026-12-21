-- Disposable synthetic queue. No model or phone required.
begin;
set local lock_timeout = '3s';

create function pg_temp.cards(who uuid, src text, n text, parent text default null)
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
        'id',q,'question',wording,'concept_key',k,'sources',array[src],
        'provenance',jsonb_build_object(
            'schema','written-swipe-v1','owner',who,
            'prediction_sha256',null,'stage','preview','selection',pol->>'policy_version',
            'question_id',q,'intent',case when parent is null then 'activity_experience'
                                          else 'activity_preference' end,
            'concept_key',k,'policy',pol,'dependencies',array[src],
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic',
            'evidence_ids',array['E'||n],'skip_if_yes','[]'::jsonb
        ))) from params
$$;
create function pg_temp.displays(cards jsonb) returns jsonb language sql immutable as $$
    select jsonb_agg(jsonb_build_object('id',c->>'id',
           'evidence',jsonb_build_array(jsonb_build_object(
            'id',c#>>'{provenance,evidence_ids,0}','source',c#>>'{sources,0}','action','wrote',
            'date','','context','Synthetic evidence')))) from jsonb_array_elements(cards) a(c)
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    second uuid := gen_random_uuid();
    v text;
    group1 jsonb;
    group2 jsonb;
    group3 jsonb;
    delivered jsonb;
    token text;
begin
    if has_function_privilege('authenticated','private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)','execute')
       or has_function_privilege('anon','private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)','execute')
       or has_table_privilege('authenticated','private.personality_staged_previews','select')
       or has_table_privilege('anon','private.personality_staged_previews','insert')
    then raise exception 'Client can access staged cards'; end if;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'steam'),(who,'amazon');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    v := private.personality_source_version(who,array['steam']);
    group1 := pg_temp.cards(who,'steam','1') || pg_temp.cards(who,'steam','2','1');
    group2 := pg_temp.cards(who,'steam','3');
    group3 := pg_temp.cards(who,'amazon','4');
    if v is null
       or private.stage_personality_preview(who,array['steam'],v,group3,pg_temp.displays(group3))
       or private.stage_personality_preview(who,array['steam'],v,group1,pg_temp.displays(group2))
       or private.stage_personality_preview(who,array['steam'],repeat('0',64),group1,pg_temp.displays(group1))
       or private.stage_personality_preview(who,array['steam'],v,
          jsonb_set(group1,'{0,provenance,owner}',to_jsonb(gen_random_uuid())),pg_temp.displays(group1))
       or not private.stage_personality_preview(who,array['steam'],v,group1,pg_temp.displays(group1))
       or not private.stage_personality_preview(who,array['steam'],v,group2,pg_temp.displays(group2),repeat('a',64))
       or not private.stage_personality_preview(who,array['amazon'],private.personality_source_version(who,array['amazon']),
                                               group3,pg_temp.displays(group3))
    then raise exception 'Bad staging validation or unavailable source'; end if;
    if (select count(*) from private.personality_staged_previews where user_id=who)<>3
       or exists(select from private.personality_questions where user_id=who)
    then raise exception 'Premature publication or clobbered packet'; end if;
    -- One changed source leaves other groups intact, and an expired group
    -- has no effect on the remaining independent panels.
    update public.source_connections set record_count=1 where user_id=who and source='amazon';
    if exists(select from private.personality_staged_previews where user_id=who and sources=array['amazon'])
    then raise exception 'Retained changed group'; end if;
    if not private.stage_personality_preview(who,array['amazon'],private.personality_source_version(who,array['amazon']),
                                             group3,pg_temp.displays(group3))
    then raise exception 'Unable to restage'; end if;
    update private.personality_staged_previews set expires_at=now()-interval '1 second'
     where user_id=who and sources=array['amazon'];
    -- Match append_source_records order. Fire deferred trigger after both rows.
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    set constraints activate_staged_personality_previews immediate;
    if (select count(*) from api.personality_questions(reply))<>2
       or (select count(*) from private.personality_question_evidence where user_id=who and import_id=reply)<>3
       or private.personality_source_version(who,array['steam'])<>v
    then raise exception 'Delivery incomplete or arrival invalidated unrelated data'; end if;
    if private.activate_personality_previews(who,reply)<>2
       or private.activate_personality_previews(who,gen_random_uuid())<>0
       or private.activate_personality_previews(gen_random_uuid(),reply)<>0
       or not private.stage_personality_preview(who,array['steam'],v,group1,pg_temp.displays(group1))
       or (select count(*) from private.personality_staged_previews where user_id=who and
            activated_import_id=reply and activated_revision=private.personality_preview_revision(who))<>2
    then raise exception 'Duplicate activation or invalid retry'; end if;
    select provenance into strict delivered from private.personality_questions
     where user_id=who and question_id='Q'||repeat('1',24);
    if delivered is distinct from private.bind_personality_preview(who,reply,
        private.personality_preview_revision(who),group1#>'{0,provenance}')
    then raise exception 'Mismatched import receipt'; end if;
    select id into strict token from api.personality_questions(reply) where "position"=1;
    if not api.answer_personality_question(reply,token,true)
    then raise exception 'Swipe not delivered'; end if;
    if (select count(*) from api.personality_questions(reply))<>2
    then raise exception 'Conditional child unavailable'; end if;
    update public.distilled_records set extra=jsonb_build_object('import_id',second)
     where user_id=who and source='chatgpt' and data_type='personality_v4';
    if (select count(*) from api.personality_questions(second))<>2
       or exists(select from api.personality_questions(reply))
       or not exists(select from private.personality_response_history
                      where user_id=who and import_id=reply and provenance=delivered)
    then raise exception 'Prior answer changed or second import failed'; end if;
    -- Raw evidence can change under the same connection timestamp.
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'steam','game','sample','New evidence','{}',now());
    if private.personality_source_version(who,array['steam'])=v
       or exists(select from api.personality_questions(second))
       or exists(select from private.personality_staged_previews where user_id=who)
       or not exists(select from private.personality_response_history where user_id=who and provenance=delivered)
       or not exists(select from private.personality_question_evidence
                      where user_id=who and receipt=delivered->>'receipt')
    then raise exception 'Evidence update retained stale work or erased past answers'; end if;
    v:=private.personality_source_version(who,array['steam']);
    if not private.stage_personality_preview(who,array['steam'],v,group1,pg_temp.displays(group1))
    then raise exception 'Restaging failed'; end if;
    if private.activate_personality_previews(who,second)<>1
    then raise exception 'Fresh group not activated'; end if;
    if (select count(*) from api.personality_questions(second))<>1
    then raise exception 'Independent late activation failed'; end if;
    delete from public.source_connections where user_id=who and source='steam';
    if exists(select from private.personality_staged_previews where user_id=who)
    then raise exception 'Withdrew source but retained cards'; end if;
end;
$test$;
rollback;
