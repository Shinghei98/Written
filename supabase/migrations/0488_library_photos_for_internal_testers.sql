-- 0488 — Apple Photos library copies, for internal testers only.
--
-- The owner's decision, 2026-11-28 ("allow library photos to be uploaded",
-- option B: kept for team analysis): during the internal testing stage, a
-- downscaled copy of each of a tester's most recent photos is kept in a
-- private bucket, so the team can analyse the photographs themselves rather
-- than only the on-device labels. The privacy policy, the permission prompt
-- and the privacy manifest move in the same commit, because all three used to
-- promise that a photo is deleted the moment analysis finishes.
--
-- **Who may write: collaborators, and nobody else.** `private.collaborators`
-- (0041) is what separates the development team from users, and it lives in a
-- schema nothing is granted on — so the storage policy cannot read it as the
-- caller. `api.am_collaborator()` is `security definer` and answers one
-- question about the caller only: is *this* account a collaborator. A real
-- user's library can therefore never land here, whatever the app does.
--
-- **Who may read: the owning account, and the service role.** The team reads
-- through the service role; no signed-in user can list or open another's
-- folder.
--
-- **Not yet: deletion.** Disconnect, Disconnect all and account deletion do not
-- remove these objects (owner, 2026-11-28: "ignore the delete part for now,
-- this is for internal testing"). That is owed before this bucket could ever
-- hold a non-collaborator's photograph — tracked in docs/NEXT-STEPS.md.

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
    'library-photos',
    'library-photos',
    false,
    -- 5 MB: copies are re-encoded at 1024 px before upload; this is the backstop.
    5242880,
    array['image/jpeg', 'application/json']
)
on conflict (id) do nothing;

create or replace function api.am_collaborator()
returns boolean
language sql
stable
security definer
set search_path = ''
as $$
    select exists (select 1 from private.collaborators c where c.user_id = auth.uid());
$$;

-- Default privileges grant every new function to anon and authenticated by
-- name; `revoke … from public` would leave those direct grants in place.
revoke all on function api.am_collaborator() from public, anon;
grant execute on function api.am_collaborator() to authenticated;

create policy "library photos writable by collaborators, in their own folder" on storage.objects
    for insert with check (
        bucket_id = 'library-photos'
        and auth.uid()::text = (storage.foldername(name))[1]
        and api.am_collaborator()
    );

create policy "library photos replaceable by collaborators, in their own folder" on storage.objects
    for update using (
        bucket_id = 'library-photos'
        and auth.uid()::text = (storage.foldername(name))[1]
        and api.am_collaborator()
    );

create policy "library photos readable by their owner" on storage.objects
    for select using (
        bucket_id = 'library-photos'
        and auth.uid()::text = (storage.foldername(name))[1]
    );

-- The transformation, asserted: the bucket is private, and anon cannot ask.
do $$
begin
    if exists (select 1 from storage.buckets where id = 'library-photos' and public) then
        raise exception 'library-photos must not be public';
    end if;
    if has_function_privilege('anon', 'api.am_collaborator()', 'execute') then
        raise exception 'anon must not be able to call api.am_collaborator()';
    end if;
end $$;
