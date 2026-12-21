-- Disposable database only. No cloud calls or real media.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    stamp timestamptz := now() - interval '3 minutes';
    revision_before text;
    preview text;
    final_rev text;
    first_card text;
    pending_card text;
    old_wording text;
    digest text := repeat('e',64);
    page_name text := who::text || '/manifest-' || repeat('9',64) || '.json';
    root_name text := who::text || '/manifest.json';
    a jsonb := jsonb_build_object('id','Q'||repeat('1',24),'question','Have you made pottery?');
    b jsonb := jsonb_build_object('id','Q'||repeat('2',24),'question','Have you taken a cooking class?');
    c jsonb := jsonb_build_object('id','Q'||repeat('3',24),'question','Have you been to Oslo?');
    cards jsonb;
    bad jsonb;
begin
    if has_function_privilege('authenticated','private.personality_preview_revision(uuid)','execute')
       or has_function_privilege('authenticated','private.personality_input_revision(uuid,boolean)','execute')
    then raise exception 'Private digest exposed'; end if;
    insert into auth.users(id,email) values (who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    if private.profile_test_upload_allowed(page_name)
    then raise exception 'Page allowed before owner enrollment'; end if;
    insert into public.source_connections(user_id,source,connected_at,last_distilled_at)
    values (who,'chatgpt',stamp,stamp), (who,'steam',stamp,stamp), (who,'photos',stamp,stamp);
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_v4','current','Synthetic reply',
            jsonb_build_object('import_id',reply,'provider','chatgpt'),stamp,stamp);
    insert into storage.objects(bucket_id,name,owner_id,version,created_at,updated_at)
    values ('library-photos',who::text||'/internal-import.json',who::text,'1',stamp,stamp),
           ('library-photos',root_name,who::text,'1',stamp,stamp);
    if not private.profile_test_upload_allowed(page_name)
       or private.profile_test_upload_allowed(replace(page_name,who::text,gen_random_uuid()::text))
       or private.profile_test_upload_allowed(replace(page_name,'manifest-','manifest-../'))
       or private.profile_test_upload_allowed(replace(page_name,'manifest-','manifest-a'))
    then raise exception 'Page name or owner validation failed'; end if;
    preview := private.personality_preview_revision(who);
    revision_before := private.personality_revision(who);
    if preview = revision_before then raise exception 'Scopes collided'; end if;
    for bad in select value from jsonb_array_elements(
        '[null,[],["photos"],["user"],["steam","photos"],["unconnected"],["steam","steam"]]'::jsonb)
    loop
        if private.replace_personality_questions(who,reply,preview,
           jsonb_build_array(a || jsonb_build_object('sources',bad)),null)
        then raise exception 'Unsafe preview accepted'; end if;
    end loop;
    cards := jsonb_build_array(a || '{"sources":["steam"]}'::jsonb,
                               b || '{"sources":["chatgpt","steam"]}'::jsonb,
                               c || '{"sources":["steam"]}'::jsonb);
    if private.replace_personality_questions(who,reply,preview,jsonb_build_array(a),null)
       or not private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'Preview dependency check failed'; end if;
    select id into strict first_card from api.personality_questions(reply) where "position"=1;
    select id into strict pending_card from api.personality_questions(reply) where "position"=2;
    select id into strict old_wording from api.personality_questions(reply) where "position"=3;
    if not private.enqueue_personality_analysis(who,reply)
    then raise exception 'Initial enqueue failed'; end if;

    insert into storage.objects(bucket_id,name,owner_id,version,created_at,updated_at)
    values ('library-photos',page_name,who::text,'1',stamp+interval '1 minute',stamp+interval '1 minute');
    if private.personality_revision(who) <> revision_before
    then raise exception 'Unpublished page changed flat snapshot'; end if;
    update storage.objects set version='2', updated_at=now() where bucket_id='library-photos' and name=root_name;
    if private.personality_revision(who) = revision_before
    then raise exception 'Page commit did not change revision'; end if;
    revision_before := private.personality_revision(who);
    update storage.objects set version='2' where bucket_id='library-photos' and name=page_name;
    if private.personality_revision(who) <> revision_before
    then raise exception 'Page rewrite changed the published index'; end if;
    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',who::text || '/' || md5(i::text) || '.jpg',who::text,'1'
      from generate_series(1,1501) as g(i);
    if private.personality_revision(who) = revision_before
    then raise exception 'JPEG additions missed'; end if;
    revision_before := private.personality_revision(who);
    update storage.objects set version='2' where bucket_id='library-photos'
      and name=who::text || '/' || md5('1501') || '.jpg';
    if private.personality_revision(who) = revision_before
    then raise exception 'JPEG replacement missed after 1500'; end if;
    update public.source_connections set last_distilled_at=now() where user_id=who and source='photos';
    final_rev := private.personality_revision(who);
    if final_rev = revision_before or preview <> private.personality_preview_revision(who)
       or not private.enqueue_personality_analysis(who,reply)
    then raise exception 'JPEG arrival or re-enqueue changed preview scope'; end if;
    if (select count(*) from api.personality_questions(reply)) <> 3
       or not api.answer_personality_question(reply,first_card,false)
       or private.replace_personality_questions(who,reply,revision_before,jsonb_build_array(a),null)
    then raise exception 'Preview vanished or superseded full snapshot accepted'; end if;

    c := c || '{"question":"Have you been to Bergen?"}'::jsonb;
    if not private.replace_personality_questions(who,reply,final_rev,jsonb_build_array(a,b,c),null)
       or api.answer_personality_question(reply,old_wording,true)
    then raise exception 'Wording change retained stale token'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at,distilled_at)
    values (who,'chatgpt','personality_result','current',
            jsonb_build_object('import_id',reply,'prediction_sha256',digest),now(),now());
    update private.personality_jobs set completed_at=now() where user_id=who;
    if not private.replace_personality_questions(who,reply,final_rev,jsonb_build_array(a,b,c),digest)
       or private.replace_personality_questions(who,reply,preview,cards,digest)
       or private.replace_personality_questions(who,reply,preview,cards,null)
    then raise exception 'Seal used incorrect revision'; end if;
    if (select count(*) from api.personality_questions(reply)) <> 2
       or not api.answer_personality_question(reply,first_card,false)
       or api.answer_personality_question(reply,first_card,true)
       or not api.answer_personality_question(reply,pending_card,true)
    then raise exception 'Answer or pending tap lost on handoff'; end if;
    delete from public.source_connections where user_id=who and source='steam';
    if preview = private.personality_preview_revision(who)
       or private.replace_personality_questions(who,reply,preview,cards,null)
       or exists (select from api.personality_questions(reply))
    then raise exception 'Withdrawal left obsolete scope active'; end if;
end;
$test$;
rollback;
