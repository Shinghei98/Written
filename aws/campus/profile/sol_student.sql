-- Student Sol installation, after anchor_context_scope.sql. Only an empty,
-- closed installation may switch providers. Never convert a prior opt-in.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';
lock table private.campus_profile_routes, private.campus_profile_dispatch,
 private.campus_profile_runs, private.campus_profile_pool, private.campus_profile_consent,
 private.campus_anchors, private.campus_spend_month in share row exclusive mode;
do $empty$
begin
 if exists(select from private.campus_profile_routes) or exists(select from private.campus_profile_dispatch)
 or exists(select from private.campus_profile_pool) or exists(select from private.campus_profile_consent)
 or exists(select from private.campus_profile_runs) or exists(select from private.campus_anchors)
 or exists(select from private.campus_spend_month where enabled)
 or exists(select from private.campus_spend_ledger where actual is null)
 then raise exception 'Student Sol requires an empty closed installation'; end if;
end $empty$;

-- Keep the existing route, current-input, consent, spending, and publication
-- predicates. Only replace the provider binding and accepted client contract.
create function pg_temp.student_policy(body text) returns text language plpgsql as $$
begin
 body:=replace(body,'campus-us-nova-pro','campus-us-sol-breadth');
 body:=replace(body,'us.amazon.nova-pro-v1:0','gpt-6.2-sol');
 body:=replace(body,'campus-nova-rehearsal-96-v1','campus-sol-breadth-us-v1');
 body:=replace(body,'-nova-us-', '-sol-us-');
 return body;
end $$;
do $migrate$
declare f record; body text; original text;
begin
 for f in select conrelid::regclass as tab,conname,pg_get_constraintdef(oid) as contents
     from pg_constraint where connamespace='private'::regnamespace and contype='c'
     and conname in ('campus_profile_dispatch_pipeline_check','campus_profile_runs_pipeline_check',
                     'campus_profile_consent_anchor_policy_check','campus_profile_consent_policy_check',
                     'campus_profile_routes_rehearsal_policy_check','campus_anchors_check')
 loop
   body:=pg_temp.student_policy(f.contents);
   if body=f.contents then raise exception 'Unknown constraint %',f.conname; end if;
   execute format('alter table %s drop constraint %I, add constraint %I %s',f.tab,f.conname,f.conname,body);
 end loop;
 for f in select p.oid, p.proname from pg_proc p where p.prokind='f' and
   ((p.pronamespace='private'::regnamespace and p.proname in
    ('anchor_scope','anchor_request','anchor_current','anchor_global_response','anchor_global_admit',
     'anchor_snapshot','personality_anchor_snapshot','nova96_anchor_grant','nova96_member','nova96_access',
     'campus_profile_eligible','campus_profile_eligible_base','campus_profile_input_current',
     'campus_profile_pool_cutoff','campus_profile_pool_take_global','campus_profile_pool_take',
     'campus_profile_payload','campus_profile_complete_global','campus_profile_guard',
     'spend_profile','written_profile_heartbeat'))
    or (p.pronamespace='api'::regnamespace and p.proname in
     ('campus_rehearsal_status','join_campus_rehearsal','request_campus_anchor_profile',
      'request_campus_profile','revoke_campus_profile'))
    or (p.pronamespace='public'::regnamespace and p.proname='written_profile_pool_dispatch'))
 loop
   original:=pg_get_functiondef(f.oid);
   body:=pg_temp.student_policy(original);
   if f.proname='join_campus_rehearsal' then
     body:=replace(body,'p_build is distinct from 96','p_build is distinct from 98');
     body:=replace(body,'return private.join_campus_rehearsal_95(p_policy,p_build);',
                        'return jsonb_build_object(''state'',''unavailable'');');
     body:=replace(body,'true,18,t,t,p_policy','true,22,t,t,p_policy');
   elsif f.proname='campus_profile_complete_global' then
     -- A profile with no eligible cross-source evidence may legitimately abstain.
     -- A photo batch never substitutes for a paid, verified Sol generation.
     if cardinality(string_to_array(body,'or r.calls<1'))<>2 then raise exception 'Unexpected completion gate'; end if;
     body:=replace(body,'or r.calls<1',$a$or (r.sol_held>0 and r.calls<1)
       or (r.sol_held=0 and (r.sol_deck is not null or r.sol_path is not null
          or p_result->'claims' is distinct from '[]'::jsonb
          or p_result->'questions' is distinct from '[]'::jsonb
          or p_result->'aliases' is distinct from '{}'::jsonb
          or p_result->'evidence' is distinct from '[]'::jsonb
          or p_result->'withheld' is distinct from '[]'::jsonb
          or p_result->'origin' is distinct from 'null'::jsonb))$a$);
   elsif f.proname='campus_rehearsal_status' then
     body:=replace(body,'p_build=96','p_build=98');
   elsif f.proname='nova96_access' then
     body:=replace(body,'b.calls_left>=3','b.calls_left>=1');
   elsif f.proname='campus_profile_guard' then
     body:=replace(body,'and calls<2','and calls<1 and sol_held>0');
   elsif f.proname='request_campus_profile' then
     -- One joint generation and at most one Luna request per 25 selected images.
     body:=replace(body,'reserve:=2+(n+19)/20;', 'reserve:=1+(n+24)/25;');
     if position('reserve:=1+(n+24)/25;' in body)=0 then raise exception 'Unexpected image reservation'; end if;
   elsif f.proname='spend_profile' then
     body:=replace(body,'new.call_limit<2','new.call_limit<1');
   elsif f.proname='campus_profile_pool_take' then
     body:=replace(body,$a$then snap-'connection'$a$,$a$then snap$a$);
     -- Grants may overlap. Take the next connection only after the same
     -- owner's prior deck settles. Other owners and isolated fitness work
     -- are independent. The existing dispatcher lock serializes selection.
     body:=replace(body,$a$and private.anchor_current(x) and private.spend_current('profile',x.attempt)$a$,
       $a$and private.anchor_current(x) and private.spend_current('profile',x.attempt)
       and (x.source='health' or not exists(
           select from private.campus_anchors y
            where y.user_id=x.user_id and y.source<>'health' and y.run_id<>x.run_id
              and y.state in ('queued','running','ready')
              and (y.state<>'queued' or (y.granted_at,y.run_id)<(x.granted_at,x.run_id))
              and private.sol_pending(y)))$a$);
     if position('private.sol_pending(y)' in body)=0 then raise exception 'Unexpected pool definition'; end if;
   elsif f.proname='anchor_global_admit' then
     -- The joint deck and inventory share the same paid response.
     body:=replace(body,$a$if new.call_limit>=402 then raise sqlstate 'P0550'; end if;
    update private.campus_profile_budget set calls_left=calls_left-1 where singleton and calls_left>0;
    if not found then raise sqlstate 'P0550'; end if;
    update private.campus_profile_consent set reserved_calls=reserved_calls+1,anchor_policy=$a$,
       $a$update private.campus_profile_consent set anchor_policy=$a$);
     body:=replace(body,'new.call_limit:=new.call_limit+1;','');
     if position('reserved_calls=reserved_calls+1' in body)>0 or position('calls_left=calls_left-1' in body)>0
       then raise exception 'Unexpected joint reservation'; end if;
     -- A premature admission must roll back its reservations. In particular
     -- the legacy cutoff must never close a live deck without an answer.
     body:=replace(body,$a$new.anchor_ids:='{}';$a$,
       $a$if exists(select from private.campus_anchors x where x.user_id=new.user_id
                   and x.state in ('queued','running','ready') and private.sol_pending(x))
          then raise sqlstate 'P0550'; end if;
          new.anchor_ids:='{}';$a$);
     if position('private.sol_pending(x)' in body)=0 then raise exception 'Unexpected admission definition'; end if;
   elsif f.proname='request_campus_anchor_profile' then
     -- The route lock is already held. A waiting client can safely retry
     -- its own still-active grant without creating a job or debiting quota.
     body:=replace(body,$a$update private.campus_profile_routes set anchor_request=p_import_id$a$,
       $a$if exists(select from private.campus_anchors x where x.user_id=me
                   and x.state in ('queued','running','ready') and private.sol_pending(x))
          then state:='source_pending'; return next; return; end if;
          update private.campus_profile_routes set anchor_request=p_import_id$a$);
     if position('private.sol_pending(x)' in body)=0 then raise exception 'Unexpected profile request'; end if;
   elsif f.proname='anchor_request' then
     body:=replace(body,'b.calls_left<5','b.calls_left<2');
     body:=replace(body,'me,debit,debit,2)','me,debit,debit,1)');
     body:=replace(body,'calls_left=calls_left-2','calls_left=calls_left-1');
     if position('me,debit,debit,1)' in body)=0 or position('calls_left=calls_left-1' in body)=0
       then raise exception 'Unexpected source reservation'; end if;
     body:=replace(body,'p_remaining_ms not between 1 and 30000','p_remaining_ms not between 1 and 600000');
     body:=replace(body,$a$p_source='user'$a$,$a$p_source in ('user','chatgpt')$a$);
   end if;
   if body<>original then execute body; end if;
 end loop;
 body:=pg_get_viewdef('private.campus_sticker_reports'::regclass,false);
 execute 'create or replace view private.campus_sticker_reports with (security_invoker=true) as ' ||
         pg_temp.student_policy(body);
end $migrate$;
drop function pg_temp.student_policy(text);
drop index private.campus_profile_backlog;
create index campus_profile_backlog on private.campus_profile_runs(authorized_until)
 where pipeline='campus-us-sol-breadth' and state in ('queued','running');
-- Do not let a legacy client create individual answers or bypass joint review.
revoke execute on function api.campus_personality_anchors(text,uuid,text,text),
 api.answer_campus_anchor(uuid,text,text),api.request_campus_profile(uuid,jsonb,text[],text)
 from authenticated;

alter table private.campus_profile_routes add column sol_spent integer not null default 0
 check(sol_spent between 0 and 4000000);
alter table private.campus_anchors drop constraint campus_anchors_check2,
 add constraint campus_anchors_prepare check(prepare_until<=granted_at+interval '10 minutes'),
 add column sol_record jsonb, add column sol_deck jsonb, add column sol_path jsonb,
 add column sol_keys jsonb, add column sol_held integer not null default 0,
 add column sol_parents uuid[] not null default '{}';
alter table private.campus_profile_runs add column sol_deck jsonb, add column sol_path jsonb,
 add column sol_keys jsonb, add column sol_taps jsonb, add column sol_held integer not null default 0;
-- The legacy global corrections reader joins one-row-per-swipe receipts.
-- Joint decks have one report receipt and an independently replayed path.
alter table private.campus_corrections add column sol_question text
 check(sol_question is null or (source='global' and proposition is not null and length(sol_question) between 1 and 200));
create or replace function api.campus_corrections() returns table(id uuid,question text,source text,answered_at timestamptz)
 language sql stable security definer set search_path='' as $$
    select c.id,coalesce(c.sol_question,c.question),c.source,c.answered_at from private.campus_corrections c
     where c.user_id=auth.uid() and (c.source<>'global' or c.sol_question is not null)
    union all
    select g.id,g.question,'global',g.answered_at from private.anchor_global_corrections(auth.uid()) g
    order by 4 desc,1
$$;
-- Membership is pinned at the time of acquisition. Deleted, retracted,
-- superseded and incomplete histories can never be forwarded as testimony.
create function private.sol_prefix(me uuid, dest text, permitted uuid[]) returns jsonb
 language plpgsql stable set search_path='' as $$
declare a private.campus_anchors; ids uuid[]:='{}'; items jsonb:='[]';
begin
 if dest='health' then return items; end if;
 for a in select * from private.campus_anchors x where x.user_id=me and x.source<>'health'
    and x.state='complete' and x.sol_record is not null and x.sol_path is not null
    and (permitted is null or x.run_id=any(permitted)) and private.anchor_current(x)
    and (case when x.source='music_library' then 'apple_music' else x.source end)
      <> (case when dest='music_library' then 'apple_music' else dest end)
    order by cardinality(x.sol_parents),x.granted_at,x.run_id
 loop
   if a.sol_parents<>ids then continue; end if;
   items:=items||jsonb_build_array(jsonb_build_object('owner',me,'run',a.run_id,'revision',a.revision,
       'source',a.source,'record',a.sol_record,'path',a.sol_path));
   ids:=array_append(ids,a.run_id);
 end loop;
 return items;
end $$;
create function private.sol_ids(items jsonb) returns uuid[] language sql immutable set search_path='' as $$
 select array(select (e->>'run')::uuid from jsonb_array_elements(items) with ordinality t(e,n) order by n)
$$;
create function private.sol_current(a private.campus_anchors) returns boolean language sql stable set search_path='' as $$
 select private.anchor_current(a) and a.sol_parents=private.sol_ids(private.sol_prefix(a.user_id,a.source,a.sol_parents))
$$;
create function private.sol_pending(a private.campus_anchors) returns boolean language sql stable set search_path='' as $$
 select case a.state
   when 'queued' then a.valid_until>clock_timestamp()+interval '15 minutes'
     and (a.prepare_until is null or a.prepare_until>clock_timestamp())
     and private.spend_current('profile',a.attempt) and private.anchor_current(a)
   when 'running' then a.expires>clock_timestamp() and private.sol_current(a)
   when 'ready' then a.sol_deck is not null and a.sol_path is null and private.sol_current(a)
   else false end
$$;
revoke all on function private.sol_pending(private.campus_anchors)
 from public,anon,authenticated,service_role,written_profile_worker;
-- Resume only grants belonging to this account. The status RPC performs
-- another currentness check before returning an actual deck.
create function api.campus_sol_pending() returns table(source text,run_id uuid)
 language sql stable security definer set search_path='' as $$
 select a.source,a.run_id from private.campus_anchors a
  where a.user_id=auth.uid() and a.source<>'chatgpt'
    and a.state in ('queued','running','ready') and private.sol_pending(a)
  order by a.granted_at,a.run_id
$$;
revoke all on function api.campus_sol_pending()
 from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function api.campus_sol_pending() to authenticated;
create function private.sol_clear() returns trigger language plpgsql set search_path='' as $$
begin
 if new.state in ('held','revoked') or jsonb_array_length(new.answers)<jsonb_array_length(old.answers) then
   new.sol_path:=null; new.sol_deck:=null; new.sol_keys:=null; new.sol_record:=null;
 end if;
 return new;
end $$;
create trigger sol_clear before update on private.campus_anchors for each row execute function private.sol_clear();
create function private.sol_clear_joint() returns trigger language plpgsql set search_path='' as $$
begin
 if new.state<>'running' then new.sol_deck:=null; new.sol_taps:=null; new.sol_keys:=null; end if;
 if new.state not in ('running','complete') then new.sol_path:=null; end if;
 return new;
end $$;
create trigger sol_clear_joint before update on private.campus_profile_runs for each row execute function private.sol_clear_joint();
revoke execute on function private.sol_clear_joint() from public,anon,authenticated,service_role,written_profile_worker;

alter function private.campus_profile_payload(private.campus_profile_runs) rename to sol_payload_base;
create function private.campus_profile_payload(r private.campus_profile_runs) returns jsonb
 language plpgsql stable set search_path='' as $$
declare payload jsonb:=private.sol_payload_base(r); field text;
begin
 -- Preserve the exact set of connected sources for authorization checks.
 -- Exclude fitness evidence and testimony even from the worker's joint input.
 foreach field in array array['records','anchors','corrections'] loop
   if payload ? field then
     payload:=jsonb_set(payload,array[field],coalesce((select jsonb_agg(item order by ord)
       from jsonb_array_elements(payload->field) with ordinality rows(item,ord)
       where item->>'source'<>'health'),'[]'));
   end if;
 end loop;
 return payload||jsonb_build_object('sol_policy','campus-sol-breadth-us-v1',
            'sol_denials',coalesce((select jsonb_agg(c.proposition order by c.proposition)
              from private.campus_corrections c where c.user_id=r.user_id and c.sol_question is not null
                and c.scope<@r.sources),'[]'),
            'sol_history',private.sol_prefix(r.user_id,'combined',r.anchor_ids));
end
$$;

alter function private.campus_profile_pool_take(uuid) rename to sol_take_base;
create function private.campus_profile_pool_take(p_event uuid) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare job jsonb; me uuid; dest text; h jsonb; total integer;
begin
 job:=private.sol_take_base(p_event);
 if job is null or job='{}'::jsonb then return job; end if;
 me:=(job#>>'{data,owner}')::uuid;
 if not private.nova96_member(me) then raise exception 'Student consent required'; end if;
 dest:=job#>>'{data,source}';
 if job#>>'{data,kind}'='source' then
   h:=private.sol_prefix(me,dest,null);
   update private.campus_anchors set sol_parents=private.sol_ids(h) where ticket=(job->>'ticket')::uuid;
   if not found then raise exception 'Unbound source'; end if;
   job:=jsonb_set(job,'{data,sol_history}',h);
 end if;
 select sol_spent into strict total from private.campus_profile_routes where user_id=me;
 return jsonb_set(jsonb_set(job,'{data,sol_policy}',to_jsonb('campus-sol-breadth-us-v1'::text)),
                   '{data,sol_spent}',to_jsonb(total));
end $$;

alter function private.campus_profile_guard(uuid,text,integer) rename to sol_guard_base;
create function private.campus_profile_guard(p_ticket uuid,p_action text,p_phase integer default null)
 returns boolean language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors;
begin
 if p_action<>'hold' then
   select * into a from private.campus_anchors where ticket=p_ticket;
   if found and private.sol_current(a) is not true then return false; end if;
 end if;
 return private.sol_guard_base(p_ticket,p_action,p_phase);
end $$;
-- One Sol generation per ticket. Photo reads debit their existing separate
-- call allocation. Unknown provider outcomes keep the entire Sol reservation.
create function private.campus_sol_reserve(p_ticket uuid,p_units integer) returns boolean
 language plpgsql security definer set search_path='' as $$
declare me uuid;
begin
 if p_units is null or p_units not between 1 and 4000000 then return false; end if;
 select user_id into me from private.campus_anchors where ticket=p_ticket and sol_held=0
 union all select user_id from private.campus_profile_runs where ticket=p_ticket and sol_held=0;
 if me is null then return false; end if;
 perform from private.campus_profile_routes where user_id=me for update;
 if not private.campus_profile_guard(p_ticket,'current') then return false; end if;
 update private.campus_anchors set sol_held=p_units where ticket=p_ticket and sol_held=0;
 if not found then
    update private.campus_profile_runs set sol_held=p_units where ticket=p_ticket and sol_held=0;
    if not found then return false; end if;
 end if;
 update private.campus_profile_routes set sol_spent=sol_spent+p_units
   where user_id=me and sol_spent<=4000000-p_units;
 if not found or not private.campus_profile_guard(p_ticket,'send') then raise exception 'Unfunded student call'; end if;
 return true;
end $$;

-- Only return the validated public graph. No claims, witnesses beyond the
-- approved display reasons, model receipts, upstream tickets or credentials.
create function private.sol_bound(d jsonb, src text, rev text, run uuid) returns boolean
 language sql immutable set search_path='' as $$
 select coalesce(jsonb_typeof(d)='object' and d - array['version','source','revision','ticket','limit','root','nodes']='{}'
   and d->>'version'='1' and d->>'source'=src and d->>'revision'=rev and d->>'ticket'=run::text
   and (d->>'limit')::integer=case when src='combined' then 8 else 3 end
   and (d->>'root')::integer=jsonb_array_length(d->'nodes') and pg_column_size(d)<4000000
   and not exists(select from jsonb_array_elements(d->'nodes') with ordinality t(n,i)
         where jsonb_typeof(n)<>'object' or n-array['id','question','why','kind','next']<>'{}'::jsonb
           or (n->>'id')::integer is distinct from i or jsonb_typeof(n->'question') is distinct from 'string'
           or length(n->>'question') not between 1 and 200 or jsonb_typeof(n->'next') is distinct from 'object'
           or (n->'next') - array['yes','favourite','no','skip']<>'{}'::jsonb
           or exists(select from unnest(array['yes','favourite','no','skip']) k
                 where jsonb_typeof(n->'next'->k) is distinct from 'number'
                    or (n->'next'->>k)::int not between 0 and i-1)),false)
$$;

create or replace function private.campus_profile_complete(p_ticket uuid,p_result jsonb)
 returns boolean language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors; r private.campus_profile_runs;
 d jsonb:=nullif(p_result->'deck','null'); item jsonb:=nullif(p_result->'record','null');
 used integer:=(p_result->>'sol_units')::int; me uuid; reserved integer; tap jsonb;
begin
 select * into a from private.campus_anchors where ticket=p_ticket for update;
 if found then
    if not private.campus_profile_guard(p_ticket,'current') or a.calls>1 or (a.calls=1)<>(a.sol_held>0)
       or (a.calls=1)<>(d is not null) or (d is null)<>(item is null)
       or (d is not null and (not private.sol_bound(d,a.source,a.revision,a.run_id)
         or item->>'owner' is distinct from a.user_id::text or item->>'run' is distinct from a.run_id::text
         or item->>'revision' is distinct from a.revision or item->>'policy' is distinct from 'breadth-v1'
         or jsonb_typeof(p_result->'keys') is distinct from 'object'))
    then return false; end if;
    me:=a.user_id; reserved:=a.sol_held;
 else
    select * into r from private.campus_profile_runs where ticket=p_ticket for update;
    if not found or r.anchor_ids is null or (r.sol_deck is not null and r.sol_path is null)
       or p_result->'questions' is distinct from '[]'::jsonb then return false; end if;
    me:=r.user_id; reserved:=r.sol_held;
 end if;
 if used is null or used<0 or used>reserved or (used=0)<>(reserved=0) then return false; end if;
 if a.ticket is not null then
   update private.campus_anchors set sol_record=item,sol_deck=d,sol_keys=p_result->'keys',
     state=case when coalesce((d->>'root')::int,0)>0 then 'ready' else 'complete' end,
     sol_path=case when d->>'root'='0' then '[]'::jsonb end,ticket=null,expires=null
   where ticket=p_ticket and expires>clock_timestamp() and valid_until>clock_timestamp();
   if not found then return false; end if;
 else
   if not private.campus_profile_complete_global(p_ticket,p_result-'sol_units') then return false; end if;
   -- Only a successfully replayed, published joint review can change future
   -- corrections. This occurs after the pinned input check in the same transaction.
   for tap in select value from jsonb_array_elements(r.sol_taps) loop
     if tap->>'answer'='skip' then continue; end if;
     delete from private.campus_corrections where user_id=me and sol_question is not null
         and proposition=tap->>'proposition';
     if tap->>'answer'='no' then
       insert into private.campus_corrections(user_id,source,scope,run_id,revision,question_id,
                                               receipt,proposition,sol_question,answered_at)
         values(me,'global',array_remove(r.sources,'health'),r.import_id,r.revision,tap->>'id',
                p_result->>'digest',tap->>'proposition',tap->>'question',clock_timestamp());
     end if;
   end loop;
 end if;
 update private.campus_profile_routes set sol_spent=sol_spent-reserved+used where user_id=me;
 if not found then raise exception 'Missing student route'; end if;
 return true;
end $$;

-- The full profile worker owns the pinned revision until the joint path is
-- returned or authorization ends. There is no second model submission.
create function private.campus_sol_joint(p_ticket uuid,p_pending jsonb) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare r private.campus_profile_runs;
begin
 select * into r from private.campus_profile_runs where ticket=p_ticket for update;
 if not found or r.anchor_ids is null or r.sol_held=0 or not private.campus_profile_current(p_ticket)
    or r.pinned is distinct from private.anchor_revision(private.campus_profile_payload(r))
 then raise exception 'Stale interview'; end if;
 if p_pending is not null then
    if r.sol_deck is not null or not private.sol_bound(p_pending->'deck','combined',r.revision,r.import_id)
       or p_pending#>>'{deck,root}'='0' or jsonb_typeof(p_pending->'keys') is distinct from 'object'
       then raise exception 'Invalid joint plan'; end if;
    update private.campus_profile_runs set sol_deck=p_pending->'deck',sol_keys=p_pending->'keys' where ticket=p_ticket;
 elsif r.sol_deck is null then
    raise exception 'Missing joint plan';
 end if;
 if r.sol_path is null then return '{"state":"waiting"}'; end if;
 return jsonb_build_object('state','complete','path',r.sol_path);
end $$;
create function api.campus_sol_joint(p_import_id uuid) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare r private.campus_profile_runs;
begin
 select * into r from private.campus_profile_runs where user_id=auth.uid() and import_id=p_import_id;
 if not found or not coalesce(private.campus_profile_current(r.ticket),false)
    or r.sol_deck is null or r.sol_path is not null
    or r.pinned is distinct from private.anchor_revision(private.campus_profile_payload(r))
 then return '{"state":"unavailable"}'; end if;
 return jsonb_build_object('state','ready','run_id',r.import_id,'revision',r.revision,'deck',r.sol_deck);
end $$;

alter function api.campus_anchors_status(text) rename to sol_status_base;
create function api.campus_anchors_status(p_source text) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare a private.campus_anchors;
begin
 select * into a from private.campus_anchors where user_id=auth.uid() and source=p_source for update;
 if found and a.state='ready' then
   if not private.sol_current(a) then return '{"state":"expired"}'; end if;
   return jsonb_build_object('state','ready','run_id',a.run_id,'revision',a.revision,'deck',a.sol_deck);
 end if;
 return api.sol_status_base(p_source);
end $$;

-- The account can choose a path, never its questions or effects. Reject extra
-- or partial answers before writing corrections. Identical retries are safe.
create function api.commit_campus_sol_deck(p_run_id uuid,p_revision text,p_answers text[]) returns jsonb
 language plpgsql security definer set search_path='' as $$
declare me uuid:=auth.uid(); a private.campus_anchors; r private.campus_profile_runs;
 d jsonb; old_path jsonb; path jsonb:=to_jsonb(p_answers); taps jsonb:='[]'; card jsonb;
 pos integer; answer text; prop text; qid text;
begin
 if me is null or p_run_id is null or p_revision is null or p_answers is null
    or array_ndims(p_answers) is distinct from 1 or cardinality(p_answers) not between 1 and 8
 then return '{"state":"denied"}'; end if;
 perform from private.campus_profile_routes where user_id=me for update;
 select * into a from private.campus_anchors where user_id=me and run_id=p_run_id and revision=p_revision for update;
 if found then
   if a.state not in ('ready','complete') or not private.sol_current(a) then return '{"state":"denied"}'; end if;
   d:=a.sol_deck; old_path:=a.sol_path;
 else
   select * into r from private.campus_profile_runs where user_id=me and import_id=p_run_id and revision=p_revision for update;
   if not found or (r.state<>'complete' and (not coalesce(private.campus_profile_current(r.ticket),false)
      or r.pinned is distinct from private.anchor_revision(private.campus_profile_payload(r))))
   then return '{"state":"denied"}'; end if;
   d:=r.sol_deck; old_path:=r.sol_path;
 end if;
 if old_path is not null then
   return jsonb_build_object('state',case when path=old_path then 'complete' else 'denied' end);
 end if;
 if d is null or cardinality(p_answers)>(d->>'limit')::int or
    (a.source is not null and a.state<>'ready') then return '{"state":"denied"}'; end if;
 pos:=(d->>'root')::int;
 foreach answer in array p_answers loop
   if pos=0 or answer is null or answer not in ('yes','no','favourite','skip') then return '{"state":"denied"}'; end if;
   card:=d->'nodes'->(pos-1);
   prop:=coalesce(a.sol_keys,r.sol_keys)->>pos::text;
   qid:='Q'||left(prop,24);
   if prop is null or prop!~'^[0-9a-f]{64}$' then return '{"state":"denied"}'; end if;
   taps:=taps||jsonb_build_array(jsonb_build_object('id',qid,'question',card->>'question','answer',answer,'proposition',prop));
   pos:=(card->'next'->>answer)::int;
 end loop;
 if pos is distinct from 0 then return '{"state":"denied"}'; end if;
 if a.source is null then
   update private.campus_profile_runs set sol_path=path,sol_taps=taps where ticket=r.ticket and state='running';
 else
   for card in select value from jsonb_array_elements(taps) loop
     if card->>'answer'='no' then
       insert into private.campus_corrections(user_id,source,scope,run_id,revision,question_id,question,proposition,answered_at)
         values(me,a.source,private.anchor_scope(a.source,a.policy),a.run_id,a.revision,
                card->>'id',card->>'question',card->>'proposition',clock_timestamp()) on conflict do nothing;
     elsif card->>'answer' in ('yes','favourite') then
       delete from private.campus_corrections where user_id=me and source=a.source and question_id=card->>'id';
     end if;
   end loop;
   update private.campus_anchors set state='complete',answers=taps,sol_path=path where run_id=a.run_id;
 end if;
 if not found then raise exception 'Stale interview'; end if;
 return '{"state":"complete"}';
end $$;
revoke all on function private.sol_prefix(uuid,text,uuid[]),private.sol_ids(jsonb),
 private.sol_current(private.campus_anchors),private.sol_clear(),private.sol_payload_base(private.campus_profile_runs),
 private.campus_profile_payload(private.campus_profile_runs),private.sol_take_base(uuid),
 private.campus_profile_pool_take(uuid),private.sol_guard_base(uuid,text,integer),
 private.campus_profile_guard(uuid,text,integer),private.campus_sol_reserve(uuid,integer),
 private.sol_bound(jsonb,text,text,uuid),private.campus_sol_joint(uuid,jsonb),
 api.sol_status_base(text),api.campus_anchors_status(text),api.campus_sol_joint(uuid),
 api.commit_campus_sol_deck(uuid,text,text[])
 from public,anon,authenticated,service_role,written_profile_worker;
grant execute on function private.campus_profile_pool_take(uuid),private.campus_profile_guard(uuid,text,integer),
 private.campus_sol_reserve(uuid,integer),private.campus_sol_joint(uuid,jsonb) to written_profile_worker;
grant execute on function api.campus_anchors_status(text),api.campus_sol_joint(uuid),
 api.commit_campus_sol_deck(uuid,text,text[]) to authenticated;
commit;
