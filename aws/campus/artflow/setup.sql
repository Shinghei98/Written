-- Minimal Supabase, storage and pre-0495 data model for a fresh temporary cluster.
create role pet_worker; create role origin_worker;
create role authenticated; create role service_role; create role anon;
create schema auth; create schema api; create schema private; create schema storage;
grant usage on schema api,auth to authenticated;
create function auth.uid() returns uuid language sql stable as $$select nullif(current_setting('request.jwt.claim.sub',true),'')::uuid$$;
create table auth.users(id uuid primary key, email text, deleted_at timestamptz, is_anonymous boolean default false, banned_until timestamptz);
create view public.users as select id from auth.users;
create table private.collaborators(user_id uuid);
create table public.source_connections(user_id uuid references auth.users(id) on delete cascade,source text,connected_at timestamptz not null default now(),last_distilled_at timestamptz,record_count int default 0,primary key(user_id,source));
create table public.distilled_records(user_id uuid,source text,data_type text,item_id text,name text,creator text,detail text,extra jsonb default '{}',collected_at timestamptz,removed_at timestamptz,removed_reason text,distilled_at timestamptz default now());
create view public.summary_distilled_records as select distinct on (user_id,source,data_type,item_id) * from public.distilled_records order by user_id,source,data_type,item_id,distilled_at desc;
create table public.x_replay_archive_pages(user_id uuid,run_id uuid,endpoint text,page_number int,item_count int,raw_body text);
create table public.x_replay_archives(user_id uuid,run_id uuid,report jsonb,captured_at timestamptz);
create table private.x_replay_config(id bool,enabled bool,compliance_url text);
create table storage.objects(id uuid primary key default gen_random_uuid(),bucket_id text,name text,owner_id text,version text,created_at timestamptz default now(),updated_at timestamptz default now(),metadata jsonb default '{"size":123}',unique(bucket_id,name));
create table private.personality_claim_reports(user_id uuid, import_id uuid,revision text,prediction_sha256 text,selection_version text);
create function private.personality_card_selection() returns text language sql as $$select 'written-cards-15'::text$$;
