-- PGlite only. Real grants, reservations, worker/public RPCs and revocations.
-- All evidence, display graphs and model receipts here are synthetic.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
select set_config('test.selection',gen_random_uuid()::text,true);
select set_config('test.outsider',gen_random_uuid()::text,true);
insert into auth.users(id) values(current_setting('test.outsider')::uuid);
set local role anon;
select public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1);
set local role authenticated;
select api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99);
reset role;
insert into public.source_connections(user_id,source,last_distilled_at,record_count)
 select auth.uid(),s,now(),1 from unnest(array['amazon','photos','youtube']) t(s)
 on conflict(user_id,source) do update set last_distilled_at=excluded.last_distilled_at;
insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
 values(auth.uid(),'amazon','purchased_product','book','Pottery','','{}',now()),
       (auth.uid(),'photos','photo_summary','library','Library','An image.',
          jsonb_build_object('images','1','sample',current_setting('test.selection')),now()),
       (auth.uid(),'youtube','liked_video','video','Glazing','','{}',now());

create function pg_temp.check_stream(ok boolean,label text) returns void
 language plpgsql security invoker as $$
begin
  if ok is not true then raise exception 'Streaming check failed: %',label; end if;
end $$;
create function pg_temp.take_stream(src text) returns void
 language plpgsql security invoker as $$
declare e uuid:=current_setting('test.event')::uuid; j jsonb; k uuid; rev text; run uuid;
begin
    update student_private.campus_profile_pool set next_start=null,last_launch=null;
    set local role anon;
    perform pg_temp.check_stream(public.student_written_profile_pool_dispatch(repeat('a',64),e,0,1)
                                  =case when src is null then 0 else 1 end,'FIFO dispatch '||coalesce(src,'blocked'));
    set local role written_student_job;
    j:=student_private.campus_profile_pool_take(e);
    if src is null then
       perform pg_temp.check_stream(j->>'ticket' is null,'no premature lease');
    else
       perform pg_temp.check_stream(j#>>'{data,source}'=src,'FIFO pickup '||src);
       k:=(j->>'ticket')::uuid; rev:=j#>>'{data,revision}'; run:=(j#>>'{data,import}')::uuid;
       perform set_config('test.job',j::text,true);
       perform set_config('test.k',k::text,true);
       perform set_config('test.rev',rev,true);
       perform set_config('test.run',run::text,true);
       perform set_config('test.final',jsonb_build_object('sol_units',40000,
         'record',jsonb_build_object('owner',j#>>'{data,owner}','run',run,'revision',rev,'policy','breadth-v1'),
         'keys',jsonb_build_object('1',repeat('b',64),'2',repeat('c',64)),
         'deck',jsonb_build_object('version',1,'source',src,'revision',rev,'ticket',run,'limit',3,'root',2,
              'nodes','[{"id":1,"question":"Do you still make pottery?",
                          "next":{"yes":0,"no":0,"skip":0,"favourite":0}},
                        {"id":2,"question":"Have you made pottery?",
                          "next":{"yes":1,"no":0,"skip":0,"favourite":1}}]'::jsonb))::text,true);
    end if;
    reset role;
end $$;
create function pg_temp.photos(policy text) returns jsonb language sql security invoker as $$
 select api.student_request_campus_photo_anchors(current_setting('test.selection')::uuid,
     '{"images":1,"counts":{"book":1}}',590000,policy)
$$;
create function pg_temp.swipe(path text[]) returns jsonb language sql security invoker as $$
 select api.student_commit_campus_sol_deck(current_setting('test.run')::uuid,current_setting('test.rev'),path)
$$;
set local role authenticated;
select pg_temp.check_stream(api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1')->>'state'='queued','first grant');
reset role;
select pg_temp.take_stream('amazon');
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.k')::uuid;
    proposal jsonb:=current_setting('test.final')::jsonb-array['record','sol_units'];
begin
    perform pg_temp.check_stream(not student_private.sol_preview(k,proposal),'no unfunded preview');
    perform pg_temp.check_stream(student_private.campus_sol_reserve(k,50000),'reserve');
    perform pg_temp.check_stream(not student_private.sol_preview(k,proposal#-'{keys,1}'),'missing private binding');
    perform pg_temp.check_stream(not student_private.sol_preview(k,proposal#-'{deck,nodes,1,next,no}'),'missing branch');
    perform pg_temp.check_stream(not student_private.sol_preview(k,jsonb_set(proposal,'{deck,ticket}','"wrong"')),'wrong run');
    perform pg_temp.check_stream(not student_private.sol_preview(k,
      jsonb_set(proposal,'{deck,nodes,1,next}','{"yes":0,"favourite":0,"no":0,"skip":0}')),'unreachable card');
    perform pg_temp.check_stream(not student_private.sol_preview(k,proposal||'{"record":{}}'),'private fields');
    perform pg_temp.check_stream(student_private.sol_preview(k,proposal),'preview');
    perform pg_temp.check_stream(student_private.sol_preview(k,proposal),'same preview retry');
    perform pg_temp.check_stream(not student_private.sol_preview(k,
        jsonb_set(proposal,'{deck,nodes,1,question}','"Changed?"')),'no replacement');
end $$;
set local role authenticated;
select pg_temp.check_stream(api.student_campus_anchors_status('amazon')=jsonb_build_object(
    'state','ready','run_id',current_setting('test.run'),'revision',current_setting('test.rev'),
    'deck',current_setting('test.final')::jsonb->'deck'),'exact ready response before receipt');
select set_config('request.jwt.claim.sub',current_setting('test.outsider'),true);
select pg_temp.check_stream(api.student_campus_anchors_status('amazon')->>'state'<>'ready'
   and pg_temp.swipe(array['no'])->>'state'='denied','another owner');
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
select pg_temp.check_stream(pg_temp.swipe(array['yes'])->>'state'='denied'
   and pg_temp.swipe(array['no','no'])->>'state'='denied'
   and pg_temp.swipe(array['invalid'])->>'state'='denied','invalid paths');
select pg_temp.check_stream(api.student_commit_campus_sol_deck(current_setting('test.run')::uuid,
   repeat('0',64),array['no'])->>'state'='denied','wrong revision');

-- One accepted graph still blocks Personality even if the resume list is empty.
savepoint one;
select pg_temp.check_stream(pg_temp.swipe(array['no'])->>'state'='complete','short path');
select pg_temp.check_stream(not exists(select from api.student_campus_sol_pending()),'answered preview hidden');
select pg_temp.check_stream((select state='source_pending' from api.student_request_campus_anchor_profile(
    gen_random_uuid(),null,array['amazon','chatgpt'],'campus-anchors-sol-us-v1')),'Personality waits for inventory');
rollback to one;
-- A legacy client and duplicate admission never restart a photo timer.
savepoint legacy;
select pg_temp.check_stream(pg_temp.photos('campus-photo-anchors-sol-us-v1')->>'state'='queued','legacy photo');
select pg_temp.check_stream(pg_temp.photos('campus-photo-anchors-sol-us-stream-v1')->>'state'='queued','opt-in retry');
reset role;
select pg_temp.check_stream((select photo_span is null and prepare_until<=granted_at+interval '10 minutes'
     from student_private.campus_anchors where user_id=auth.uid() and source='photos'),'legacy deadline');
rollback to legacy;
select pg_temp.check_stream(pg_temp.photos('campus-photo-anchors-sol-us-stream-v1')->>'state'='queued','second grant');
select pg_temp.check_stream(api.student_request_campus_anchors('youtube','campus-anchors-sol-us-v1')->>'state'='queued','third grant');
select pg_temp.check_stream((select array_agg(source) from api.student_campus_sol_pending())
     =array['amazon','photos','youtube'],'recover queued and unanswered');
reset role;
select pg_temp.take_stream(null);
set local role authenticated;
select pg_temp.check_stream(pg_temp.swipe(array['favourite','no'])='{"state":"complete","inventory_pending":true}'::jsonb,'early branch');
select pg_temp.check_stream(pg_temp.swipe(array['favourite','no'])='{"state":"complete","inventory_pending":true}'::jsonb,'retry');
select pg_temp.check_stream(pg_temp.swipe(array['skip'])->>'state'='denied','conflicting path');
select pg_temp.check_stream(api.student_campus_anchors_status('amazon')=jsonb_build_object(
    'state','complete','run_id',current_setting('test.run'),'inventory_pending',true),'no second deck');
select pg_temp.check_stream((select array_agg(source) from api.student_campus_sol_pending())
     =array['photos','youtube'],'recover remaining sources');
reset role;
select pg_temp.check_stream((select student_private.sol_pending(a) and state='running' and answers='[]'::jsonb
   and sol_record is null and sol_staged_taps#>>'{0,answer}'='favourite'
   from student_private.campus_anchors a where ticket=current_setting('test.k')::uuid)
   and not exists(select from student_private.campus_corrections where user_id=auth.uid()),'no premature claims or corrections');
select pg_temp.take_stream(null);
savepoint live;
update public.distilled_records set name='Updated' where source='amazon' and user_id=auth.uid();
set local role authenticated;
select pg_temp.check_stream(api.student_request_campus_anchors('amazon','campus-anchors-sol-us-v1')->>'state'='unavailable'
    and api.student_campus_anchors_status('amazon')->>'state'='expired','no active replacement with changed evidence');
set local role written_student_job;
select pg_temp.check_stream(not student_private.campus_profile_guard(current_setting('test.k')::uuid,'current')
    and not student_private.campus_profile_complete(current_setting('test.k')::uuid,current_setting('test.final')::jsonb),
    'stale receipt');
reset role;
select pg_temp.take_stream(null);
rollback to live;
set local role written_student_job;
select pg_temp.check_stream(student_private.campus_profile_guard(current_setting('test.k')::uuid,'hold'),'hold');
reset role;
select pg_temp.check_stream((select count(*)=3 and bool_and(state='held' and sol_path is null and sol_deck is null
      and sol_staged_taps is null and photo_sample is null) from student_private.campus_anchors
      where source in ('amazon','photos','youtube') and user_id=auth.uid())
   and exists(select from student_private.inference_usage where lease_hash=sha256(uuid_send(current_setting('test.k')::uuid))
      and settled is null),'failed tail freezes dependents and preserves charge');
rollback to live;
set local role authenticated;
select api.student_revoke_campus_anchors('amazon');
set local role written_student_job;
select pg_temp.check_stream(not student_private.campus_profile_guard(current_setting('test.k')::uuid,'current')
   and not student_private.campus_profile_complete(current_setting('test.k')::uuid,current_setting('test.final')::jsonb),'revoked');
rollback to live;
update student_private.campus_anchors set expires=clock_timestamp()-interval '1 second'
    where ticket=current_setting('test.k')::uuid;
set local role authenticated;
select pg_temp.check_stream(pg_temp.swipe(array['favourite','no'])->>'state'='denied'
     and api.student_campus_anchors_status('amazon')->>'state'<>'complete','expired lease');
rollback to live;
set local role written_student_job;
do $$ declare k uuid:=current_setting('test.k')::uuid; payload jsonb:=current_setting('test.final')::jsonb;
begin
    perform pg_temp.check_stream(not student_private.campus_profile_complete(k,payload),'no premature settlement');
    perform pg_temp.check_stream(student_private.campus_profile_guard(k,'sol_cost:1',30000),'settle once');
    perform pg_temp.check_stream(not student_private.campus_profile_guard(k,'sol_cost:1',30000),'duplicate settlement');
    perform pg_temp.check_stream(not student_private.campus_profile_complete(k,
        jsonb_set(payload,'{deck,nodes,0,question}','"Changed?"')),'changed graph');
    perform pg_temp.check_stream(not student_private.campus_profile_complete(k,
        jsonb_set(payload,'{keys,1}',to_jsonb(repeat('f',64)))),'changed private binding');
    perform pg_temp.check_stream(student_private.campus_profile_complete(k,payload),'same graph');
    perform pg_temp.check_stream(not student_private.campus_profile_complete(k,payload),'duplicate publication');
end $$;
set local role authenticated;
select pg_temp.check_stream(pg_temp.swipe(array['favourite','no'])='{"state":"complete"}'::jsonb
    and pg_temp.swipe(array['yes','no'])->>'state'='denied','final path immutable');
reset role;
select pg_temp.check_stream((select count(*)=1 from student_private.campus_corrections
    where user_id=auth.uid() and source='amazon' and proposition=repeat('b',64)),'correction applied once');
select pg_temp.take_stream('photos');
select pg_temp.check_stream((select prepare_until<=clock_timestamp()+interval '590 seconds'
    and photo_span>interval '0' and expires<=prepare_until from student_private.campus_anchors
    where ticket=current_setting('test.k')::uuid),'processing-only photo clock');
select pg_temp.check_stream(current_setting('test.job')::jsonb#>'{data,sol_history,0,path}'='["favourite","no"]'::jsonb
   and current_setting('test.job')::jsonb#>>'{data,sol_history,0,record,policy}'='breadth-v1','second sees settled history');

-- Early abstention unblocks the phone without letting the next generation
-- overtake an incomplete inventory.
select set_config('test.final',jsonb_set(jsonb_set(jsonb_set(
    current_setting('test.final')::jsonb,'{deck,nodes}','[]'),'{deck,root}','0'),'{keys}','{}')::text,true);
set local role written_student_job;
select pg_temp.check_stream(student_private.campus_sol_reserve(current_setting('test.k')::uuid,50000),'photo reserve');
select pg_temp.check_stream(student_private.sol_preview(current_setting('test.k')::uuid,
    current_setting('test.final')::jsonb-array['record','sol_units']),'abstention preview');
set local role authenticated;
select pg_temp.check_stream(api.student_campus_anchors_status('photos')=jsonb_build_object(
    'state','complete','run_id',current_setting('test.run'),'inventory_pending',true),'no fabricated card');
reset role;
select pg_temp.take_stream(null);
set local role written_student_job;
select pg_temp.check_stream(student_private.campus_profile_guard(current_setting('test.k')::uuid,'sol_cost:1',30000),'photo receipt');
select pg_temp.check_stream(student_private.campus_profile_complete(current_setting('test.k')::uuid,
    current_setting('test.final')::jsonb),'photo inventory');
reset role;
select pg_temp.take_stream('youtube');
select pg_temp.check_stream(jsonb_array_length(current_setting('test.job')::jsonb#>'{data,sol_history}')=2
   and current_setting('test.job')::jsonb#>'{data,sol_history,1,path}'='[]'::jsonb,'third receives both histories');
-- Inventory can also finish before the user taps.
set local role written_student_job;
select pg_temp.check_stream(student_private.campus_sol_reserve(current_setting('test.k')::uuid,50000),'third reserve');
select pg_temp.check_stream(student_private.sol_preview(current_setting('test.k')::uuid,
    current_setting('test.final')::jsonb-array['record','sol_units']),'third preview');
select pg_temp.check_stream(student_private.campus_profile_guard(current_setting('test.k')::uuid,'sol_cost:1',30000),'third receipt');
select pg_temp.check_stream(student_private.campus_profile_complete(current_setting('test.k')::uuid,
    current_setting('test.final')::jsonb),'third inventory');
set local role authenticated;
select pg_temp.check_stream(api.student_campus_anchors_status('youtube')->>'state'='ready','final-first response');
select pg_temp.check_stream(pg_temp.swipe(array['skip'])='{"state":"complete"}'::jsonb,'late swipe');
select pg_temp.check_stream(not exists(select from api.student_campus_sol_pending()),'queue drained');
rollback;
