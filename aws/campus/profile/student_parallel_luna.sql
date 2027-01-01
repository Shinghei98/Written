-- Apply once inside a transaction after student_streaming. Keep the existing
-- worker and phone entry points. No new grants, role changes or spend resets.
set local search_path=pg_catalog;
set local lock_timeout='3s';
lock table student_private.campus_profile_routes, student_private.campus_profile_runs,
    student_private.campus_anchors, student_private.inference_window,
    student_private.inference_usage in share row exclusive mode;

do $upgrade$
declare
    debit constant regprocedure:='student_private.reserve_inference()'::regprocedure;
    guard constant regprocedure:='student_private.campus_profile_guard(uuid,text,integer)'::regprocedure;
    joint constant regprocedure:='student_api.campus_sol_joint(uuid)'::regprocedure;
    finish constant regprocedure:='student_private.campus_profile_complete(uuid,jsonb)'::regprocedure;
    change record;
    body text;
begin
    if to_regprocedure('student_private.sol_preview(uuid,jsonb)') is null
       or position('luna_send:' in pg_get_functiondef(guard))>0
    then raise exception 'Unexpected student parallel Luna baseline'; end if;
    for change in select * from (values
      (debit,$old$    amount integer;$old$,
       $new$    amount integer;
    previous_luna integer;
    outstanding integer;$new$),

      -- The ticket row is already locked. Ordinals are unique, monotone and
      -- bounded by the frozen manifest. Sol must consume the final slot only.
      (debit,$old$    if new.calls>1 and not exists(select from student_private.inference_usage
          where lease_hash=lease and ordinal=new.calls-1 and model='luna' and settled is not null)
    then raise exception 'Unresolved previous inference'; end if;$old$,
       $new$    select count(*),count(*) filter (where settled is null)
      into previous_luna,outstanding from student_private.inference_usage
      where lease_hash=lease and ordinal<=old.calls and model='luna';
    if previous_luna<>old.calls or (engine='sol' and outstanding>0)
       or (engine='luna' and outstanding>=4)
    then raise exception 'Unresolved previous inference'; end if;
    if tg_table_name='campus_profile_runs' then
        if (engine='sol' and new.calls<>new.call_limit) or (engine='luna' and not 'photos'=any(new.sources))
        then raise exception 'Unexpected student batch count'; end if;
    end if;$new$),

      -- Keep the original atomic debit. Only a live but short window with a
      -- receipt due on this ticket can ask a parallel worker to wait.
      (debit,$old$    if not found then raise exception 'Student inference window closed or insufficient'; end if;$old$,
       $new$    if not found then
        if engine='luna' and outstanding>0 and exists(
            select from student_private.inference_window w
              join student_private.campus_profile_pool p using(event_id)
             where not p.paused and p.opens_at=w.opens_at and p.closes_at=w.closes_at
               and w.opens_at<=clock_timestamp() and w.closes_at>clock_timestamp()
               and w.committed>w.ceiling-amount)
        then raise sqlstate 'PLN01' using message='Await outstanding Luna receipt'; end if;
        raise exception 'Student inference window closed or insufficient';
    end if;$new$),

      -- Never map a stale pin, lease failure, skipped or repeated send to
      -- transient contention. A false return is safe to retry after a receipt.
      (guard,$old$ if p_action<>'hold' then$old$,
       $new$ if left(p_action,10)='luna_send:' then
    if p_phase is not null or p_action !~ '^luna_send:[1-9][0-9]{0,2}$'
    then raise exception 'Invalid Luna action'; end if;
    perform from student_private.campus_profile_runs where ticket=p_ticket
      and state='running' and sol_held=0 and 'photos'=any(sources)
      and calls+1=split_part(p_action,':',2)::integer and calls+1<call_limit for update;
    if not found then raise exception 'Invalid Luna ordinal'; end if;
    begin
        if student_private.sol_guard_base(p_ticket,'send',null) is not true
        then raise exception 'Inactive Luna ticket'; end if;
        return true;
    exception when sqlstate 'PLN01' then return false;
    end;
 end if;
 -- Legacy workers still require the preceding receipt before another send.
 if p_action='send' then
    perform from student_private.campus_profile_runs where ticket=p_ticket for update;
    if found and exists(select from student_private.inference_usage
        where lease_hash=sha256(uuid_send(p_ticket)) and settled is null)
    then raise exception 'Unresolved previous inference'; end if;
 end if;
 if p_action<>'hold' then$new$),

      -- Completion order can differ from send order. An earlier outstanding
      -- Luna batch still counts as activity even if the latest one finished.
      (joint,$old$u.ordinal=r.calls$old$,
       $new$(u.ordinal=r.calls
          or (u.model='luna' and r.sol_held=0 and u.ordinal<r.calls))$new$),
      (finish,$old$if reserved>0 and not exists(select from student_private.inference_usage$old$,
       $new$if exists(select from student_private.inference_usage
      where lease_hash=sha256(uuid_send(p_ticket)) and settled is null)
 then return false; end if;
 if reserved>0 and not exists(select from student_private.inference_usage$new$)
    ) edits(fn,prior,replacement) loop
        body:=pg_get_functiondef(change.fn);
        if cardinality(string_to_array(body,change.prior)) is distinct from 2
        then raise exception 'Unexpected student parallel function %, expected fragment %',change.fn,change.prior; end if;
        execute replace(body,change.prior,change.replacement);
    end loop;
end $upgrade$;
