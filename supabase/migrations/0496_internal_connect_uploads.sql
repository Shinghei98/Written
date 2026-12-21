-- Build 76 records the origin of connected imports in the owner's folder.
-- Keep the build 75 decision file separate. All reads, deletion policies,
-- account eligibility and training collaborator privileges stay unchanged.
begin;

create or replace function private.profile_test_upload_allowed(object_name text) returns boolean
language sql stable security definer set search_path = '' as $$
    select auth.uid() is not null and split_part(object_name, '/', 1) = auth.uid()::text
       and (exists (select 1 from private.collaborators c where c.user_id = auth.uid())
         or (private.profile_test_eligible(auth.uid()) and (
             object_name in (auth.uid()::text || '/recall-consent.json',
                             auth.uid()::text || '/internal-import.json')
             or (object_name ~ '^[0-9a-f-]+/(manifest\.json|[0-9a-f]{32}\.jpg)$' and exists (
                 select 1 from storage.objects o where o.bucket_id = 'library-photos'
                   and o.name in (auth.uid()::text || '/recall-consent.json',
                                  auth.uid()::text || '/internal-import.json'))))));
$$;

commit;
