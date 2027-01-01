-- PGlite only. Rehearse a real student admission with five synthetic batches
-- and one joint Sol. All local dispatches and budget changes roll back.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
select set_config('test.before_funds',committed::text,true) from student_private.inference_window;
set local role anon;
select public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1);
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99)->>'state' is distinct from 'active'
    then raise exception 'Returning student blocked'; end if;
end $$;
reset role;
update student_private.campus_profile_pool set next_start=null,last_launch=null;
do $$
declare
    batch uuid:=gen_random_uuid(); snapshot uuid:=gen_random_uuid();
    files jsonb; reply text; sources text[]:=array['chatgpt','photos'];
    manifest jsonb:=jsonb_build_object('visibility','visible-only-v1','selection','visible-library-v1',
                                     'snapshot_id',snapshot,'count',101,'page_count',1);
begin
    insert into public.source_connections(user_id,source,last_distilled_at,record_count)
        select auth.uid(),s,now(),1 from unnest(sources) t(s)
        on conflict(user_id,source) do update set last_distilled_at=excluded.last_distilled_at;
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
        values(auth.uid(),'chatgpt','personality_v4','current','Personality','A fictional account.',
               jsonb_build_object('provider','chatgpt','import_id',batch),now()),
              (auth.uid(),'photos','photo_summary','library','Library','Images.','{}',now());
    select jsonb_agg(jsonb_build_object('id',n::text,'file',replace(gen_random_uuid()::text,'-','')||'.jpg'))
      into files from generate_series(1,101) n;
    insert into storage.objects(bucket_id,name,owner_id,version,metadata)
        select 'library-photos',private.import_storage_root(auth.uid())||'/'||filename,
               auth.uid()::text,'1',jsonb_build_object('size',33555)
          from (select f->>'file' filename from jsonb_array_elements(files) f
                union all select 'internal-import.json') s
        on conflict do nothing;
    set local role authenticated;
    if api.student_stage_personality_photo_page(batch,snapshot,0,files) is not true
    then raise exception 'Photo staging rejected'; end if;
    select state into strict reply from api.student_request_campus_anchor_profile(
        batch,manifest,sources,'campus-anchors-sol-us-v1');
    if reply is distinct from 'queued' then raise exception 'Parallel admission returned %',reply; end if;
    perform set_config('test.batch',batch::text,true);
    reset role;
end $$;

-- Worker pickup
do $$ begin
    set local role anon;
    if public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1)<>1
    then raise exception 'Joint job not dispatched'; end if;
    set local role written_student_job;
    perform set_config('test.ticket',
        student_private.campus_profile_pool_take(current_setting('test.event')::uuid)->>'ticket',true);
    reset role;
    if not exists(select from student_private.campus_profile_runs
        where ticket=current_setting('test.ticket')::uuid and calls=0 and call_limit=6)
    then raise exception 'Wrong manifest-based call limit'; end if;
end $$;

-- Run the actual worker guard. Only a transient, uncharged reservation may
-- return false for luna_send. All other send failures must stop the job.
create function pg_temp.expect_guard(action text,amount integer default null,expected boolean default true,
                                     failure text default null) returns void
language plpgsql security invoker as $$
declare result boolean;
begin
    if current_user<>'written_student_job' then raise exception 'Wrong worker role'; end if;
    begin
        if action='reserve_sol' then
            result:=student_private.campus_sol_reserve(current_setting('test.ticket')::uuid,100000);
        else
            result:=student_private.campus_profile_guard(current_setting('test.ticket')::uuid,action,amount);
        end if;
    exception when raise_exception then
        if sqlerrm is not distinct from failure then return; end if;
        raise;
    end;
    if failure is not null or result is distinct from expected
    then raise exception 'Unexpected result % for %',result,action; end if;
end $$;
create function pg_temp.expect_ledger(sent integer,pending integer,booked integer) returns void
language plpgsql security invoker as $$
declare k bytea:=sha256(uuid_send(current_setting('test.ticket')::uuid));
begin
    if not exists(select from student_private.inference_usage where lease_hash=k
                  having count(*)=sent and count(*) filter(where settled is null)=pending
                     and coalesce(sum(coalesce(settled,reserved)),0)=booked)
       or (select committed from student_private.inference_window)
           is distinct from current_setting('test.before_funds')::int+booked
       or not exists(select from student_private.campus_profile_consent
                      where import_id=current_setting('test.batch')::uuid and submitted=sent)
       or not exists(select from student_private.campus_profile_runs
                      where import_id=current_setting('test.batch')::uuid and calls=sent)
    then raise exception 'Incorrect accounting for % submissions (% outstanding)',sent,pending; end if;
end $$;

-- Reduce headroom to one batch. No receipt yet means no new debit or
-- ordinal consumption. A receipt opens the next slot on the same ticket.
savepoint normal;
update student_private.inference_window set ceiling=committed+237759+2500;
set local role written_student_job;
select pg_temp.expect_guard('luna_send:1');
select pg_temp.expect_guard('luna_send:2',null,false);
reset role;
select pg_temp.expect_ledger(1,1,237759);
savepoint tight;
update student_private.inference_window set closes_at=opens_at+interval '1 hour';
set local role written_student_job;
select pg_temp.expect_guard('luna_send:2',failure=>'Student inference window closed or insufficient');
rollback to tight;
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:1',2500);
select pg_temp.expect_guard('reserve_sol',failure=>'Unexpected student batch count');
select pg_temp.expect_guard('luna_send:2');
select pg_temp.expect_guard('luna_cost:2',2500);
select pg_temp.expect_guard('luna_send:3',failure=>'Student inference window closed or insufficient');
reset role;
select pg_temp.expect_ledger(2,0,5000);
rollback to normal;

set local role written_student_job;
select pg_temp.expect_guard('luna_send:01',failure=>'Invalid Luna action');
select pg_temp.expect_guard('luna_send:1',1,failure=>'Invalid Luna action');
select pg_temp.expect_guard('luna_send:2',failure=>'Invalid Luna ordinal');
select pg_temp.expect_guard('reserve_sol',failure=>'Unexpected student batch count');
select pg_temp.expect_guard('luna_send:1');
select pg_temp.expect_guard('send',failure=>'Unresolved previous inference');
select pg_temp.expect_guard('luna_send:1',failure=>'Invalid Luna ordinal');
select pg_temp.expect_guard('luna_send:2');
select pg_temp.expect_guard('luna_send:3');
select pg_temp.expect_guard('luna_send:4');
select pg_temp.expect_guard('luna_send:5',failure=>'Unresolved previous inference');
select pg_temp.expect_guard('luna_cost:5',2500,false);
select pg_temp.expect_guard('luna_cost:3',237760,false);
select pg_temp.expect_guard('sol_cost:3',2500,false);
reset role;
select pg_temp.expect_ledger(4,4,4*237759);

-- Losing authorization or the lease cannot release an uncertain debit.
savepoint pending;
update student_private.campus_profile_consent set revoked_at=clock_timestamp() where user_id=auth.uid();
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:4',2500,false);
select pg_temp.expect_guard('luna_send:5',failure=>'Inactive Luna ticket');
reset role;
select pg_temp.expect_ledger(4,4,4*237759);
rollback to pending;
update student_private.campus_profile_runs set expires=clock_timestamp()-interval '1 second';
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:1',2500,false);
select pg_temp.expect_guard('luna_send:5',failure=>'Inactive Luna ticket');
rollback to pending;
update student_private.campus_profile_runs set pinned=repeat('a',64);
set local role written_student_job;
select pg_temp.expect_guard('luna_send:5',failure=>'Inactive Luna ticket');
rollback to pending;
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:4',4000);
select pg_temp.expect_guard('hold');
select pg_temp.expect_guard('luna_cost:3',3000,false);
select pg_temp.expect_guard('luna_send:5',failure=>'Invalid Luna ordinal');
reset role;
select pg_temp.expect_ledger(4,3,3*237759+4000);
rollback to pending;

-- Complete the newest batch first, refill the slot, then leave only #3.
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:4',4000);
select pg_temp.expect_guard('luna_cost:4',2000,false);
select pg_temp.expect_guard('luna_send:5');
select pg_temp.expect_guard('luna_send:6',failure=>'Invalid Luna ordinal');
select pg_temp.expect_guard('luna_cost:1',1000);
select pg_temp.expect_guard('luna_cost:5',5000);
select pg_temp.expect_guard('luna_cost:2',2000);
select pg_temp.expect_guard('reserve_sol',failure=>'Unresolved previous inference');
reset role;
select pg_temp.expect_ledger(5,1,237759+12000);
set local role authenticated;
do $$ begin
    if api.student_campus_sol_joint(current_setting('test.batch')::uuid)
           is distinct from '{"state":"unavailable","inferring":true}'::jsonb
    then raise exception 'Earlier pending batch hidden'; end if;
end $$;
set local role written_student_job;
select pg_temp.expect_guard('luna_cost:3',3000);
select pg_temp.expect_guard('reserve_sol');
select pg_temp.expect_guard('reserve_sol',null,false);
select pg_temp.expect_guard('luna_cost:6',1,false);
reset role;
select pg_temp.expect_ledger(6,1,5148000+15000);
set local role written_student_job;
select pg_temp.expect_guard('sol_cost:6',50000);
select pg_temp.expect_guard('sol_cost:6',1,false);
reset role;
select pg_temp.expect_ledger(6,0,65000);
rollback;
