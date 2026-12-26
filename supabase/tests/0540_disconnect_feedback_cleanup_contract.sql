-- Exercise build 86's separate deletes as an authenticated account, including
-- a retry after its first delete has already succeeded. All fixtures roll back.
begin;
set local lock_timeout = '3s';

do $$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    batch uuid := gen_random_uuid();
    q text := 'Q'||repeat('1',24);
    k text := 'C'||repeat('1',32);
begin
    insert into auth.users(id,email) values
        (who,who::text||'@example.invalid'),(other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values
        (who,'user'),(who,'chatgpt'),(who,'youtube'),(other,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,collected_at)
        values(who,'user','profile','synthetic',now()),(who,'youtube','playlist','synthetic',now());
    insert into private.personality_jobs(user_id,import_id,revision,ready_at)
        values(who,batch,repeat('a',64),now());
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
        values(who,q,k);
    insert into private.personality_response_history(user_id,import_id,question_id,concept_key,response)
        values(who,batch,q,k,'yes'),(other,batch,q,k,'no');
    insert into private.personality_question_deferrals(user_id,import_id,question_id)
        values(who,batch,'Q'||repeat('2',24));
    insert into private.personality_claim_edits(user_id,edit_id,import_id,claim_id,operation,value,
        request_sha256,original_import_id,kind,label,evidence_ids)
        values(who,gen_random_uuid(),batch,'K'||repeat('6',32),'no','',repeat('a',64),
               batch,'interest','Synthetic interest','{}');
    perform set_config('request.jwt.claim.sub',who::text,true);
    perform set_config('written_test.other',other::text,true);
    perform set_config('written_test.generation',(
        select generation::text from private.personality_source_generations
        where user_id=who and source='@feedback'),true);
end;
$$;

set local role authenticated;
do $$
begin
    if not exists (select from public.source_connections where user_id=auth.uid() and source='chatgpt')
       or exists (select from public.source_connections where user_id=current_setting('written_test.other')::uuid)
    then raise exception 'Client reads must remain scoped to the signed-in owner'; end if;
end;
$$;
delete from public.distilled_records where user_id=auth.uid() and source<>'user';
delete from public.distilled_records where user_id=auth.uid() and source<>'user';
delete from public.source_connections where user_id=auth.uid() and source<>'user';
delete from public.source_connections where user_id=auth.uid() and source<>'user';
delete from public.health_signals where user_id=auth.uid();
delete from public.health_sports where user_id=auth.uid();
reset role;

do $$
declare
    who uuid := current_setting('request.jwt.claim.sub')::uuid;
    other uuid := current_setting('written_test.other')::uuid;
begin
    if exists(select from public.source_connections where user_id=who and source<>'user')
       or exists(select from public.distilled_records where user_id=who and source<>'user')
       or exists(select from private.personality_jobs where user_id=who)
       or exists(select from private.personality_response_history where user_id=who)
       or exists(select from private.personality_concept_aliases where user_id=who)
       or exists(select from private.personality_question_deferrals where user_id=who)
       or exists(select from private.personality_claim_edits where user_id=who)
       or not exists(select from private.personality_source_generations where user_id=who and source='@feedback'
                     and generation<>current_setting('written_test.generation')::uuid)
    then raise exception 'Disconnect did not clear the owner’s imports and invalidate their feedback'; end if;
    if not exists(select from public.distilled_records where user_id=who and source='user')
       or not exists(select from public.source_connections where user_id=who and source='user')
       or not exists(select from public.source_connections where user_id=other and source='chatgpt')
       or not exists(select from private.personality_response_history where user_id=other)
    then raise exception 'Disconnect changed retained records'; end if;
    if has_schema_privilege('authenticated','private','usage')
       or has_function_privilege('authenticated','private.touch_personality_feedback()','execute')
       or has_function_privilege('anon','private.touch_personality_feedback()','execute')
    then raise exception 'Trigger maintenance exposed private permissions'; end if;
end;
$$;
rollback;
