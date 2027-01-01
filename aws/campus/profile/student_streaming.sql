-- Apply once, in a transaction, after student_repeat and student_activity.
-- A complete reviewed graph can be shown before the inventory in that same
-- response has finished streaming. Keep the lease and all spend holds intact.
set local search_path=pg_catalog;
set local lock_timeout='3s';
lock table student_private.campus_profile_routes, student_private.campus_profile_runs,
           student_private.campus_anchors in share row exclusive mode;

alter table student_private.campus_anchors
    add column sol_staged_taps jsonb
       check(sol_staged_taps is null or (state='running' and sol_deck is not null
              and sol_path is not null and jsonb_array_length(sol_staged_taps) between 1 and 3)),
    add column photo_span interval,
    drop constraint campus_anchors_prepare,
    add constraint campus_anchors_prepare check(
       case when photo_span is null then prepare_until<=granted_at+interval '10 minutes'
            else source='photos' and photo_span>interval '0' and photo_span<=interval '10 minutes'
              and prepare_until<=granted_at+interval '2 hours' end);

-- Called by the same guarded worker that compiles the graph and checks its
-- effects. Only display data and private question bindings cross this boundary.
create function student_private.sol_preview(p_ticket uuid,p_proposal jsonb)
 returns boolean language plpgsql security definer set search_path='' as $$
declare a student_private.campus_anchors;
        d jsonb:=p_proposal->'deck'; keys jsonb:=p_proposal->'keys';
        n integer;
begin
    select * into a from student_private.campus_anchors where ticket=p_ticket for update;
    if not found or a.state<>'running' or a.calls<>1 or a.sol_held<=0
       or student_private.campus_profile_guard(p_ticket,'current') is not true
       or not exists(select from student_private.inference_usage u
          where u.lease_hash=sha256(uuid_send(p_ticket)) and u.event_id=a.event_id
            and u.ordinal=a.calls and u.model='sol' and u.settled is null)
    then return false; end if;
    if jsonb_typeof(p_proposal) is distinct from 'object'
       or p_proposal-array['deck','keys']<>'{}'::jsonb
       or jsonb_typeof(keys) is distinct from 'object'
       or jsonb_typeof(d->'nodes') is distinct from 'array'
       or jsonb_typeof(d->'root') is distinct from 'number'
       or jsonb_typeof(d->'version') is distinct from 'number'
       or jsonb_typeof(d->'limit') is distinct from 'number'
       or student_private.sol_bound(d,a.source,a.revision,a.run_id) is not true
    then return false; end if;
    if a.sol_deck is not null then return a.sol_deck=d and a.sol_keys=keys; end if;
    n:=jsonb_array_length(d->'nodes');
    -- Three questions and four choices imply at most 1+4+16 reachable nodes.
    -- sol_bound already enforces strictly backward pointers and all four keys.
    if n>21 or exists(select from jsonb_array_elements(d->'nodes') elem
                         where jsonb_typeof(elem->'id') is distinct from 'number'
                           or jsonb_typeof(elem->'kind')<>'string' or jsonb_typeof(elem->'why')<>'string')
       or (select count(*) from jsonb_object_keys(keys))<>n
       or exists(select from generate_series(1,n) i
                 where jsonb_typeof(keys->i::text) is distinct from 'string'
                    or keys->>i::text !~ '^[0-9a-f]{64}$')
       or (with recursive walk(id,depth) as (
             select n,1 where n>0
             union
             select e.value::integer, w.depth+1 from walk w
             cross join lateral jsonb_each_text(d->'nodes'->(w.id-1)->'next') e
             where w.depth<=3 and e.value::integer>0
           ) select count(distinct id)<>n or coalesce(max(depth)>3,false) from walk)
    then return false; end if;
    update student_private.campus_anchors
       set sol_deck=d,sol_keys=keys,sol_path=case when n=0 then '[]'::jsonb end
     where ticket=p_ticket and expires>clock_timestamp() and valid_until>clock_timestamp();
    return found;
exception when data_exception then return false;
end $$;
revoke all on function student_private.sol_preview(uuid,jsonb)
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;
grant execute on function student_private.sol_preview(uuid,jsonb) to written_student_worker;

-- The internal scheduler and Personality still see a running predecessor.
-- Reopening Grow must not show the same answered cards a second time.
create or replace function student_api.campus_sol_pending() returns table(source text,run_id uuid)
 language sql stable security definer set search_path='' as $$
 select a.source,a.run_id from student_private.campus_anchors a
  where a.user_id=auth.uid() and a.source<>'chatgpt'
    and a.state in ('queued','running','ready') and a.sol_path is null
    and student_private.sol_pending(a)
    and (a.state<>'running' or a.sol_deck is null or student_private.sol_current(a))
  order by a.granted_at,a.run_id
$$;
create or replace function student_api.campus_anchors_status(p_source text) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare a student_private.campus_anchors;
begin
 select * into a from student_private.campus_anchors where user_id=auth.uid() and source=p_source for update;
 if found and (a.state='ready' or (a.state='running' and a.sol_deck is not null)) then
   if a.state='running' then
     if student_private.campus_profile_guard(a.ticket,'current') is not true then return '{"state":"expired"}'; end if;
     if a.sol_path is not null then
       return jsonb_build_object('state','complete','run_id',a.run_id,'inventory_pending',true);
     end if;
   elsif student_private.sol_current(a) is not true then return '{"state":"expired"}'; end if;
   return jsonb_build_object('state','ready','run_id',a.run_id,'revision',a.revision,'deck',a.sol_deck);
 end if;
 return student_api.sol_status_base(p_source);
end $$;

-- Both timings use the original correction rules, once. An early swipe
-- cannot change the worker's pinned correction digest under its feet.
create function student_private.sol_apply_taps(a student_private.campus_anchors,taps jsonb)
 returns void language plpgsql set search_path='' as $$
declare card jsonb;
begin
   for card in select value from jsonb_array_elements(taps) loop
     if card->>'answer'='no' then
       insert into student_private.campus_corrections(user_id,source,scope,run_id,revision,question_id,question,proposition,answered_at)
         values(a.user_id,a.source,student_private.anchor_scope(a.source,a.policy),a.run_id,a.revision,
                card->>'id',card->>'question',card->>'proposition',clock_timestamp()) on conflict do nothing;
     elsif card->>'answer' in ('yes','favourite') then
       delete from student_private.campus_corrections where user_id=a.user_id and source=a.source and question_id=card->>'id';
     end if;
   end loop;
end $$;
revoke all on function student_private.sol_apply_taps(student_private.campus_anchors,jsonb)
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;

-- Only clients explicitly requesting a queue-aware photo review get a
-- processing clock that starts on pickup. Old absolute windows never change.
create function student_private.sol_on_transition() returns trigger
 language plpgsql set search_path='' as $$
begin
   if new.state='running' and old.state='queued' and old.photo_span is not null then
      new.prepare_until:=least(new.valid_until,clock_timestamp()+old.photo_span);
      new.expires:=least(new.expires,new.prepare_until);
   elsif new.state in ('held','revoked') then
      new.sol_staged_taps:=null;
   end if;
   return new;
end $$;
create trigger sol_on_transition before update of state on student_private.campus_anchors
 for each row execute function student_private.sol_on_transition();

-- A stream that failed after showing a deck cannot silently contribute
-- guesses or unverified answers to queued work. Health remains isolated.
create function student_private.sol_late_hold() returns trigger
 language plpgsql set search_path='' as $$
begin
   update student_private.campus_anchors set state='held',photo_sample=null
    where user_id=old.user_id and event_id=old.event_id and state='queued' and source<>'health'
      and (granted_at,run_id)>(old.granted_at,old.run_id);
   return null;
end $$;
create trigger sol_late_hold after update of state on student_private.campus_anchors
 for each row when (old.state='running' and old.sol_deck is not null
                    and old.source<>'health' and new.state='held')
 execute function student_private.sol_late_hold();
revoke all on function student_private.sol_on_transition(),student_private.sol_late_hold()
    from public,anon,authenticated,service_role,written_student_job,written_student_worker;

-- Preserve the deployed admission, settlement, ownership and answer-walk
-- checks. Abort on schema drift instead of replacing an unexpected function.
do $upgrade$
declare change record; body text;
    submit constant regprocedure:='student_api.commit_campus_sol_deck(uuid,text,text[])'::regprocedure;
    finish constant regprocedure:='student_private.campus_profile_complete(uuid,jsonb)'::regprocedure;
    admission constant regprocedure:='student_private.anchor_request(text,text,uuid,jsonb,integer)'::regprocedure;
begin
    for change in select * from (values
      -- A concurrent evidence edit invalidates the old deck immediately.
      -- Keep dependent work queued until the worker holds it or the lease
      -- expires. Otherwise dispatch can race ahead of the late hold.
      ('student_private.sol_pending(student_private.campus_anchors)'::regprocedure,
       $old$when 'running' then a.expires>clock_timestamp() and student_private.sol_current(a)$old$,
       $new$when 'running' then a.expires>clock_timestamp() and (a.sol_deck is not null or student_private.sol_current(a))$new$),
      (admission,$old$pending integer;$old$,
       $new$pending integer;
    queued_photo boolean:=p_source='photos' and p_policy='campus-photo-anchors-sol-us-stream-v1';$new$),
      (admission,$old$if p_policy is distinct from 'campus-photo-anchors-sol-us-v1'$old$,
       $new$if queued_photo then p_policy:='campus-photo-anchors-sol-us-v1'; end if;
        if p_policy is distinct from 'campus-photo-anchors-sol-us-v1'$new$),
      (admission,$old$if r.expires_at<=clock_timestamp()$old$,
       $new$if a.state='running' and a.expires>clock_timestamp() and a.valid_until>clock_timestamp()
    then return '{"state":"unavailable"}'; end if;
    if r.expires_at<=clock_timestamp()$new$),
      (admission,$old$prepare_until,photo_selection,photo_sample)
        values(me,p_source,e.event_id,run,rev,p_policy,t,deadline,debit,prepare_until,p_selection,p_sample);$old$,
       $new$prepare_until,photo_selection,photo_sample,photo_span)
        values(me,p_source,e.event_id,run,rev,p_policy,t,deadline,debit,
          case when queued_photo then deadline else prepare_until end,p_selection,p_sample,
          case when queued_photo then prepare_until-t end);$new$),

      (submit,$old$if a.state not in ('ready','complete') or not student_private.sol_current(a)$old$,
       $new$if a.state='running' then
     if a.sol_deck is null or student_private.campus_profile_guard(a.ticket,'current') is not true
     then return '{"state":"denied"}'; end if;
   elsif a.state not in ('ready','complete') or student_private.sol_current(a) is not true$new$),
      (submit,$old$if old_path is not null then$old$,
       $new$if old_path is not null then
   if a.state='running' and path=old_path then return '{"state":"complete","inventory_pending":true}'; end if;$new$),
      (submit,$old$(a.source is not null and a.state<>'ready')$old$,
       $new$(a.source is not null and a.state not in ('ready','running'))$new$),
      (submit,$old$   for card in select value from jsonb_array_elements(taps) loop
     if card->>'answer'='no' then
       insert into student_private.campus_corrections(user_id,source,scope,run_id,revision,question_id,question,proposition,answered_at)
         values(me,a.source,student_private.anchor_scope(a.source,a.policy),a.run_id,a.revision,
                card->>'id',card->>'question',card->>'proposition',clock_timestamp()) on conflict do nothing;
     elsif card->>'answer' in ('yes','favourite') then
       delete from student_private.campus_corrections where user_id=me and source=a.source and question_id=card->>'id';
     end if;
   end loop;$old$,
       $new$   if a.state='running' then
     update student_private.campus_anchors set sol_path=path,sol_staged_taps=taps
      where ticket=a.ticket and sol_path is null and expires>clock_timestamp() and valid_until>clock_timestamp();
     if not found then return '{"state":"denied"}'; end if;
     return '{"state":"complete","inventory_pending":true}';
   end if;
   perform student_private.sol_apply_taps(a,taps);$new$),

      -- Take the route lock before the ticket lock, like the tap RPC.
      (finish,$old$ select * into a from student_private.campus_anchors where ticket=p_ticket for update;$old$,
       $new$ perform from student_private.campus_profile_routes where user_id in (
    select user_id from student_private.campus_anchors where ticket=p_ticket
    union all select user_id from student_private.campus_profile_runs where ticket=p_ticket
 ) for update;
 select * into a from student_private.campus_anchors where ticket=p_ticket for update;$new$),
      (finish,$old$or (a.calls=1)<>(d is not null)$old$,
       $new$or (a.sol_deck is not null and (d is distinct from a.sol_deck
           or p_result->'keys' is distinct from a.sol_keys))
       or (a.calls=1)<>(d is not null)$new$),
      (finish,$old$if used is null or used<0$old$,
       $new$if reserved>0 and not exists(select from student_private.inference_usage
      where lease_hash=sha256(uuid_send(p_ticket)) and ordinal=coalesce(a.calls,r.calls)
        and model='sol' and settled is not null)
 then return false; end if;
 if used is null or used<0$new$),
      (finish,$old$state=case when coalesce((d->>'root')::int,0)>0 then 'ready' else 'complete' end,
     sol_path=case when d->>'root'='0' then '[]'::jsonb end,ticket=null,expires=null$old$,
       $new$state=case when sol_path is null and coalesce((d->>'root')::int,0)>0 then 'ready' else 'complete' end,
     sol_path=coalesce(sol_path,case when d->>'root'='0' then '[]'::jsonb end),
     answers=coalesce(sol_staged_taps,answers),sol_staged_taps=null,ticket=null,expires=null$new$),
      (finish,$old$if not found then return false; end if;
 else
   if not student_private.campus_profile_complete_global$old$,
       $new$if not found then return false; end if;
   if a.sol_staged_taps is not null then perform student_private.sol_apply_taps(a,a.sol_staged_taps); end if;
 else
   if not student_private.campus_profile_complete_global$new$)
    ) edits(fn,prior,replacement) loop
        body:=pg_get_functiondef(change.fn);
        if cardinality(string_to_array(body,change.prior)) is distinct from 2
        then raise exception 'Unexpected student function %, expected fragment %',change.fn,change.prior; end if;
        execute replace(body,change.prior,change.replacement);
    end loop;
end $upgrade$;
