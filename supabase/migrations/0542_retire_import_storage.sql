-- One accepted reset owns one retired folder. Reconnecting immediately may
-- reuse every filename, including the marker and final manifest.
begin;
set local lock_timeout = '3s';

create table private.import_storage_generations (
    user_id uuid primary key references auth.users(id) on delete cascade,
    generation uuid not null
);
create table private.import_cleanup_jobs (
    id uuid primary key default gen_random_uuid(),
    user_id uuid not null,
    retired_root text not null unique,
    created_at timestamptz not null default now(),
    check (retired_root = user_id::text or
           retired_root ~ ('^' || user_id::text || '/[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$'))
);
revoke all on private.import_storage_generations, private.import_cleanup_jobs
    from public, anon, authenticated, service_role;

create function private.import_storage_root(p_owner uuid) returns text
language sql stable strict set search_path = '' as $$
    select p_owner::text || coalesce((
        select '/' || generation::text from private.import_storage_generations
         where user_id = p_owner
    ), '')
$$;
revoke all on function private.import_storage_root(uuid) from public, anon, authenticated, service_role;

create function api.import_storage_root(p_expected_owner uuid) returns text
language plpgsql stable security definer set search_path = '' as $$
begin
    if auth.uid() is null or auth.uid() is distinct from p_expected_owner then
        raise exception 'Wrong account for import' using errcode = '42501';
    end if;
    return private.import_storage_root(p_expected_owner);
end;
$$;
revoke all on function api.import_storage_root(uuid) from public, anon, authenticated, service_role;
grant execute on function api.import_storage_root(uuid) to authenticated;

-- Normalize only the active folder for existing evidence and revision readers.
-- The legacy flat layout remains active until that account's first reset.
create view private.current_import_objects as
select o.bucket_id, o.owner_id, o.version, o.created_at, o.updated_at, o.metadata,
       case when g.user_id is null then o.name
            else g.user_id::text || '/' || split_part(o.name,'/',3) end as name
  from storage.objects o
  left join private.import_storage_generations g on g.user_id::text = split_part(o.name,'/',1)
 where o.bucket_id in ('library-photos','raw-source-archives')
   and ((g.user_id is null and o.name ~ '^[^/]+/[^/]+$')
     or (g.generation::text = split_part(o.name,'/',2) and o.name ~ '^[^/]+/[^/]+/[^/]+$'));
revoke all on private.current_import_objects from public, anon, authenticated, service_role;

-- Shared locks allow concurrent uploads. A rotation takes the corresponding
-- exclusive lock, so a late retry cannot recreate files after cleanup.
create function private.can_write_import(object_name text) returns boolean
language plpgsql volatile security definer set search_path = pg_catalog as $$
declare
    me uuid := auth.uid();
begin
    if me is null or split_part(object_name,'/',1) <> me::text then return false; end if;
    perform pg_advisory_xact_lock_shared(hashtextextended('import:' || me::text, 0));
    return regexp_replace(object_name, '/[^/]+$', '') = private.import_storage_root(me)
       and object_name like '%/%' and object_name !~ '/[.]{1,2}$';
end;
$$;
revoke all on function private.can_write_import(text) from public, anon, authenticated, service_role;
grant execute on function private.can_write_import(text) to authenticated;

alter policy "raw archives writable by their owner" on storage.objects
    to authenticated with check (bucket_id = 'raw-source-archives' and private.can_write_import(name));
alter policy "raw archives replaceable by their owner" on storage.objects
    to authenticated using (bucket_id = 'raw-source-archives' and private.can_write_import(name))
    with check (bucket_id = 'raw-source-archives' and private.can_write_import(name));

create or replace function private.profile_test_upload_allowed(object_name text) returns boolean
language plpgsql volatile security definer set search_path = pg_catalog as $$
declare
    me uuid := auth.uid();
    folder text;
    filename text;
begin
    if not private.can_write_import(object_name) then return false; end if;
    if exists (select from private.collaborators where user_id=me) then return true; end if;
    if not private.profile_test_eligible(me) then return false; end if;
    folder := private.import_storage_root(me) || '/';
    filename := substr(object_name, length(folder)+1);
    return filename in ('recall-consent.json','internal-import.json')
        or (filename ~ '^(manifest(-[0-9a-f]{64})?[.]json|[0-9a-f]{32}[.]jpg)$'
            and exists (select from storage.objects where bucket_id='library-photos'
                and name in (folder || 'recall-consent.json',folder || 'internal-import.json')));
end;
$$;

-- Source summaries and health requests can also finish after their originating
-- task is cancelled. append_source_records writes its connection in the same
-- transaction. X has its own server-side invalidation fence.
create function private.check_import_write() returns trigger
language plpgsql security definer set search_path = pg_catalog as $$
declare
    headers jsonb := nullif(current_setting('request.headers',true),'')::jsonb;
begin
    if headers is null or auth.uid() is distinct from new.user_id then return new; end if;
    if tg_table_name='source_connections' then
        if new.source in ('user','twitter') then return new; end if;
    end if;
    perform pg_advisory_xact_lock_shared(hashtextextended('import:' || new.user_id::text, 0));
    if coalesce(headers->>'x-written-import-root',new.user_id::text)
       <> private.import_storage_root(new.user_id) then
        raise exception 'This import was disconnected' using errcode = 'PT409';
    end if;
    return new;
end;
$$;
revoke all on function private.check_import_write() from public, anon, authenticated, service_role;
create trigger check_import_write before insert or update on public.source_connections
    for each row execute function private.check_import_write();
create trigger check_import_write before insert or update on public.health_signals
    for each row execute function private.check_import_write();
create trigger check_import_write before insert or update on public.health_sports
    for each row execute function private.check_import_write();

-- Keep one public reset entry point. Reuse the complete transactional cleanup
-- from 0541 behind the generation check. The old root is the idempotency key.
alter function api.disconnect_all(uuid) set schema private;
revoke all on function private.disconnect_all(uuid) from public, anon, authenticated, service_role;
create function api.disconnect_all(p_expected_owner uuid, p_expected_root text) returns text
language plpgsql security definer set search_path = pg_catalog as $$
declare
    me uuid := auth.uid();
    old_root text;
begin
    if me is null or me is distinct from p_expected_owner then
        raise exception 'Wrong account for disconnect' using errcode = '42501';
    end if;
    perform pg_advisory_xact_lock(hashtextextended('import:' || me::text, 0));
    old_root := private.import_storage_root(me);
    -- A retry following a lost response returns the active root without
    -- repeating any deletes, even if the user reconnected in the meantime.
    if old_root is distinct from p_expected_root then return old_root; end if;

    perform private.disconnect_all(me);
    insert into private.import_storage_generations(user_id,generation)
    values (me,gen_random_uuid())
    on conflict (user_id) do update set generation = excluded.generation;
    insert into private.import_cleanup_jobs(user_id, retired_root) values (me, old_root);
    return private.import_storage_root(me);
end;
$$;
revoke all on function api.disconnect_all(uuid,text) from public, anon, authenticated, service_role;
grant execute on function api.disconnect_all(uuid,text) to authenticated;

-- Reuse the exact 0524 revision and enrollment rules against active objects.
create or replace function private.personality_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    with photo_scope as materialized (
        select 1 where exists (
            select from public.source_connections c where c.user_id = p_owner and c.source = 'photos'
        )
    ), published_index as materialized (
        select o.name, o.version from private.current_import_objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name = p_owner::text || '/manifest.json'
           and exists (
               select from private.current_import_objects p
                where p.bucket_id = 'library-photos'
                  and p.name like p_owner::text || '/manifest-%'
                  and p.name ~ ('^' || p_owner::text || '/manifest-[0-9a-f]{64}[.]json$')
                  and p.created_at <= o.updated_at
           )
    ), objects as (
        select name, version from published_index
        union all
        select o.name, o.version from private.current_import_objects o
         where o.bucket_id = 'library-photos' and o.name = p_owner::text || '/recall-consent.json'
        union all
        select o.name, o.version from private.current_import_objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name like p_owner::text || '/%'
           and o.name ~ ('^' || p_owner::text || '/[0-9a-f]{32}[.]jpg$')
    )
    select encode(sha256(convert_to(
        jsonb_build_array(
        (select jsonb_agg(to_jsonb(c) - 'user_id' order by c.source collate "C")
           from public.source_connections c
          where c.user_id = p_owner and c.source <> 'user'),
        (select jsonb_agg(jsonb_build_array(p.run_id, p.endpoint, p.page_number, p.item_count,
                    encode(sha256(convert_to(p.raw_body, 'UTF8')), 'hex'))
                    order by p.endpoint collate "C", p.page_number)
           from public.x_replay_archive_pages p
           join public.x_replay_archives a using (user_id, run_id)
           join public.source_connections c on c.user_id = a.user_id and c.source = 'twitter'
          where a.user_id = p_owner and a.report is not null and a.captured_at = c.last_distilled_at),
        -- Hash each prefix separately so no one JSON value needs to contain
        -- the full camera roll. Keep the original digest for flat manifests.
        case when exists (select from published_index) then (
            select jsonb_agg(jsonb_build_array(part, digest) order by part collate "C")
              from (
                  select left(split_part(o.name, '/', 2), 2) as part,
                         encode(sha256(convert_to(jsonb_agg(jsonb_build_array(o.name, o.version)
                             order by o.name collate "C")::text, 'UTF8')), 'hex') as digest
                    from objects o group by 1
              ) as prefixes
        ) else (
            select jsonb_agg(jsonb_build_array(o.name, o.version) order by o.name collate "C")
              from objects o
        ) end
    )::text, 'UTF8')), 'hex')
$$;

-- One snapshot for requests and reads. A missing or mismatched result is
-- an eligible input awaiting investigation, never a completion receipt.
create or replace function private.active_personality_input(p_owner uuid,p_import_id uuid)
returns table (input_revision text,fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select private.personality_revision(p_owner),r.extra->>'prediction_sha256'
      from public.summary_distilled_records d
      join public.source_connections c using (user_id,source)
      left join public.summary_distilled_records r
        on r.user_id=d.user_id and r.source=d.source and r.data_type='personality_result'
       and r.item_id='current' and r.removed_at is null and r.extra->>'import_id'=p_import_id::text
       and coalesce(r.extra->>'provider','chatgpt')=coalesce(d.extra->>'provider','chatgpt')
       and r.extra->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
     where private.profile_test_eligible(p_owner)
       and exists (select from private.current_import_objects where bucket_id='library-photos'
                   and name=p_owner::text||'/internal-import.json')
       and d.user_id=p_owner and d.source='chatgpt' and d.data_type='personality_v4' and d.item_id='current'
       and d.removed_at is null and d.extra->>'import_id'=p_import_id::text
       and p_import_id<>'00000000-0000-0000-0000-000000000000'
       and coalesce(d.extra->>'provider','chatgpt') in ('chatgpt','claude','gemini')
       and coalesce(d.extra->>'lifecycle_state','active')='active'
       and not exists (select from jsonb_each_text(d.extra) as f(k,v)
            where f.k in ('synthetic','is_synthetic','excluded','is_excluded','removed','revoked',
                          'deleted','removed_at','removed_by_user','revoked_at','excluded_at','deleted_at')
              and lower(trim(f.v)) not in ('0','','false','none'))
$$;
revoke all on function private.active_personality_input(uuid,uuid) from public,anon,authenticated;

create or replace function private.draft_processor_options(p_owner uuid)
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
       and not exists (select from private.current_import_objects where bucket_id='library-photos'
                       and name=p_owner::text || '/recall-consent.json')
     order by c.source
$$;
revoke all on function private.draft_processor_options(uuid) from public, anon, authenticated;

commit;
