-- PGlite only. Borrow the first queued profile in test_student_repeat.sql,
-- including its one frozen photo. Roll everything back for the normal worker.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
select set_config('test.other',gen_random_uuid()::text,true);
insert into auth.users(id) values(current_setting('test.other')::uuid);
select set_config('test.batch',import_id::text,true),set_config('test.rev',revision,true)
  from student_private.campus_profile_runs where user_id=auth.uid() and state='queued';
update student_private.campus_profile_pool set next_start=null;

-- Compare the entire response, including the absence of private fields.
create function pg_temp.expect_joint(label text,expected jsonb default '{"state":"unavailable"}')
returns void language plpgsql security invoker as $$
begin
    if current_user<>'authenticated' or
       api.student_campus_sol_joint(current_setting('test.batch')::uuid) is distinct from expected
    then raise exception 'Unexpected joint response during %',label; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('queued');
set local role written_student_job;
select set_config('test.ticket',student_private.campus_profile_pool_take(current_setting('test.event')::uuid)->>'ticket',true);
set local role authenticated;
select pg_temp.expect_joint('leased before send');
set local role written_student_job;
do $$ begin
    if student_private.campus_profile_guard(current_setting('test.ticket')::uuid,'send') is not true
    then raise exception 'No Luna reservation'; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('Luna outstanding','{"state":"unavailable","inferring":true}');
select pg_temp.expect_joint('duplicate poll','{"state":"unavailable","inferring":true}');
select set_config('request.jwt.claim.sub',current_setting('test.other'),true);
select pg_temp.expect_joint('another account');
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);

-- Each one changes exactly one prerequisite of that same outstanding send.
reset role;
savepoint outstanding;
update student_private.campus_profile_runs set expires=clock_timestamp()-interval '1 second';
set local role authenticated;
select pg_temp.expect_joint('expired lease');
rollback to outstanding;
update student_private.campus_profile_runs set pinned=repeat('a',64);
set local role authenticated;
select pg_temp.expect_joint('stale input');
rollback to outstanding;
update student_private.inference_usage set ordinal=3 where settled is null;
set local role authenticated;
select pg_temp.expect_joint('different call ordinal');
rollback to outstanding;
update student_private.inference_usage set lease_hash=sha256(uuid_send(gen_random_uuid())) where settled is null;
set local role authenticated;
select pg_temp.expect_joint('different ticket');
rollback to outstanding;
update student_private.inference_window set closes_at=opens_at+interval '1 hour';
set local role authenticated;
select pg_temp.expect_joint('inactive window');
rollback to outstanding;
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.ticket')::uuid;
begin
    if student_private.campus_profile_guard(k,'luna_cost:1',2500) is not true
       or student_private.campus_profile_guard(k,'luna_cost:1',2500)
    then raise exception 'Luna receipt was not settled exactly once'; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('between Luna and Sol');
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.ticket')::uuid;
begin
    if student_private.campus_sol_reserve(k,100000) is not true or student_private.campus_sol_reserve(k,100000)
    then raise exception 'Sol was not reserved exactly once'; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('Sol outstanding','{"state":"unavailable","inferring":true}');
savepoint before_receipt;
set local role written_student_job;
do $$ begin
    if student_private.campus_profile_guard(current_setting('test.ticket')::uuid,'sol_cost:2',50000) is not true
    then raise exception 'No Sol receipt'; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('after Sol, before deck');

-- Return to the open Sol reservation. The complete graph may arrive while
-- the inventory is still in flight, before the usage receipt and final replay.
rollback to before_receipt;
set local role written_student_job;
do $$ declare
    deck jsonb:=jsonb_build_object('version',1,'source','combined','revision',current_setting('test.rev'),
        'ticket',current_setting('test.batch'),'limit',8,'root',1,
        'nodes','[{"id":1,"question":"Do you still make pottery?",
           "next":{"yes":0,"no":0,"skip":0,"favourite":0}}]'::jsonb);
begin
    perform set_config('test.deck',deck::text,true);
    if student_private.campus_sol_joint(current_setting('test.ticket')::uuid,
            jsonb_build_object('deck',deck,'keys',jsonb_build_object('1',repeat('d',64))))
          is distinct from '{"state":"waiting"}'::jsonb
    then raise exception 'Joint deck not accepted'; end if;
end $$;
set local role authenticated;
select pg_temp.expect_joint('ready',jsonb_build_object('state','ready','run_id',current_setting('test.batch'),
                            'revision',current_setting('test.rev'),'deck',current_setting('test.deck')::jsonb));
do $$ begin
    if api.student_commit_campus_sol_deck(current_setting('test.batch')::uuid,current_setting('test.rev'),array['yes'])
       is distinct from '{"state":"complete"}'::jsonb
    then raise exception 'Joint swipe rejected'; end if;
end $$;
select pg_temp.expect_joint('swiped');
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.ticket')::uuid;
begin
    if student_private.campus_profile_guard(k,'sol_cost:2',50000) is not true
       or student_private.campus_sol_joint(k,null) is distinct from '{"state":"complete","path":["yes"]}'::jsonb
    then raise exception 'Lost joint swipe across settlement'; end if;
end $$;
rollback;
