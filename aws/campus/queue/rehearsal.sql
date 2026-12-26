-- Standalone fixture for rehearse.mjs. Never apply as a Supabase migration.
-- Only integer fixture numbers and generated receipts, no profile or image data.
begin;
do $$
begin
    if current_setting('written.synthetic_rehearsal', true) is distinct from 'in-memory'
       or exists (select from pg_namespace where nspname not in
                   ('pg_catalog', 'information_schema', 'pg_toast', 'public'))
       or exists (select from pg_class where relnamespace = 'public'::regnamespace) then
        raise exception 'Expected an empty synthetic database';
    end if;
end $$;

create schema rehearsal;
create role fixture_inference nologin;
create role fixture_pet nologin;
create role fixture_origin nologin;

-- A fixture number represents an owner for inference or pets, and a shared
-- place for Origin. A changed snapshot or style gets a fresh revision.
create table rehearsal.jobs (
    queue name not null check (queue in ('fixture_inference', 'fixture_pet', 'fixture_origin')),
    fixture smallint not null check (fixture between 1 and 1000),
    revision integer not null check (revision > 0),
    primary key (queue, fixture),
    attempt smallint not null default 0 check (attempt between 0 and 3),
    due_at timestamptz not null default clock_timestamp(),
    ticket uuid unique,
    expires_at timestamptz,
    receipt uuid unique,
    withdrawn boolean not null default false,
    check ((ticket is null) = (expires_at is null)),
    check (receipt is null or (ticket is null and not withdrawn)),
    check (not withdrawn or ticket is null)
);
create index dispatch on rehearsal.jobs (queue, due_at)
    where not withdrawn and receipt is null and attempt < 3;

-- Only the fixture owner can replace inputs. The monotonic revision keeps
-- an old request from resurrecting a withdrawn or superseded job.
create function rehearsal.request(p_queue name, p_fixture smallint, p_revision integer)
returns void language sql set search_path = '' as $$
    insert into rehearsal.jobs as j (queue, fixture, revision) values (p_queue, p_fixture, p_revision)
    on conflict (queue, fixture) do update
       set revision = excluded.revision, due_at = excluded.due_at, attempt = 0,
           ticket = null, expires_at = null, receipt = null, withdrawn = false
     where j.revision < excluded.revision
$$;

-- Only the three SET LOCAL ROLE identities in the test can claim work.
-- The runner commits each lease before doing any synthetic work.
create function rehearsal.claim()
returns table (fixture smallint, revision integer, attempt smallint, ticket uuid)
language sql security definer set search_path = '' as $$
    with next_job as (
        select j.* from rehearsal.jobs j
        where j.queue = current_setting('role')::name and not j.withdrawn
          and j.receipt is null and j.attempt < 3 and j.due_at <= statement_timestamp()
          and (j.ticket is null or j.expires_at <= statement_timestamp())
        order by j.due_at, j.fixture, j.revision limit 1 for update skip locked
    )
    update rehearsal.jobs j
       set ticket = gen_random_uuid(), attempt = j.attempt + 1,
           expires_at = clock_timestamp() + interval '120 seconds'
      from next_job n
     where (j.queue,j.fixture,j.revision) = (n.queue,n.fixture,n.revision)
    returning j.fixture,j.revision,j.attempt,j.ticket
$$;

-- A stalled worker cannot revive its own lease. Only one holder can publish.
create function rehearsal.respond(p_ticket uuid, p_action text)
returns boolean language plpgsql security definer set search_path = '' as $$
begin
    update rehearsal.jobs j set
        ticket = case when p_action = 'renew' then j.ticket end,
        expires_at = case when p_action = 'renew' then clock_timestamp() + interval '120 seconds' end,
        due_at = case when p_action = 'retry' then clock_timestamp() + interval '5 minutes' else j.due_at end,
        receipt = case when p_action = 'publish' then gen_random_uuid() end
    where j.queue = current_setting('role')::name and j.ticket = p_ticket
      and j.expires_at > clock_timestamp() and not j.withdrawn and j.receipt is null
      and p_action in ('renew', 'retry', 'publish');
    return found;
end $$;

revoke all on all functions in schema rehearsal from public;
grant usage on schema rehearsal to fixture_inference, fixture_pet, fixture_origin;
grant execute on function rehearsal.claim(), rehearsal.respond(uuid,text)
    to fixture_inference, fixture_pet, fixture_origin;
commit;
