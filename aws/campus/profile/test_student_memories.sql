-- PGlite-only, rolled back. Same authenticated owner on both APIs, and
-- another authenticated account with no access to the first owner's records.
begin;
select set_config('test.owner', gen_random_uuid()::text, true);
select set_config('test.other', gen_random_uuid()::text, true);
select set_config('test.import', gen_random_uuid()::text, true);
select set_config('request.jwt.claim.sub', current_setting('test.owner'), true);
insert into auth.users(id) values (auth.uid()), (current_setting('test.other')::uuid);
insert into public.source_connections(user_id,source,last_distilled_at,record_count)
    values (auth.uid(),'chatgpt',now(),1),(auth.uid(),'health',now(),1);
insert into public.health_signals(user_id,average_daily_steps) values(auth.uid(),1234);
insert into public.distilled_records(user_id,source,data_type,item_id,collected_at,extra)
    values(auth.uid(),'chatgpt','personality_result','current',now(),
           jsonb_build_object('import_id',current_setting('test.import')));
insert into private.memory_hometowns(user_id,city,country) values(auth.uid(),'London','GB');
set local role authenticated;
do $$
declare batch uuid:=current_setting('test.import')::uuid;
begin
    if (select h.payload->>'source' from api.student_memory_hometown() h) is distinct from 'empty'
       or exists(select from public.student_summary_distilled_records where data_type='personality_result')
       or exists(select from api.student_result_rows())
    then raise exception 'Pilot memories leaked to student'; end if;
    if (select h.payload->>'city' from api.student_save_memory_hometown('Boston','US') h) is distinct from 'Boston'
       or (select h.payload->>'city' from api.student_memory_hometown() h) is distinct from 'Boston'
    then raise exception 'Student hometown readback failed'; end if;
    -- Exercise deferred PL/pgSQL and SQL bindings. No sealed student report
    -- exists, so an unbound receipt must be unable to read or mutate a card.
    perform * from api.student_personality_story_status(batch);
    perform * from api.student_personality_claim_review(batch);
    perform * from api.student_personality_origin_art(batch);
    if exists(select from api.student_personality_claim_evidence(batch,'receipt','expired'))
       or exists(select from api.student_personality_questions(batch))
       or api.student_edit_personality_claim(batch,'entry','expired','yes','',gen_random_uuid())
       or api.student_answer_personality_question(batch,'expired',true)
       or api.student_neutral_personality_question(batch,'expired')
       or api.student_favourite_personality_question(batch,'expired')
    then raise exception 'Unbound receipt was accepted'; end if;
end $$;
reset role;
do $$
begin
    if not exists(select from private.memory_hometowns where user_id=auth.uid() and city='London')
       or not exists(select from student_private.memory_hometowns where user_id=auth.uid() and city='Boston')
       or exists(select from student_private.personality_claim_edits where user_id=auth.uid())
       or exists(select from private.personality_claim_edits where user_id=auth.uid())
       or not exists(select from public.health_signals where user_id=auth.uid() and average_daily_steps=1234)
    then raise exception 'Memory paths crossed'; end if;
end $$;
select set_config('request.jwt.claim.sub', current_setting('test.other'), true);
set local role authenticated;
do $$
begin
    if (select h.payload->>'source' from api.student_memory_hometown() h) is distinct from 'empty'
       or exists(select from public.student_summary_distilled_records)
       or exists(select from public.health_signals)
    then raise exception 'Other owner saw a student memory or activity'; end if;
end $$;
reset role;
select set_config('request.jwt.claim.sub', current_setting('test.owner'), true);
delete from public.source_connections where user_id=auth.uid() and source='chatgpt';
do $$
begin
    if student_private.inputs_current(auth.uid()) then raise exception 'Disconnected scope remains current'; end if;
end $$;
set local role authenticated;
select api.student_memory_hometown();
reset role;
do $$
begin
    if exists(select from student_private.source_scope where user_id=auth.uid() and source='chatgpt')
       or not exists(select from student_private.source_scope where user_id=auth.uid() and source='health')
    then raise exception 'Student scope was not refreshed'; end if;
end $$;
rollback;
