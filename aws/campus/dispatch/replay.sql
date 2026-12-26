-- Prefix to replay.py. Test users are real GoTrue accounts with synthetic records.
-- The legacy project keeps its own public and private application tables.
do $$ begin
 if to_regclass('written_campus.sticker_jobs') is null or to_regnamespace('written_phone') is not null
    or to_regclass('private.personality_jobs') is not null
    or exists(select from auth.users) or exists(select from storage.objects)
    or exists(select from storage.buckets where id='raw-source-archives')
    or exists(select from pg_proc where pronamespace='public'::regnamespace and
      (proname like 'written_test_%' or proname in ('written_sticker_dispatch','pet_archive_path')))
 then raise exception 'Expected empty written-replay project'; end if;
end $$;
set local lock_timeout='4s';
create schema written_phone;
revoke all on schema written_phone from public,anon,authenticated,service_role;
create role written_phone_pet nologin noinherit nocreatedb nocreaterole connection limit 3;
create role written_phone_origin nologin noinherit nocreatedb nocreaterole connection limit 3;
create table written_phone.participants(user_id uuid primary key references auth.users on delete cascade);
create table written_phone.source_connections(user_id uuid references written_phone.participants on delete cascade,
    source text,primary key(user_id,source));
create table written_phone.summary_distilled_records(
    user_id uuid references written_phone.participants on delete cascade,source text,data_type text,
    item_id text,name text,creator text,detail text,extra jsonb,removed_at timestamptz);
create table written_phone.personality_claim_reports(
    user_id uuid primary key references written_phone.participants on delete cascade,
    import_id uuid unique,revision text,prediction_sha256 text,selection_version text,source text,
    origin_city text,origin_country text);
create table written_phone.review_receipts(user_id uuid primary key references written_phone.participants on delete cascade,
    import_id uuid,input_revision text,fingerprint text);
create function written_phone.personality_review_scope(uuid,uuid)
returns table(input_revision text,fingerprint text) language sql stable set search_path='' as $$
 select input_revision,fingerprint from written_phone.review_receipts where user_id=$1 and import_id=$2
$$;
create function written_phone.personality_card_selection() returns text language sql immutable set search_path='' as $$
 select 'synthetic-v1'::text
$$;
create function written_phone.import_storage_root(uuid) returns text language sql immutable set search_path='' as $$
 select $1::text
$$;
create function public.written_test_import_storage_root(p_expected_owner uuid)
returns text language sql stable security definer set search_path='' as $$
 select written_phone.import_storage_root(auth.uid()) where p_expected_owner=auth.uid()
  and exists(select from written_phone.participants where user_id=auth.uid())
$$;
revoke all on function public.written_test_import_storage_root(uuid) from public,anon,authenticated,service_role;
grant execute on function public.written_test_import_storage_root(uuid) to authenticated;

insert into storage.buckets(id,name,public,file_size_limit)
values('raw-source-archives','raw-source-archives',false,5242880);
create policy written_replay_put on storage.objects for insert to authenticated with check(
    bucket_id='raw-source-archives' and owner_id=(select auth.uid())::text
    and split_part(name,'/',1)=(select public.written_test_import_storage_root(auth.uid()))
    and split_part(name,'/',2) ~ '^chewy_orders__[A-F0-9-]{36}__(page-[1-9][0-9]*|manifest)[.]json[.]gz$'
    and array_length(string_to_array(name,'/'),1)=2);
create policy written_replay_upsert on storage.objects for update to authenticated using(
    bucket_id='raw-source-archives' and owner_id=(select auth.uid())::text
    and split_part(name,'/',1)=(select public.written_test_import_storage_root(auth.uid())))
    with check(bucket_id='raw-source-archives' and owner_id=(select auth.uid())::text
    and split_part(name,'/',1)=(select public.written_test_import_storage_root(auth.uid()))
    and split_part(name,'/',2) ~ '^chewy_orders__[A-F0-9-]{36}__(page-[1-9][0-9]*|manifest)[.]json[.]gz$'
    and array_length(string_to_array(name,'/'),1)=2);
create policy written_replay_read on storage.objects for select to authenticated using(
    bucket_id='raw-source-archives' and owner_id=(select auth.uid())::text
    and split_part(name,'/',1)=(select public.written_test_import_storage_root(auth.uid())));
create policy written_replay_remove on storage.objects for delete to authenticated using(
    bucket_id='raw-source-archives' and owner_id=(select auth.uid())::text
    and split_part(name,'/',1)=(select public.written_test_import_storage_root(auth.uid())));
-- One synthetic receipt for comparing the actual App and AWS digests.
create table written_phone.receipt(singleton boolean primary key default true check(singleton),
    attempted_at timestamptz not null default clock_timestamp(),preview bytea);
create function written_phone.receipt_only() returns trigger language plpgsql set search_path='' as $$
begin
    if new.attempts>old.attempts then insert into written_phone.receipt default values; end if;
    if new.outcome='portrait' and new.png is not null then update written_phone.receipt set preview=new.png; end if;
    return new;
end;
$$;
do $$ declare t text; begin
    foreach t in array array['participants','source_connections','summary_distilled_records',
        'personality_claim_reports','review_receipts','receipt'] loop
        execute format('alter table written_phone.%I enable row level security',t);
    end loop;
end $$;
revoke all on all tables in schema written_phone from public,anon,authenticated,service_role;
revoke all on all functions in schema written_phone from public,anon,authenticated,service_role;
