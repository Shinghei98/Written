-- Publish immutable, content-addressed pages before replacing manifest.json.
-- The bucket's per-object size and MIME limits, owner checks and enrollment
-- requirements stay in force for each page.
begin;
set local lock_timeout = '3s';

create or replace function private.profile_test_upload_allowed(object_name text) returns boolean
language sql stable security definer set search_path = '' as $$
    select auth.uid() is not null and split_part(object_name, '/', 1) = auth.uid()::text
       and (exists (select 1 from private.collaborators c where c.user_id = auth.uid())
         or (private.profile_test_eligible(auth.uid()) and (
             object_name in (auth.uid()::text || '/recall-consent.json',
                             auth.uid()::text || '/internal-import.json')
             or (object_name ~ '^[0-9a-f-]+/(manifest(-[0-9a-f]{64})?[.]json|[0-9a-f]{32}[.]jpg)$' and exists (
                 select 1 from storage.objects o where o.bucket_id = 'library-photos'
                   and o.name in (auth.uid()::text || '/recall-consent.json',
                                  auth.uid()::text || '/internal-import.json'))))));
$$;
revoke all on function private.profile_test_upload_allowed(text) from public, anon;
grant execute on function private.profile_test_upload_allowed(text) to authenticated;

-- A published paged index changes the job even if only the ordering, locations
-- or membership changed. Its writer skips timestamp-only refreshes. Pages
-- still being staged cannot change a preceding flat snapshot. Page versions
-- are checked separately by the worker against the selected content hashes.
create function private.personality_input_revision(p_owner uuid, with_photos boolean) returns text
language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    with photo_scope as materialized (
        select 1 where with_photos and exists (
            select from public.source_connections c where c.user_id = p_owner and c.source = 'photos'
        )
    ), published_index as materialized (
        select o.name, o.version from storage.objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name = p_owner::text || '/manifest.json'
           and exists (
               select from storage.objects p
                where p.bucket_id = 'library-photos'
                  and p.name like p_owner::text || '/manifest-%'
                  and p.name ~ ('^' || p_owner::text || '/manifest-[0-9a-f]{64}[.]json$')
                  and p.created_at <= o.updated_at
           )
    ), objects as (
        select name, version from published_index
        union all
        select o.name, o.version from storage.objects o
         where o.bucket_id = 'library-photos' and o.name = p_owner::text || '/recall-consent.json'
        union all
        select o.name, o.version from storage.objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name like p_owner::text || '/%'
           and o.name ~ ('^' || p_owner::text || '/[0-9a-f]{32}[.]jpg$')
    )
    select encode(sha256(convert_to(
        (case when with_photos then '' else 'nonphoto-preview-v1:' end) || jsonb_build_array(
        (select jsonb_agg(to_jsonb(c) - 'user_id' order by c.source collate "C")
           from public.source_connections c
          where c.user_id = p_owner and c.source <> 'user' and (with_photos or c.source <> 'photos')),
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
revoke all on function private.personality_input_revision(uuid,boolean) from public, anon, authenticated;

-- Keep the original hash format for full, flat imports. Domain separate the
-- early route even for participants who have never connected Photos.
create or replace function private.personality_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' as $$
    select private.personality_input_revision(p_owner, true)
$$;
revoke all on function private.personality_revision(uuid) from public, anon, authenticated;

create function private.personality_preview_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' as $$
    select private.personality_input_revision(p_owner, false)
$$;
revoke all on function private.personality_preview_revision(uuid) from public, anon, authenticated;

commit;
