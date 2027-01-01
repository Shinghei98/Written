-- Apply on the CLOSED original-project student overlay only. No login, event,
-- auth changes, funding, or scheduling. Only the release operator can open a
-- window. A missing window blocks sends even with a valid worker ticket.
begin;
set local lock_timeout='3s';
set local search_path=pg_catalog;
lock table student_private.campus_profile_pool, student_private.campus_profile_runs,
    student_private.campus_anchors, student_private.campus_profile_routes in share row exclusive mode;
do $$
begin
    if exists(select from student_private.campus_profile_pool)
       or exists(select from student_private.campus_profile_routes)
       or exists(select from student_private.campus_profile_runs)
       or exists(select from student_private.campus_profile_dispatch where remaining>0)
       or (select rolcanlogin from pg_roles where rolname='written_student_job') is distinct from false
       or not has_function_privilege('written_student_job',
           'student_private.campus_profile_guard(uuid,text,integer)', 'execute')
    then raise exception 'Expected closed student overlay'; end if;
end $$;

-- Amounts are integer microdollars. Journal entries survive lease loss,
-- account removal, disconnect, and pool teardown. No student identifiers,
-- request text or bearer tickets are retained in the accounting tables.
create table student_private.inference_window (
    event_id uuid primary key,
    opens_at timestamptz not null check(isfinite(opens_at)),
    closes_at timestamptz not null check(closes_at>opens_at and closes_at<=opens_at+interval '2 hours'),
    ceiling integer not null default 20000000 check(ceiling between 1 and 20000000),
    committed integer not null default 0 check(committed between 0 and ceiling)
);
create table student_private.inference_usage (
    lease_hash bytea not null check(octet_length(lease_hash)=32),
    ordinal integer not null check(ordinal between 1 and 402),
    primary key(lease_hash,ordinal),
    event_id uuid not null references student_private.inference_window,
    model text not null check(model in ('sol','luna')),
    reserved integer not null check(reserved>0),
    settled integer check(settled between 1 and reserved)
);
alter table student_private.inference_window enable row level security;
alter table student_private.inference_usage enable row level security;
revoke all on student_private.inference_window, student_private.inference_usage
    from public, anon, authenticated, service_role, written_student_job, written_student_worker;

-- Guard is called before the outbound HTTP request, on an autocommit
-- connection. Hold a full context at long-context Standard US rates even
-- if the local tokenizer underestimated. 1,050,000 inputs at $4.40/$0.22
-- per million and 32,000/8,192 outputs at $16.50/$0.825. Round upwards.
create function student_private.reserve_inference() returns trigger
language plpgsql security definer set search_path='' as $$
declare
    lease bytea:=sha256(uuid_send(new.ticket));
    engine text;
    amount integer;
    event uuid;
begin
    if new.calls<>old.calls+1 or new.ticket is null or old.ticket is distinct from new.ticket
       or new.state<>'running' or new.expires<=clock_timestamp()
    then raise exception 'Invalid student send'; end if;
    if new.sol_held>0 then
        engine:='sol'; amount:=5148000;
    elsif tg_table_name='campus_profile_runs' then
        if new.calls>=new.call_limit then raise exception 'Missing joint reservation'; end if;
        engine:='luna'; amount:=237759;
    else
        raise exception 'Missing source reservation';
    end if;
    if new.calls>1 and not exists(select from student_private.inference_usage
          where lease_hash=lease and ordinal=new.calls-1 and model='luna' and settled is not null)
    then raise exception 'Unresolved previous inference'; end if;
    -- One conditional row update serializes every student, job and model.
    -- A rejected insert or any later guard failure rolls this back too.
    update student_private.inference_window w set committed=w.committed+amount
      from student_private.campus_profile_pool p
      where p.event_id=w.event_id and not p.paused
        and p.opens_at=w.opens_at and p.closes_at=w.closes_at
        and w.opens_at<=clock_timestamp() and w.closes_at>clock_timestamp()
        and w.committed<=w.ceiling-amount
    returning w.event_id into event;
    if not found then raise exception 'Student inference window closed or insufficient'; end if;
    insert into student_private.inference_usage(lease_hash,ordinal,event_id,model,reserved)
       values(lease,new.calls,event,engine,amount);
    return new;
end $$;
revoke all on function student_private.reserve_inference()
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;
create trigger reserve_student_inference before update of calls on student_private.campus_anchors
    for each row when (new.calls is distinct from old.calls) execute function student_private.reserve_inference();
create trigger reserve_student_inference before update of calls on student_private.campus_profile_runs
    for each row when (new.calls is distinct from old.calls) execute function student_private.reserve_inference();

-- Preserve the six worker entry points. Only a still-current ticket can
-- settle its exact outstanding ordinal once. No receipt means no release.
create or replace function student_private.campus_profile_guard(p_ticket uuid,p_action text,p_phase integer default null)
 returns boolean language plpgsql security definer set search_path='' as $$
declare a student_private.campus_anchors;
        event uuid;
        release_amount integer;
begin
 if p_action<>'hold' then
   select * into a from student_private.campus_anchors where ticket=p_ticket;
   if found and student_private.sol_current(a) is not true then return false; end if;
 end if;
 if p_action ~ '^(sol|luna)_cost:[1-9][0-9]{0,2}$' then
    if p_phase is null or p_phase<=0
       or student_private.sol_guard_base(p_ticket,'current',null) is not true
    then return false; end if;
    update student_private.inference_usage set settled=p_phase
        where lease_hash=sha256(uuid_send(p_ticket)) and settled is null
          and model=split_part(p_action,'_',1)
          and ordinal=split_part(p_action,':',2)::integer and p_phase<=reserved
    returning event_id,reserved-p_phase into event,release_amount;
    if not found then return false; end if;
    update student_private.inference_window set committed=committed-release_amount where event_id=event;
    if not found then raise exception 'Missing inference window'; end if;
    return true;
 end if;
 return student_private.sol_guard_base(p_ticket,p_action,p_phase);
end $$;
commit;
