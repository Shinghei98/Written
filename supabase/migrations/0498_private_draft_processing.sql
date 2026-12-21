-- Optional third-party processing for an individual private draft. A connection
-- or a build marker cannot authorize it. This migration grants nobody consent.
begin;
set local lock_timeout = '3s';

-- A server operator records the actual reviewed processor arrangement. Replace
-- the offer to change its terms; old decisions must not transfer to a new one.
create table private.draft_processor_offers (
    id uuid primary key default gen_random_uuid(),
    source text not null unique check (source in ('google_calendar','apple_calendar','youtube','twitter')),
    processor text not null check (processor = 'openai'),
    notice text not null check (notice = 'private-draft-2026-12-16'),
    review_reference text not null check (length(trim(review_reference)) > 0),
    retention_hours int not null check (retention_hours >= 0 and
        (source <> 'twitter' or retention_hours <= 23) and
        (source <> 'youtube' or retention_hours <= 720)),
    expires_at timestamptz not null,
    unique (id, source, retention_hours)
);
create table private.draft_processor_choices (
    user_id uuid not null,
    source text not null,
    connected_at timestamptz not null,
    offer_id uuid not null,
    retention_hours int not null,
    allowed boolean not null,
    decided_at timestamptz not null default now(),
    primary key (user_id, source),
    foreign key (user_id, source) references public.source_connections(user_id, source) on delete cascade,
    foreign key (offer_id, source, retention_hours)
        references private.draft_processor_offers(id, source, retention_hours) on delete cascade
);
alter table private.draft_processor_offers enable row level security;
alter table private.draft_processor_choices enable row level security;
revoke all on private.draft_processor_offers, private.draft_processor_choices from public, anon, authenticated;

create function private.draft_processor_options(p_owner uuid)
returns table (source text, offer_id uuid, connected_at timestamptz, retention_hours int,
               allowed boolean, decided_at timestamptz, expires_at timestamptz)
language sql stable security invoker set search_path = '' as $$
    select c.source, o.id, c.connected_at, o.retention_hours,
           d.allowed, d.decided_at, o.expires_at
      from public.source_connections c
      join private.draft_processor_offers o on o.source = c.source
      left join private.draft_processor_choices d
        on d.user_id = c.user_id and d.source = c.source and d.offer_id = o.id
        and d.connected_at = c.connected_at and d.retention_hours = o.retention_hours
     where c.user_id = p_owner and private.profile_test_eligible(p_owner)
       and o.expires_at > now() and o.processor = 'openai' and o.notice = 'private-draft-2026-12-16'
       and not exists (select from storage.objects where bucket_id='library-photos'
                       and name=p_owner::text || '/recall-consent.json')
     order by c.source
$$;
revoke all on function private.draft_processor_options(uuid) from public, anon, authenticated;

-- No owner argument can choose another account. The nonce, timestamp and
-- duration tie the tap to the exact offer and connection shown on the phone.
create function api.private_draft_options()
returns table (source text, offer_id uuid, connected_at timestamptz, retention_hours int,
               allowed boolean, decided_at timestamptz, expires_at timestamptz)
language sql stable security definer set search_path = '' as $$
    select * from private.draft_processor_options(auth.uid())
$$;
create function api.choose_private_draft(p_offer uuid, p_connected_at timestamptz,
        p_retention_hours int, p_notice text, p_allow boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    caller uuid := auth.uid();
begin
    if caller is null or p_allow is null or p_notice is distinct from 'private-draft-2026-12-16'
    then raise exception 'Unknown draft choice'; end if;
    insert into private.draft_processor_choices
        (user_id, source, offer_id, connected_at, retention_hours, allowed)
    select caller, o.source, o.offer_id, o.connected_at, o.retention_hours, p_allow
      from private.draft_processor_options(caller) o
     where o.offer_id = p_offer and o.connected_at = p_connected_at
       and o.retention_hours = p_retention_hours
    on conflict (user_id, source) do update set
        offer_id = excluded.offer_id, connected_at = excluded.connected_at,
        retention_hours = excluded.retention_hours, allowed = excluded.allowed,
        decided_at = clock_timestamp();
    if not found then raise exception 'Draft option unavailable'; end if;
    return true;
end;
$$;
revoke all on function api.private_draft_options() from public, anon;
revoke all on function api.choose_private_draft(uuid,timestamptz,int,text,boolean) from public, anon;
grant execute on function api.private_draft_options() to authenticated;
grant execute on function api.choose_private_draft(uuid,timestamptz,int,text,boolean) to authenticated;
notify pgrst, 'reload schema';
commit;
