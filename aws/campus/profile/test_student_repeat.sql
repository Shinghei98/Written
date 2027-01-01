-- PGlite only. Run three times for the same formerly exhausted account. Model
-- responses and archive metadata are synthetic. Admissions, spends, swipes,
-- photo cutoffs and publications use the deployed role-specific interfaces.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
set local role anon;
select public.student_written_profile_pool_dispatch(repeat('a',64),current_setting('test.event')::uuid,0,1);
set local role authenticated;
do $$ begin
    if api.student_join_campus_rehearsal('campus-sol-breadth-us-v1',99)->>'state' is distinct from 'active'
    then raise exception 'Returning student blocked'; end if;
end $$;
reset role;
do $$
declare
    event uuid:=current_setting('test.event')::uuid;
    policy text:='campus-anchors-sol-us-v1';
    run uuid; ticket uuid; job jsonb; payload jsonb; rev text;
begin
    -- The third pass reconnects only Personality, with no source change.
    if current_setting('test.round')='3' then return; end if;
    insert into public.source_connections(user_id,source,last_distilled_at,record_count)
        select auth.uid(),s,now(),1 from unnest(array['amazon','photos']) t(s)
        on conflict(user_id,source) do update set last_distilled_at=excluded.last_distilled_at;
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
        values(auth.uid(),'amazon','purchased_product','book','Pottery volume '||current_setting('test.round'),'','{}',now()),
              (auth.uid(),'photos','photo_summary','library','Library','An image.','{}',now());
    update student_private.campus_profile_pool set next_start=null,last_launch=null;
    set local role authenticated;
    run:=(api.student_request_campus_anchors('amazon',policy)->>'run_id')::uuid;
    if run is null or api.student_request_campus_anchors('amazon',policy)->>'state' is distinct from 'queued'
    then raise exception 'Source admission or duplicate failed'; end if;
    set local role anon;
    if public.student_written_profile_pool_dispatch(repeat('a',64),event,0,1)<>1
    then raise exception 'Source not dispatched'; end if;
    set local role written_student_job;
    job:=student_private.campus_profile_pool_take(event);
    ticket:=(job->>'ticket')::uuid;
    rev:=job#>>'{data,revision}';
    -- Simulate a competing reservation after pickup. The rejected send must
    -- roll back the ticket's debit, attribution and temporary ceiling.
    reset role;
    begin
        update student_private.inference_window set ceiling=committed+5147999;
        set local role written_student_job;
        perform student_private.campus_sol_reserve(ticket,50000);
        raise exception 'Sent without shared headroom';
    exception when raise_exception then
        if sqlerrm<>'Student inference window closed or insufficient' then raise; end if;
    end;
    if exists(select from student_private.inference_accounts where lease_hash=sha256(uuid_send(ticket)))
    then raise exception 'Rejected request was attributed'; end if;
    set local role written_student_job;
    if job#>>'{data,import}' is distinct from run::text or job#>'{data,sol_spent}' is distinct from '0'::jsonb
       or student_private.campus_sol_reserve(ticket,4000001)
       or not student_private.campus_sol_reserve(ticket,50000)
       or student_private.campus_sol_reserve(ticket,50000)
       or not student_private.campus_profile_guard(ticket,'sol_cost:1',30000)
    then raise exception 'Source inherited old spend or bypassed the ticket limit'; end if;
    payload:=jsonb_build_object('sol_units',40000,'keys',jsonb_build_object('1',repeat('c',64)),
        'record',jsonb_build_object('owner',job#>>'{data,owner}','run',run,'revision',rev,'policy','breadth-v1'),
        'deck',jsonb_build_object('version',1,'source','amazon','revision',rev,'ticket',run,
             'limit',3,'root',1,'nodes','[{"id":1,"question":"Have you made pottery?",
                "next":{"yes":0,"no":0,"skip":0,"favourite":0}}]'::jsonb));
    if student_private.campus_profile_complete(ticket,payload) is not true
    then raise exception 'Source publication failed'; end if;
    set local role authenticated;
    if api.student_commit_campus_sol_deck(run,rev,array['yes'])->>'state' is distinct from 'complete'
    then raise exception 'Source answer rejected'; end if;
    reset role;
end $$;

-- Each paste has a new import and snapshot. Reuse the second image on pass 3.
do $$
declare
    batch uuid:=gen_random_uuid(); snapshot uuid:=gen_random_uuid();
    filename text:=replace(gen_random_uuid()::text,'-','')||'.jpg';
    sources text[]:=array['amazon','chatgpt','photos'];
    manifest jsonb:=jsonb_build_object('visibility','visible-only-v1','selection','visible-library-v1',
                                      'snapshot_id',snapshot,'count',1,'page_count',1);
    reply text;
begin
    insert into public.source_connections(user_id,source,last_distilled_at,record_count)
        values(auth.uid(),'chatgpt',now(),1)
        on conflict(user_id,source) do update set last_distilled_at=excluded.last_distilled_at;
    insert into storage.objects(bucket_id,name,owner_id,version,metadata)
        values('library-photos',private.import_storage_root(auth.uid())||'/internal-import.json',
               auth.uid()::text,'1',jsonb_build_object('size',141))
        on conflict do nothing;
    insert into public.distilled_records(user_id,source,data_type,item_id,name,detail,extra,collected_at)
        values(auth.uid(),'chatgpt','personality_v4','current','Personality','A fictional account.',
               jsonb_build_object('provider','chatgpt','import_id',batch),now());
    if current_setting('test.round')='3' then
        select photo->>'file' into strict filename from student_private.personality_photo_items where user_id=auth.uid();
    else
        insert into storage.objects(bucket_id,name,owner_id,version,metadata)
            values('library-photos',private.import_storage_root(auth.uid())||'/'||filename,
                   auth.uid()::text,'1',jsonb_build_object('size',33555));
    end if;
    set local role authenticated;
    if not api.student_stage_personality_photo_page(batch,snapshot,0,
           jsonb_build_array(jsonb_build_object('file',filename,'id','test')))
    then raise exception 'Photo staging rejected'; end if;
    for k in 1..2 loop
        select state into strict reply from api.student_request_campus_anchor_profile(
            batch,manifest,sources,'campus-anchors-sol-us-v1');
        if reply is distinct from 'queued' then raise exception 'Profile admission % returned %',k,reply; end if;
    end loop;
    reset role;
    if (select count(*) from student_private.personality_photo_items where user_id=auth.uid())<>1
       or not exists(select from student_private.personality_photo_items
            join student_private.personality_photo_inputs using(user_id) where user_id=auth.uid()
            and import_id=batch and object_name=private.import_storage_root(auth.uid())||'/'||filename)
    then raise exception 'New import inherited the prior photo cutoff'; end if;
end $$;
commit;

-- The worker publishes after the enqueue transaction supersedes old results.
begin;
select set_config('request.jwt.claim.sub',current_setting('test.old'),true);
update student_private.campus_profile_pool set next_start=null;
do $$
declare
    n integer:=current_setting('test.round')::integer;
    reviews integer:=least(n,2);
    calls integer:=reviews+n*2;
    cost integer:=reviews*30000+n*52500;
    me uuid:=auth.uid(); batch uuid; ticket uuid; job jsonb; payload jsonb;
    source_run uuid;
begin
    select run_id into strict source_run from student_private.campus_anchors where user_id=me and source='amazon';
    select import_id,jsonb_build_object('sol_units',60000,'owner',me,'import_id',import_id,
           'revision',revision,'selection',student_private.personality_card_selection(),
           'digest',encode(sha256(uuid_send(import_id)),'hex'),'provider','chatgpt',
           'detail_sha256',encode(sha256(convert_to('A fictional account.','UTF8')),'hex'),
           'questions','[]'::jsonb,'claims','[]'::jsonb,'withheld','[]'::jsonb,
           'evidence','[]'::jsonb,'aliases','{}'::jsonb,'origin',null)
      into strict batch,payload from student_private.campus_profile_runs where user_id=me and state='queued';
    set local role written_student_job;
    job:=student_private.campus_profile_pool_take(current_setting('test.event')::uuid);
    ticket:=(job->>'ticket')::uuid;
    if job#>>'{data,import}' is distinct from batch::text
       or job#>'{data,sol_spent}' is distinct from '0'::jsonb
       or job#>>'{data,sol_history,0,run}' is distinct from source_run::text
       or job#>>'{data,sol_history,0,path,0}' is distinct from 'yes'
    then raise exception 'Joint lease retained previous spend or lost the new source'; end if;
    if not student_private.campus_profile_guard(ticket,'send')
       or not student_private.campus_profile_guard(ticket,'luna_cost:1',2500)
       or not student_private.campus_sol_reserve(ticket,100000)
       or not student_private.campus_profile_guard(ticket,'sol_cost:2',50000)
       or student_private.campus_profile_guard(ticket,'sol_cost:2',1)
       or student_private.campus_profile_complete(ticket,payload) is not true
    then raise exception 'Joint funding, settlement or publication failed'; end if;
    set local role authenticated;
    if (select state from api.student_request_campus_anchor_profile(batch,null,
          array['amazon','chatgpt','photos'],'campus-anchors-sol-us-v1')) is distinct from 'complete'
       or (select r.payload->>'ready' from api.student_personality_claim_review(batch) r) is distinct from 'true'
       or (select extra->>'import_id' from public.student_summary_distilled_records
            where data_type='personality_result') is distinct from batch::text
       or exists(select from public.summary_distilled_records where data_type='personality_result')
    then raise exception 'Duplicate profile or publication scope failed'; end if;
    reset role;
    if (select count(*) from student_private.campus_profile_consent where user_id=me)<>n
       or not exists(select from student_private.campus_profile_routes where user_id=me
                        and jobs_left=0 and anchor_jobs_left=0 and sol_spent=4000000+reviews*40000+n*60000)
       or (select sum(units) from student_private.campus_spend_ledger)<>423+calls
       or not exists(select from student_private.campus_profile_budget
                      where jobs_left=158-reviews-n and calls_left=2538-calls)
       or not exists(select from student_private.inference_window
                      where ceiling=20000000 and committed=389097+cost)
       or (select count(*) from student_private.inference_usage)<>6+calls
       or (select count(*) from student_private.inference_accounts where user_id=me and stage='source')<>reviews
       or (select count(*) from student_private.inference_accounts where user_id=me and stage='personality')<>n
       or (select sum(settled) from student_private.inference_usage
            join student_private.inference_accounts using(lease_hash) where user_id=me) is distinct from cost
    then raise exception 'Run % reset historical spend, lost attribution or charged twice',n; end if;
end $$;
commit;
