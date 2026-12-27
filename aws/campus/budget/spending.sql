-- One-time overlay after admission.sql and pilot_art.sql, only while closed.
-- No rates, limits, keys, grants, routes or schedules are supplied here.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_routes, private.campus_profile_runs, private.campus_profile_dispatch,
           private.campus_profile_budget, private.sticker_dispatch_config, private.pet_art,
           private.origin_art in share row exclusive mode;
do $$ begin
    if exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_runs)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.sticker_dispatch_config)
       or exists(select from private.pet_art where expires_at>clock_timestamp())
       or exists(select from private.origin_art where leased_until>clock_timestamp())
    then raise exception 'Drain campus processing before installing spend controls'; end if;
end $$;

-- Integer millionths of a US dollar. Each UTC month must be approved separately.
create table private.campus_spend_month (
    month_start date primary key check(isfinite(month_start) and extract(day from month_start)=1),
    enabled boolean not null default false,
    ceiling bigint not null default 0 check(ceiling>=0),
    per_student bigint not null default 0 check(per_student between 0 and ceiling),
    approval uuid,
    serial bigint not null default 0,
    check(not enabled or (per_student>0 and approval is not null))
);
create table private.campus_spend_lane (
    month_start date references private.campus_spend_month,
    lane text check(lane in ('profile','origin','pet')),
    primary key(month_start,lane),
    enabled boolean not null default false,
    ceiling bigint not null default 0 check(ceiling>=0),
    -- Profile = maximum charge for ANY single allowed send. Artwork = maximum
    -- cost of the ENTIRE lease, including discovery, search and all reviews.
    unit_max bigint not null default 0 check(unit_max between 0 and ceiling),
    max_units integer not null default 0 check(max_units>=0),
    student_units integer not null default 0 check(student_units between 0 and max_units),
    review uuid,
    check(not enabled or (unit_max>0 and student_units>0 and review is not null))
);
create table private.campus_spend_ledger (
    id uuid primary key default gen_random_uuid(),
    month_start date not null,
    lane text not null,
    foreign key(month_start,lane) references private.campus_spend_lane,
    approval uuid not null, review uuid not null,
    student bytea not null, subject bytea not null, attempt bytea not null,
    unique(lane,attempt),
    check(octet_length(student)=32 and octet_length(subject)=32 and octet_length(attempt)=32),
    booked_at timestamptz not null default clock_timestamp(),
    units integer not null check(units between 1 and 402 and (lane='profile' or units=1)),
    reserved bigint not null check(reserved>0),
    -- No provider receipt yet, even after failure or expiry, means fully held.
    actual bigint check(actual>=0),
    evidence uuid unique,
    settled_at timestamptz,
    check((actual is null)=(evidence is null) and (actual is null)=(settled_at is null))
);
create unique index campus_spend_unresolved on private.campus_spend_ledger(lane,subject)
    where actual is null;
create index campus_spend_period on private.campus_spend_ledger(month_start,lane);
alter table private.campus_spend_month enable row level security;
alter table private.campus_spend_lane enable row level security;
alter table private.campus_spend_ledger enable row level security;
revoke all on private.campus_spend_month,private.campus_spend_lane,private.campus_spend_ledger
    from public,anon,authenticated,service_role;

create function private.spend_month() returns date language sql volatile set search_path='' as $$
    select date_trunc('month',clock_timestamp() at time zone 'UTC')::date
$$;
create function private.spend_city(p_style text,p_country text,p_key text) returns bytea
language sql immutable strict set search_path='' as $$
    select sha256(convert_to(jsonb_build_array(p_style,p_country,p_key)::text,'UTF8'))
$$;

-- The read-side quote can suppress futile worker launches. It cannot authorize
-- a debit. Reserve repeats it after serializing with all lanes and settlements.
create function private.spend_quote(p_month date,p_lane text,p_owner uuid,p_subject bytea,p_units integer)
returns bigint language sql stable strict set search_path='' as $$
    select cost.amount::bigint
      from private.campus_spend_month m join private.campus_spend_lane l using(month_start)
      cross join lateral (select l.unit_max::numeric*p_units as amount) cost
      cross join lateral (
        select coalesce(sum(coalesce(actual,reserved)),0) as total,
               coalesce(sum(coalesce(actual,reserved)) filter(where lane=p_lane),0) as lane_total,
               coalesce(sum(coalesce(actual,reserved)) filter(where student=sha256(uuid_send(p_owner))),0) as owner_total,
               coalesce(sum(units) filter(where lane=p_lane),0) as lane_units,
               coalesce(sum(units) filter(where lane=p_lane and student=sha256(uuid_send(p_owner))),0) as owner_units
          from private.campus_spend_ledger where month_start=p_month
      ) used
     where m.month_start=p_month and l.lane=p_lane and m.enabled and l.enabled
       and p_units between 1 and case when p_lane='profile' then 402 else 1 end
       and used.total+cost.amount<=m.ceiling and used.lane_total+cost.amount<=l.ceiling
       and used.owner_total+cost.amount<=m.per_student
       and used.lane_units+p_units<=l.max_units and used.owner_units+p_units<=l.student_units
       and (p_lane='profile' or (used.total+cost.amount)*100<=m.ceiling::numeric*85)
       and not exists(select from private.campus_spend_ledger
                       where lane=p_lane and subject=p_subject and actual is null)
$$;
create function private.spend_reserve(p_lane text,p_owner uuid,p_subject bytea,p_attempt bytea,p_units integer)
returns void language plpgsql set search_path='' as $$
declare
    period date:=private.spend_month();
    amount bigint;
begin
    -- Updating (rather than just reading FOR UPDATE) also fences stale snapshots
    -- under REPEATABLE READ. A losing transaction cannot reuse the final balance.
    update private.campus_spend_month set serial=serial+1 where month_start=period and enabled;
    if not found then raise sqlstate 'P0550'; end if;
    perform from private.campus_spend_lane where month_start=period and lane=p_lane and enabled for share;
    if not found then raise sqlstate 'P0550'; end if;
    amount:=private.spend_quote(period,p_lane,p_owner,p_subject,p_units);
    if amount is null or period<>private.spend_month() then raise sqlstate 'P0550'; end if;
    insert into private.campus_spend_ledger(month_start,lane,approval,review,student,subject,attempt,units,reserved)
        select period,p_lane,m.approval,l.review,sha256(uuid_send(p_owner)),p_subject,p_attempt,p_units,amount
          from private.campus_spend_month m join private.campus_spend_lane l using(month_start)
         where m.month_start=period and l.lane=p_lane;
    if not found then raise sqlstate 'P0550'; end if;
end $$;

-- At exactly the ceiling only previously reserved work can proceed. Changing
-- either approval or a unit price, pausing a lane or rolling into a new month
-- invalidates outstanding send rights without losing their booked exposure.
create function private.spend_current(p_lane text,p_attempt bytea) returns boolean
language sql stable set search_path='' as $$
    select exists(
        select from private.campus_spend_ledger b
          join private.campus_spend_month m using(month_start)
          join private.campus_spend_lane l using(month_start,lane)
         where b.lane=p_lane and b.attempt=p_attempt and b.actual is null
           and b.month_start=private.spend_month() and m.enabled and l.enabled
           and b.approval=m.approval and b.review=l.review and b.reserved=l.unit_max::numeric*b.units
           and (select sum(coalesce(actual,reserved))<=m.ceiling
                   and sum(coalesce(actual,reserved)) filter(where student=b.student)<=m.per_student
                   and sum(coalesce(actual,reserved)) filter(where lane=p_lane)<=l.ceiling
                   and sum(units) filter(where lane=p_lane)<=l.max_units
                   and sum(units) filter(where lane=p_lane and student=b.student)<=l.student_units
                from private.campus_spend_ledger where month_start=b.month_start)
    )
$$;

create function private.spend_profile() returns trigger language plpgsql security definer set search_path='' as $$
declare
    request bytea:=sha256(uuid_send(new.user_id)||uuid_send(new.import_id));
begin
    if tg_op='INSERT' then
        if new.pipeline<>'campus-us-sol61' or new.state<>'queued' or new.calls<>0 or new.call_limit<2
        then raise sqlstate 'P0550'; end if;
        perform private.spend_reserve('profile',new.user_id,request,request,new.call_limit);
    elsif new.calls>old.calls and not private.spend_current('profile',request) then
        raise exception 'paid-profile-paused';
    end if;
    return null;
end $$;
create trigger spend_profile after insert or update of calls on private.campus_profile_runs
    for each row execute function private.spend_profile();

-- A shared edition needs only one sponsor. Select one current eligible requester
-- with headroom deterministically. Never read a sponsor from client input.
create function private.spend_sponsor(p_style text,p_country text,p_key text) returns uuid
language sql stable set search_path='' as $$
    select r.user_id from private.campus_sticker_reports r
     where r.origin_country=p_country and lower(normalize(r.origin_city,NFC))=p_key
       and private.spend_quote(private.spend_month(),'origin',r.user_id,
                               private.spend_city(p_style,p_country,p_key),1) is not null
     order by r.user_id limit 1
$$;
create function private.spend_art() returns trigger language plpgsql security definer set search_path='' as $$
begin
    if tg_op='UPDATE' and new.ticket is not distinct from old.ticket then return null; end if;
    if tg_table_name='origin_art' then
        perform private.spend_reserve('origin',private.spend_sponsor(new.style,new.country,new.city_key),
                    private.spend_city(new.style,new.country,new.city_key),sha256(uuid_send(new.ticket)),1);
    else
        perform private.spend_reserve('pet',new.user_id,sha256(convert_to(new.scope,'UTF8')),
                                       sha256(uuid_send(new.ticket)),1);
    end if;
    return null;
end $$;
create trigger spend_pet after insert or update of ticket on private.pet_art
    for each row when (new.ticket is not null) execute function private.spend_art();
create trigger spend_origin after insert or update of ticket on private.origin_art
    for each row when (new.ticket is not null) execute function private.spend_art();

-- Retain the closed pilot gate, consent scope, and demand checks in pilot_art.sql.
-- Filter before choosing a candidate so a held retry cannot starve other jobs.
create or replace view private.campus_origin_due with (security_invoker=true) as
    select q.city,q.country,q.city_key,a.retry_at from private.requested_origin_art q
    left join private.origin_art a
      on (a.style,a.country,a.city_key)=(private.origin_art_style(),q.country,q.city_key)
    where (a.style is null or (a.attempts<3 and a.retry_at<=clock_timestamp()))
      and private.spend_sponsor(private.origin_art_style(),q.country,q.city_key) is not null;
create or replace view private.campus_pet_due with (security_invoker=true) as
    select a.user_id,a.import_id,a.scope,a.due_at,i.profiles
      from private.pet_art a
      join private.campus_sticker_reports r using(user_id,import_id)
      cross join lateral private.pet_art_input(a.user_id,a.import_id) i
     where a.outcome is null and a.attempts<3 and a.due_at<=clock_timestamp()
       and a.scope=i.scope and private.campus_sticker_open('pet')
       and private.spend_quote(private.spend_month(),'pet',a.user_id,sha256(convert_to(a.scope,'UTF8')),1) is not null;
create or replace function private.origin_ticket_current(p_ticket uuid)
returns boolean language sql stable security definer set search_path='' as $$
    select private.spend_current('origin',sha256(uuid_send(p_ticket))) and exists(
        select from private.origin_art a
          join private.requested_origin_art r on (r.country,r.city_key)=(a.country,a.city_key)
         where a.ticket=p_ticket and a.leased_until>clock_timestamp() and a.style=private.origin_art_style())
$$;
create or replace function private.pet_ticket_current(p_ticket uuid)
returns boolean language sql stable security definer set search_path='' as $$
    select private.spend_current('pet',sha256(uuid_send(p_ticket))) and private.campus_sticker_open('pet')
      and exists(select from private.pet_art a
          join private.campus_sticker_reports r using(user_id,import_id)
          cross join lateral private.pet_art_input(a.user_id,a.import_id) i
         where a.ticket=p_ticket and a.expires_at>clock_timestamp() and a.scope=i.scope)
$$;

-- Do not offer a new painting when no reservation is possible. The order of
-- requests never guarantees the balance. Revalidate atomically on the lease.
create or replace function api.pet_sticker(p_import_id uuid,p_action text default 'status',p_scope text default null)
returns table(payload jsonb) language plpgsql volatile security definer set search_path='' as $$
declare available boolean;
begin
    if p_action='remove' then
        return query select * from private.pet_sticker(p_import_id,p_action,p_scope);
        return;
    end if;
    available:=private.campus_sticker_open('pet')
        and exists(select from private.sticker_dispatch_config where pet_leases_left>0)
        and exists(select from private.pet_art_input(auth.uid(),p_import_id) i
             where private.spend_quote(private.spend_month(),'pet',auth.uid(),sha256(convert_to(i.scope,'UTF8')),1)
                   is not null)
        and exists(select from private.campus_sticker_reports r
                    where (r.user_id,r.import_id)=(auth.uid(),p_import_id));
    -- Outside the gate only pre-existing status and owner removal survive.
    return query select q.payload from private.pet_sticker(p_import_id,
        case when not available and p_action='request_v1' then 'status' else p_action end,p_scope) q
        where available or (q.payload->>'state'<>'available'
            and (p_action<>'request_v1' or q.payload->>'scope'=p_scope));
end $$;

-- Operator-only reconciliation. Do not release a hold for timeout, deletion or
-- expiry alone. Evidence is the ID of the verified charge report for this job.
create function private.spend_settle(p_id uuid,p_actual bigint,p_evidence uuid)
returns boolean language plpgsql set search_path='' as $$
declare
    b private.campus_spend_ledger;
begin
    select * into strict b from private.campus_spend_ledger where id=p_id for update;
    if p_actual is null or p_actual<0 or p_evidence is null then raise exception 'invalid settlement'; end if;
    if b.actual is not null then
        if (b.actual,b.evidence)=(p_actual,p_evidence) then return false; end if;
        raise exception 'settlement conflict';
    end if;
    if (b.lane='profile' and exists(select from private.campus_profile_runs
          where sha256(uuid_send(user_id)||uuid_send(import_id))=b.attempt
            and state in ('queued','running') and authorized_until>clock_timestamp()))
       or (b.lane='pet' and exists(select from private.pet_art
            where sha256(uuid_send(ticket))=b.attempt and expires_at>clock_timestamp()))
       or (b.lane='origin' and exists(select from private.origin_art
            where sha256(uuid_send(ticket))=b.attempt and leased_until>clock_timestamp()))
    then raise exception 'attempt still active'; end if;
    -- An underestimated rate is an incident. Preserve actual cost, stop every lane.
    update private.campus_spend_month set serial=serial+1,enabled=enabled and p_actual<=b.reserved
     where month_start=b.month_start;
    update private.campus_spend_ledger set actual=p_actual,evidence=p_evidence,settled_at=clock_timestamp()
     where id=p_id;
    return true;
end $$;
revoke all on function private.spend_month(),private.spend_city(text,text,text),
    private.spend_quote(date,text,uuid,bytea,integer),private.spend_reserve(text,uuid,bytea,bytea,integer),
    private.spend_current(text,bytea),private.spend_profile(),private.spend_sponsor(text,text,text),
    private.spend_art(),private.spend_settle(uuid,bigint,uuid)
    from public,anon,authenticated,service_role;
commit;
