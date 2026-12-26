-- Deploy the updated push Edge Function first. Only an authenticated device
-- that left Grow during an unfinished Personality import can receive an alert.
-- The existing social fan-out must never see the device or the account.
begin;
set local lock_timeout = '3s';

-- A device still registered to two accounts is ineligible until sign-out
-- clears the old registration. The existing primary key starts with user_id.
create index if not exists device_tokens_token_idx on public.device_tokens(token);

create table private.grow_notifications (
    user_id uuid not null,
    token text not null check (token ~ '^[0-9a-f]{64}$'),
    source text not null default 'chatgpt' check (source='chatgpt'),
    route_token uuid not null,
    event_sequence bigint not null,
    import_id uuid,
    departed_at timestamptz,
    delivery_id uuid unique,
    queued_revision text,
    queued_at timestamptz,
    sent_import_id uuid,
    sent_revision text,
    primary key(user_id,token),
    foreign key(user_id,token) references public.device_tokens(user_id,token) on delete cascade,
    foreign key(user_id,source) references public.source_connections(user_id,source) on delete cascade
);
alter table private.grow_notifications enable row level security;
revoke all on private.grow_notifications from public, anon, authenticated, service_role;

-- Use the same evidence, receipt and selection checks as the live review.
-- Recheck at claim time too. An intervening source edit invalidates the alert.
create function private.grow_report(p_owner uuid,p_import_id uuid)
returns table(revision text,completed_at timestamptz)
language sql stable security invoker set search_path='' as $$
    select j.revision,j.completed_at
      from private.personality_jobs j
      join private.personality_claim_reports r using(user_id,import_id,revision)
      join private.personality_question_scope(p_owner,p_import_id) s
        on (s.input_revision,s.fingerprint)=(r.revision,r.prediction_sha256)
     where j.user_id=p_owner and j.import_id=p_import_id and j.completed_at is not null
       and r.selection_version=private.personality_card_selection()
$$;
revoke all on function private.grow_report(uuid,uuid) from public,anon,authenticated,service_role;

-- A watch ends on return, replacement, disconnect or delivery. An analysis
-- may wait in a queue, so only the delivery handle expires by elapsed time.
-- pg_net dispatches only after commit. Only an opaque, single-use handle
-- crosses the webhook. In particular an older Edge Function lacks the
-- user_id required for its existing all-devices path.
create function private.queue_grow_notification(p_owner uuid,p_import_id uuid)
returns void language plpgsql security invoker set search_path='' as $$
declare
    cfg private.push_config;
    report record;
    handle uuid;
begin
    if not exists(select from private.grow_notifications n
                   where n.user_id=p_owner and n.import_id=p_import_id
                     and n.departed_at is not null)
    then return; end if;
    select * into cfg from private.push_config where id;
    if not found then return; end if;
    select * into report from private.grow_report(p_owner,p_import_id);
    if not found then return; end if;

    for handle in
        update private.grow_notifications n
           set delivery_id=gen_random_uuid(), queued_at=clock_timestamp(), queued_revision=report.revision
         where n.user_id=p_owner and n.import_id=p_import_id
           and n.departed_at <= report.completed_at
           and n.queued_revision is distinct from report.revision
           and (n.sent_import_id,n.sent_revision) is distinct from (p_import_id,report.revision)
        returning n.delivery_id
    loop
        perform net.http_post(
            url:=cfg.url,
            headers:=jsonb_build_object('Content-Type','application/json','x-push-secret',cfg.secret),
            body:=jsonb_build_object('category','grow','delivery_id',handle));
    end loop;
exception when others then
    -- A notification outage must not roll back a user's completed profile.
    raise warning 'Grow notification queue unavailable (%)',sqlstate;
end $$;
revoke all on function private.queue_grow_notification(uuid,uuid) from public,anon,authenticated,service_role;

-- Both profile writers set completed_at before publishing the sealed report
-- header in the same transaction. A bare job update is insufficient.
create function private.notify_grow_report() returns trigger
language plpgsql security definer set search_path='' as $$
begin
    perform private.queue_grow_notification(new.user_id,new.import_id);
    return new;
end $$;
revoke all on function private.notify_grow_report() from public,anon,authenticated,service_role;
create trigger notify_grow_report after insert on private.personality_claim_reports
    for each row when (new.selection_version is not null)
    execute function private.notify_grow_report();

-- A device sends its increasing Unix-microsecond event sequence on departure
-- and return. A cancellation that arrives first still fences an older arm.
-- Keep the last sent revision across cancellations for idempotent re-entry.
create function api.set_grow_notification(
    p_token text, p_route_token uuid, p_import_id uuid, p_away boolean, p_sequence bigint
) returns table(armed boolean)
language plpgsql security definer set search_path='' as $$
declare
    me uuid := auth.uid();
    departed timestamptz;
    received timestamptz := clock_timestamp();
begin
    armed:=false;
    if me is null or p_token is null or p_token !~ '^[0-9a-f]{64}$'
       or p_route_token is null or p_sequence is null or p_sequence<=0 or p_away is null
       or not exists(select from public.device_tokens d where d.user_id=me and d.token=p_token)
    then return next; return; end if;

    -- Serialize with the publisher, which locks this same source before
    -- inserting its header. Uploads can still be in flight before a job exists.
    perform from public.source_connections where user_id=me and source='chatgpt' for update;
    if not found then return next; return; end if;
    if p_away then
        if p_import_id is null or not exists (
            select from public.summary_distilled_records d where d.user_id=me
               and d.source='chatgpt' and d.data_type='personality_v4' and d.item_id='current'
               and d.removed_at is null and d.extra->>'import_id'=p_import_id::text)
           or exists(select from public.device_tokens d where d.token=p_token and d.user_id<>me)
        then return next; return; end if;
        -- Catch only completions after this departure, never an old result
        -- seen while the app was validating its cache on a cold launch.
        departed:=least(received,greatest(received-interval '15 seconds',
                       to_timestamp(p_sequence/1000000.0)));
    end if;

    insert into private.grow_notifications as n
        (user_id,token,route_token,event_sequence,import_id,departed_at)
    values(me,p_token,p_route_token,p_sequence,case when p_away then p_import_id end,departed)
    on conflict(user_id,token) do update
       set event_sequence=excluded.event_sequence, route_token=excluded.route_token,
           import_id=excluded.import_id, departed_at=excluded.departed_at,
           delivery_id=null, queued_at=null, queued_revision=null
     where n.event_sequence<excluded.event_sequence;
    if found and p_away then
        perform private.queue_grow_notification(me,p_import_id);
        armed:=true;
    elsif p_away then
        -- Retrying an unacknowledged request must not change its handle.
        armed:=exists(select from private.grow_notifications g
                       where g.user_id=me and g.token=p_token and g.route_token=p_route_token
                         and g.import_id=p_import_id and g.event_sequence=p_sequence);
    end if;
    return next;
end $$;
revoke all on function api.set_grow_notification(text,uuid,uuid,boolean,bigint)
    from public,anon,authenticated,service_role;
grant execute on function api.set_grow_notification(text,uuid,uuid,boolean,bigint) to authenticated;

-- The Edge Function uses its existing service credential and public schema.
-- Atomic consumption prevents retries and simultaneous requests from sending
-- twice. Return and disconnect remove the handle even after pg_net queued it.
create function public.claim_grow_notification(p_delivery_id uuid)
returns table(user_id uuid,token text,environment text,route_token uuid)
language plpgsql security definer set search_path='' as $$
declare n private.grow_notifications;
begin
    select g.* into n from private.grow_notifications g
     where g.delivery_id=p_delivery_id and g.queued_at > clock_timestamp()-interval '2 minutes'
       and g.departed_at is not null for update;
    if not found or not exists(select from private.grow_report(n.user_id,n.import_id) r
                               where r.revision=n.queued_revision and r.completed_at>=n.departed_at)
       or exists(select from public.device_tokens d where d.token=n.token and d.user_id<>n.user_id)
    then return; end if;
    update private.grow_notifications g
       set sent_import_id=n.import_id, sent_revision=n.queued_revision, import_id=null,
           departed_at=null, delivery_id=null, queued_at=null, queued_revision=null
     where g.delivery_id=p_delivery_id;
    return query select d.user_id,d.token,d.environment,n.route_token
                   from public.device_tokens d where d.user_id=n.user_id and d.token=n.token;
end $$;
revoke all on function public.claim_grow_notification(uuid) from public,anon,authenticated,service_role;
grant execute on function public.claim_grow_notification(uuid) to service_role;

notify pgrst,'reload schema';
commit;
