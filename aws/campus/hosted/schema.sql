-- Apply only to the empty, approved written-replay project. No app schemas are altered.
do $$ begin
    if exists(select from auth.users) or exists(select from storage.objects)
       or to_regclass('private.personality_jobs') is not null
       or to_regnamespace('written_campus') is not null
       or exists(select from pg_roles where rolname='written_campus_runner') then
        raise exception 'Expected an empty replay target without existing staging objects';
    end if;
end $$;

create schema written_campus;
revoke all on schema written_campus from public, anon, authenticated, service_role;
create role written_campus_runner nologin noinherit nocreatedb nocreaterole connection limit 2;

create table written_campus.jobs (
    id uuid primary key default gen_random_uuid(),
    owner_id uuid not null,
    import_id uuid unique not null,
    records jsonb not null check (jsonb_typeof(records)='array' and jsonb_array_length(records)=2),
    issued_at timestamptz not null default clock_timestamp(),
    attempt integer not null default 0 check (attempt between 0 and 3),
    token uuid unique,
    expires timestamptz,
    finished timestamptz,
    digest text check (digest ~ '^[0-9a-f]{64}$'),
    claims jsonb, questions jsonb, review jsonb,
    city_png bytea, pet_png bytea,
    check ((token is null)=(expires is null)),
    check ((finished is null and num_nonnulls(digest,claims,questions,review,city_png,pet_png)=0) or
        (finished is not null and token is null and
         num_nonnulls(digest,claims,questions,review,city_png,pet_png)=6))
);
alter table written_campus.jobs enable row level security;
revoke all on written_campus.jobs from public,anon,authenticated,service_role,written_campus_runner;

create function written_campus.claim(p_id uuid)
returns table(owner_id uuid,import_id uuid,records jsonb,token uuid)
language sql security definer set search_path='' as $$
    update written_campus.jobs j
       set token=gen_random_uuid(), expires=clock_timestamp()+interval '5 minutes', attempt=j.attempt+1
     where j.id=p_id and j.finished is null and j.attempt<3 and
           j.issued_at>statement_timestamp()-interval '1 hour' and
           (j.expires is null or j.expires<=statement_timestamp())
     returning j.owner_id,j.import_id,j.records,j.token
$$;

create function written_campus.complete(p_id uuid,p_token uuid,p_digest text,p_claims jsonb,
    p_questions jsonb,p_review jsonb,p_city bytea,p_pet bytea) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    if num_nonnulls(p_id,p_token,p_digest,p_claims,p_questions,p_review,p_city,p_pet)<>8
       or p_digest !~ '^[0-9a-f]{64}$'
       or jsonb_typeof(p_claims)<>'array' or jsonb_typeof(p_questions)<>'array'
       or jsonb_typeof(p_review)<>'array' or jsonb_array_length(p_claims)<>1
       or jsonb_array_length(p_questions)<>1 or jsonb_array_length(p_review)<>1
       or (p_review->0->>'id') is null or (p_review->0->>'id') is distinct from (p_claims->0->>'id')
       or (p_review->0->>'label') is distinct from (p_claims->0->>'label')
       or (p_review->0) ?| array['model','revision','evidence']
       or octet_length(p_city) not between 128 and 2000000
       or octet_length(p_pet) not between 128 and 2000000
       or substring(p_city from 1 for 8)<>decode('89504e470d0a1a0a','hex')
       or substring(p_pet from 1 for 8)<>decode('89504e470d0a1a0a','hex')
       or substring(p_city from 17 for 8)<>decode('0000018000000240','hex')
       or substring(p_pet from 17 for 8)<>decode('0000020000000200','hex')
    then return false; end if;
    update written_campus.jobs j set finished=clock_timestamp(), digest=p_digest,
        claims=p_claims,questions=p_questions,review=p_review,city_png=p_city,pet_png=p_pet,
        token=null,expires=null
    where j.id=p_id and j.token=p_token and j.expires>clock_timestamp() and j.finished is null;
    return found;
end $$;

revoke all on all functions in schema written_campus from public,anon,authenticated,service_role;
grant usage on schema written_campus to written_campus_runner;
grant execute on function written_campus.claim(uuid),
    written_campus.complete(uuid,uuid,text,jsonb,jsonb,jsonb,bytea,bytea) to written_campus_runner;
