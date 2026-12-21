-- Open self-enrollment for private profile evaluation. This never changes
-- private.collaborators, which is also used for separate training backups.
begin;

-- Turn open enrollment off by changing open_enrollment to false in a
-- subsequent migration. Existing training collaborators retain legacy access.
create function private.profile_test_eligible(p_owner uuid) returns boolean
language sql stable security invoker set search_path = '' as $$
    with settings(open_enrollment) as (values (true))
    select exists (
        select 1 from auth.users a join public.users u on u.id = a.id
        cross join settings
        where a.id = p_owner and a.deleted_at is null
          and not coalesce(a.is_anonymous, false)
          and (a.banned_until is null or a.banned_until <= now())
          and coalesce(a.email, '') not ilike '%@synthetic.written.invalid'
          and (settings.open_enrollment or exists (
              select 1 from private.collaborators c where c.user_id = p_owner))
    );
$$;
revoke all on function private.profile_test_eligible(uuid) from public, anon, authenticated;

-- Older clients interpret a true response as permission to start copying
-- pictures. Build 75 instead asks before copying. The version is a client
-- compatibility check only. It conveys no right to read another user's data.
create or replace function api.am_collaborator() returns boolean
language sql stable security definer set search_path = '' as $$
    select exists (select 1 from private.collaborators c where c.user_id = auth.uid())
        or (coalesce(nullif(current_setting('request.headers',true),'')::jsonb ->> 'user-agent','')
              ~ '^Written/75( |$)' and private.profile_test_eligible(auth.uid()));
$$;
revoke all on function api.am_collaborator() from public, anon;
grant execute on function api.am_collaborator() to authenticated;

-- Storage forwards different request headers. Require the owner's enrollment
-- object before accepting any new participant's image or manifest. Presence
-- is not authorization to run Sol. The app and exporter check the contents.
create function private.profile_test_upload_allowed(object_name text) returns boolean
language sql stable security definer set search_path = '' as $$
    select auth.uid() is not null and split_part(object_name, '/', 1) = auth.uid()::text
       and (exists (select 1 from private.collaborators c where c.user_id = auth.uid())
         or (private.profile_test_eligible(auth.uid()) and (
             object_name = auth.uid()::text || '/recall-consent.json'
             or (object_name ~ '^[0-9a-f-]+/(manifest\.json|[0-9a-f]{32}\.jpg)$' and exists (
                 select 1 from storage.objects o where o.bucket_id = 'library-photos'
                   and o.name = auth.uid()::text || '/recall-consent.json')))));
$$;
revoke all on function private.profile_test_upload_allowed(text) from public, anon;
grant execute on function private.profile_test_upload_allowed(text) to authenticated;

alter policy "library photos writable by collaborators, in their own folder" on storage.objects
    to authenticated with check (bucket_id = 'library-photos'
      and auth.uid()::text = (storage.foldername(name))[1]
      and private.profile_test_upload_allowed(name));
alter policy "library photos replaceable by collaborators, in their own folder" on storage.objects
    to authenticated using (bucket_id = 'library-photos'
      and auth.uid()::text = (storage.foldername(name))[1]
      and private.profile_test_upload_allowed(name))
    with check (bucket_id = 'library-photos'
      and auth.uid()::text = (storage.foldername(name))[1]
      and private.profile_test_upload_allowed(name));

commit;
