-- Optional pilot cutover after 0549 and ../profile/admission.sql.
-- Run once with all legacy artwork consumers stopped. Never apply to replay.
begin;
set local lock_timeout='3s';
lock table private.sticker_dispatch_config, private.pet_art_service,
           private.pet_art, private.origin_art in share row exclusive mode;
do $$ begin
    if exists(select from private.sticker_dispatch_config where enabled_until>clock_timestamp())
       or exists(select from private.pet_art_service where until_at>clock_timestamp())
       or exists(select from private.pet_art where expires_at>clock_timestamp())
       or exists(select from private.origin_art where leased_until>clock_timestamp()) then
        raise exception 'Stop and drain artwork before installing the campus gate';
    end if;
end $$;
alter table private.sticker_dispatch_config
    add column pet_leases_left integer not null default 0 check(pet_leases_left between 0 and 1000),
    add column origin_leases_left integer not null default 0 check(origin_leases_left between 0 and 1000);
update private.sticker_dispatch_config set last_tick=null,pet_checked_until=null;

-- A completed cloud receipt, never a matching name or a desktop report.
-- The profile inference deadline limits inference. Delivered reports remain
-- valid only on the same current input, policy, receipt and approved route.
create view private.campus_sticker_reports with (security_invoker=true) as
    select r.user_id,r.import_id,h.origin_city,h.origin_country
      from private.campus_profile_runs r
      join private.campus_profile_routes a on a.user_id=r.user_id
      join private.campus_profile_consent c on (c.user_id,c.import_id,c.revision,c.sources)=
                                               (r.user_id,r.import_id,r.revision,r.sources)
      join private.report_hometowns h on (h.user_id,h.import_id,h.revision,h.prediction_sha256)=
                                         (r.user_id,r.import_id,r.revision,r.receipt)
      cross join lateral private.personality_question_scope(r.user_id,r.import_id) s
     where not a.paused and a.expires_at>clock_timestamp() and c.sources<@a.allowed_sources
       and c.revoked_at is null and c.policy='campus-profile-us-v1'
       and r.pipeline='campus-us-sol61' and r.state='complete' and r.calls>0 and c.submitted=r.calls
       and (s.input_revision,s.fingerprint)=(r.revision,r.receipt)
       and h.selection_version=private.personality_card_selection();

-- A final paid lease may finish after decrementing the balance to zero.
-- A hard stop, stale scheduler or failed pet readiness check closes every ticket.
create function private.campus_sticker_open(p_lane text) returns boolean
language sql stable security invoker set search_path='' as $$
    select exists(select from private.sticker_dispatch_config d
        where d.singleton and isfinite(d.enabled_until) and d.enabled_until>clock_timestamp()
          and d.last_tick>clock_timestamp()-interval '3 minutes'
          and d.last_tick<=clock_timestamp()
          and (p_lane='origin' or (p_lane='pet' and isfinite(d.pet_checked_until)
                                            and d.pet_checked_until>clock_timestamp())))
$$;
revoke all on function private.campus_sticker_open(text) from public,anon,authenticated,service_role;

-- 0548 checks this same view at each ticket check and publication. Keep
-- the globally shared style/country/city cache and the owner's readback intact.
create or replace view private.requested_origin_art with (security_invoker=true) as
    select r.origin_city as city, lower(normalize(r.origin_city, NFC)) as city_key,
           r.origin_country as country
      from private.campus_sticker_reports r
     where r.origin_country is not null and private.campus_sticker_open('origin');

create view private.campus_origin_due with (security_invoker=true) as
    select q.city,q.country,q.city_key,a.retry_at from private.requested_origin_art q
    left join private.origin_art a
      on (a.style,a.country,a.city_key)=(private.origin_art_style(),q.country,q.city_key)
    where a.style is null or (a.attempts<3 and a.retry_at<=clock_timestamp());

-- Keep the original consent scope and latest connected retailer manifest.
create view private.campus_pet_due with (security_invoker=true) as
    select a.user_id,a.import_id,a.scope,a.due_at,i.profiles
      from private.pet_art a
      join private.campus_sticker_reports r using(user_id,import_id)
      cross join lateral private.pet_art_input(a.user_id,a.import_id) i
     where a.outcome is null and a.attempts<3 and a.due_at<=clock_timestamp()
       and a.scope=i.scope and private.campus_sticker_open('pet');
revoke all on private.campus_sticker_reports,private.requested_origin_art,
    private.campus_origin_due,private.campus_pet_due from public,anon,authenticated,service_role;

-- Preserve the exact 0548 owner RPC and broker behind two narrow gates.
-- Neither app nor broker can call the moved functions directly.
alter function api.pet_sticker(uuid,text,text) set schema private;
alter function public.pet_archive_path(uuid,text) set schema private;
revoke all on function private.pet_sticker(uuid,text,text),private.pet_archive_path(uuid,text)
    from public,anon,authenticated,service_role;

create function api.pet_sticker(p_import_id uuid,p_action text default 'status',p_scope text default null)
returns table(payload jsonb) language plpgsql volatile security definer set search_path='' as $$
declare available boolean;
begin
    if p_action='remove' then
        return query select * from private.pet_sticker(p_import_id,p_action,p_scope);
        return;
    end if;
    available:=private.campus_sticker_open('pet')
        and exists(select from private.sticker_dispatch_config where pet_leases_left>0)
        and exists(select from private.campus_sticker_reports r
                    where (r.user_id,r.import_id)=(auth.uid(),p_import_id));
    -- Outside the gate only pre-existing status and owner removal survive.
    return query select q.payload from private.pet_sticker(p_import_id,
        case when not available and p_action='request_v1' then 'status' else p_action end,p_scope) q
        where available or (q.payload->>'state'<>'available'
            and (p_action<>'request_v1' or q.payload->>'scope'=p_scope));
end $$;
revoke all on function api.pet_sticker(uuid,text,text) from public,anon,authenticated,service_role;
grant execute on function api.pet_sticker(uuid,text,text) to authenticated;

create or replace function private.pet_ticket_current(p_ticket uuid)
returns boolean language sql stable security definer set search_path='' as $$
    select private.campus_sticker_open('pet') and exists(
        select from private.pet_art a
          join private.campus_sticker_reports r using(user_id,import_id)
          cross join lateral private.pet_art_input(a.user_id,a.import_id) i
         where a.ticket=p_ticket and a.expires_at>clock_timestamp() and a.scope=i.scope)
$$;

create function public.pet_archive_path(p_ticket uuid,p_file text)
returns text language sql stable strict security definer set search_path='' as $$
    select case when private.pet_ticket_current(p_ticket)
                then private.pet_archive_path(p_ticket,p_file) end
$$;
revoke all on function public.pet_archive_path(uuid,text) from public,anon,authenticated,service_role;
grant execute on function public.pet_archive_path(uuid,text) to service_role;

-- Serialize successful lease debits with the 0549 tick and emergency stops.
-- Preserve the existing role grants by replacing the original worker functions.
create or replace function private.lease_pet_art()
returns table(ticket uuid,profiles jsonb)
language plpgsql volatile security definer set search_path='' as $$
begin
    perform from private.sticker_dispatch_config where singleton and pet_leases_left>0 for update;
    if not found then return; end if;
    return query
    with candidate as (
        select a.user_id,q.profiles from private.pet_art a
          join private.campus_pet_due q using(user_id,import_id,scope)
         where a.outcome is null and a.attempts<3 and a.due_at<=clock_timestamp()
         order by a.due_at,a.user_id limit 1 for update of a skip locked
    )
    update private.pet_art a set ticket=gen_random_uuid(),expires_at=clock_timestamp()+interval '15 minutes',
           attempts=a.attempts+1,due_at=clock_timestamp()+interval '20 minutes'
      from candidate c where a.user_id=c.user_id
      returning a.ticket,c.profiles;
    if found then
        update private.sticker_dispatch_config set pet_leases_left=pet_leases_left-1 where singleton;
    end if;
end $$;

create or replace function private.lease_origin_art()
returns table(ticket uuid,city text,country text,style text)
language plpgsql volatile security definer set search_path='' as $$
#variable_conflict use_column
begin
    perform from private.sticker_dispatch_config where singleton and origin_leases_left>0 for update;
    if not found then return; end if;
    return query
    with candidate as (
        select q.city,q.country from private.campus_origin_due q
        order by q.retry_at nulls first,q.country,q.city_key,q.city limit 1
    )
    insert into private.origin_art as a(style,country,city,ticket,leased_until,retry_at)
    select private.origin_art_style(),c.country,c.city,gen_random_uuid(),
           clock_timestamp()+interval '15 minutes',clock_timestamp()+interval '20 minutes'
      from candidate c
    on conflict (style,country,city_key) do update
       set ticket=excluded.ticket,leased_until=excluded.leased_until,attempts=a.attempts+1,
           retry_at=excluded.leased_until+interval '30 minutes'
     where a.attempts<3 and a.retry_at<=clock_timestamp()
    returning a.ticket,a.city,a.country,a.style;
    if found then
        update private.sticker_dispatch_config set origin_leases_left=origin_leases_left-1 where singleton;
    end if;
end $$;

-- Same 0549 token, expiration, freshness, availability cap and two booleans.
-- A scheduler poll and an empty worker do not consume a lease.
create or replace function public.written_sticker_dispatch(p_token text)
returns jsonb language plpgsql volatile security definer set search_path='' as $$
declare
    cfg private.sticker_dispatch_config;
    now_at timestamptz:=clock_timestamp();
    pet_ready boolean;
begin
    if p_token is null or octet_length(p_token)<>64 or p_token !~ '^[a-f0-9]{64}$'
    then raise exception 'Dispatch denied' using errcode='42501'; end if;
    update private.sticker_dispatch_config set last_tick=now_at
     where singleton and isfinite(enabled_until) and enabled_until>now_at
       and token_sha=sha256(convert_to(p_token,'UTF8'))
    returning * into cfg;
    if not found then raise exception 'Dispatch denied' using errcode='42501'; end if;
    pet_ready:=coalesce(isfinite(cfg.pet_checked_until) and cfg.pet_checked_until>now_at,false)
               and cfg.pet_leases_left>0;
    if pet_ready then
        insert into private.pet_art_service(until_at)
            values(least(now_at+interval '3 minutes',cfg.enabled_until,cfg.pet_checked_until))
        on conflict (id) do update set until_at=excluded.until_at;
    end if;
    return jsonb_build_object(
        'pet',pet_ready and exists(select from private.campus_pet_due),
        'origin',cfg.origin_leases_left>0 and exists(select from private.campus_origin_due));
end $$;
notify pgrst,'reload schema';
commit;
