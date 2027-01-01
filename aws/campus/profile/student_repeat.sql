-- Apply once, as one transaction, after continuous student activation.
-- This upgrades only the student overlay. Never refill a balance, open a
-- route, change the worker role or release an unreceipted reservation here.
set local search_path=pg_catalog;
set local lock_timeout='3s';
lock table student_private.campus_profile_routes, student_private.campus_profile_runs,
    student_private.campus_anchors, student_private.campus_profile_pool,
    student_private.inference_window, student_private.inference_usage,
    student_private.campus_spend_month, student_private.campus_spend_lane
    in share row exclusive mode;
do $check$
begin
    if (select count(*) from student_private.campus_spend_month)<>1
       or (select count(*) from student_private.campus_spend_lane)<>1
       or not exists (
          select from student_private.inference_window w
          join student_private.campus_profile_pool p using(event_id)
          join student_private.campus_nova_rehearsal r using(event_id)
          join student_private.campus_spend_month m on m.approval=w.event_id
          join student_private.campus_spend_lane l using(month_start)
          where w.closes_at='infinity' and p.closes_at=w.closes_at and p.opens_at=w.opens_at
            and not p.paused and r.enabled and r.ends=w.closes_at and r.starts=w.opens_at
            and m.month_start=student_private.spend_month() and m.enabled and l.enabled
            and l.lane='profile' and w.ceiling=20000000
            and w.committed=(select coalesce(sum(coalesce(u.settled,u.reserved)),0)
                             from student_private.inference_usage u where u.event_id=w.event_id))
       or (select count(*) from pg_trigger where tgname='reserve_student_inference'
           and tgenabled in ('O','A') and tgfoid='student_private.reserve_inference()'::regprocedure
           and tgrelid in ('student_private.campus_anchors'::regclass,
                           'student_private.campus_profile_runs'::regclass))<>2
       or exists(select from student_private.campus_profile_runs where state in ('queued','running'))
       or exists(select from student_private.campus_anchors where state in ('queued','running'))
    then raise exception 'Expected idle continuous student event with intact ledger and both guards'; end if;
end $check$;

-- Keep all durable Sol totals. The worker must evaluate the cost of this
-- ticket against its request limit, independent of the owner's earlier jobs.
alter table student_private.campus_profile_routes
    drop constraint campus_profile_routes_sol_spent_check,
    add constraint campus_profile_routes_sol_spent_check check(sol_spent>=0);

-- Preserve the installed policy, source validation, replay checks, admission
-- locks and global debits. Keeping the route UPDATE still fires the advisory
-- fence. Legacy counters can reach zero and never gate future work.
do $upgrade$
declare change record; body text;
begin
    for change in select * from (values
      ('student_api.join_campus_rehearsal(text,integer)'::regprocedure,
       'values(me,access.deadline,1,student_private.nova96_sources(),true,22,t,t,p_policy)',
       'values(me,access.deadline,0,student_private.nova96_sources(),true,0,t,t,p_policy)'),
      ('student_api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure,
       'if route.jobs_left=0 or not exists(', 'if not exists('),
      ('student_api.request_campus_profile(uuid,jsonb,text[],text)'::regprocedure,
       'update student_private.campus_profile_routes set jobs_left=jobs_left-1 where user_id=me;',
       'update student_private.campus_profile_routes set jobs_left=greatest(0,jobs_left-1) where user_id=me;'),
      ('student_private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
       'if r.anchor_jobs_left=0 or r.jobs_left=0 or r.expires_at<=clock_timestamp()',
       'if r.expires_at<=clock_timestamp()'),
      ('student_private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure,
       'update student_private.campus_profile_routes set anchor_jobs_left=anchor_jobs_left-1 where user_id=me;',
       'update student_private.campus_profile_routes set anchor_jobs_left=greatest(0,anchor_jobs_left-1) where user_id=me;'),
      ('student_private.campus_sol_reserve(uuid,integer)'::regprocedure,
       'where user_id=me and sol_spent<=4000000-p_units;', 'where user_id=me;'),
      ('student_private.campus_profile_pool_take(uuid)'::regprocedure,
       'select sol_spent into strict total from student_private.campus_profile_routes where user_id=me;',
       $ticket$select sol_held into strict total from (
           select sol_held from student_private.campus_anchors
             where user_id=me and ticket=(job->>'ticket')::uuid
           union all
           select sol_held from student_private.campus_profile_runs
             where user_id=me and ticket=(job->>'ticket')::uuid
       ) ticket_budget;$ticket$)
    ) edits(fn,prior,replacement) loop
        body:=pg_get_functiondef(change.fn);
        if cardinality(string_to_array(body,change.prior)) is distinct from 2
        then raise exception 'Unexpected student function %',change.fn; end if;
        execute replace(body,change.prior,change.replacement);
    end loop;
end $upgrade$;

-- The earlier call-count ledger remains an independent shared backstop.
-- No individual can be cut off before the shared allowance on either axis.
update student_private.campus_spend_month set per_student=ceiling
    where month_start=student_private.spend_month();
update student_private.campus_spend_lane set student_units=max_units
    where month_start=student_private.spend_month() and lane='profile';

-- Keep the permanent journal anonymous. Link only future, actually reserved
-- tickets to a live route. Removing the route forgets its link and leaves
-- settled costs and outstanding holds intact. No ticket or content is copied.
create table student_private.inference_accounts (
    lease_hash bytea primary key check(octet_length(lease_hash)=32),
    user_id uuid not null references student_private.campus_profile_routes(user_id) on delete cascade,
    stage text not null check(stage in ('source','personality')),
    started_at timestamptz not null default clock_timestamp()
);
create index inference_accounts_user on student_private.inference_accounts(user_id);
alter table student_private.inference_accounts enable row level security;
revoke all on student_private.inference_accounts
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;
create function student_private.attribute_inference() returns trigger
language plpgsql security definer set search_path='' as $$
declare lease bytea:=sha256(uuid_send(new.ticket));
begin
    if not exists(select from student_private.inference_usage where lease_hash=lease and ordinal=1)
    then raise exception 'Missing student reservation'; end if;
    insert into student_private.inference_accounts(lease_hash,user_id,stage)
       values(lease,new.user_id,case tg_table_name when 'campus_anchors' then 'source'
                                                 when 'campus_profile_runs' then 'personality' end);
    return new;
end $$;
revoke all on function student_private.attribute_inference()
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;
create trigger attribute_student_inference after update of calls on student_private.campus_anchors
    for each row when (old.calls=0 and new.calls=1) execute function student_private.attribute_inference();
create trigger attribute_student_inference after update of calls on student_private.campus_profile_runs
    for each row when (old.calls=0 and new.calls=1) execute function student_private.attribute_inference();
