-- Install after the campus job functions and 0544. The privileged broker
-- accepts a lease and a basename, never a user, path, bucket or import ID.
begin;
set local lock_timeout = '3s';

create or replace function public.profile_archive_path(p_ticket uuid, p_file text)
returns jsonb language sql strict security definer set search_path = '' as $$
    with job as materialized (
        select r.user_id, r.import_id, private.import_storage_root(r.user_id) as root
          from private.campus_profile_runs r
         where r.ticket = p_ticket and p_ticket <> '00000000-0000-0000-0000-000000000000'
           and p_file ~ '^([0-9a-f]{32}[.]jpg|(internal-import|recall-consent)[.]json)$'
           and private.campus_profile_current(p_ticket)
    )
    select jsonb_build_object('path', o.name, 'version', o.version::text,
                              'bytes', (o.metadata->>'size')::bigint)
      from job j
      join storage.objects o on o.bucket_id = 'library-photos' and o.owner_id = j.user_id::text
                            and o.name = j.root || '/' || p_file
     where nullif(o.version::text, '') is not null
       and case when p_file in ('internal-import.json','recall-consent.json')
           then (o.metadata->>'size')::bigint between 1 and 65536
           else (o.metadata->>'size')::bigint between 1 and 5242880 and exists (
               select from private.personality_photo_inputs c
                 join private.personality_photo_items i using (user_id)
                where c.user_id = j.user_id and c.import_id = j.import_id
                  and i.object_name = o.name and i.photo->>'file' = p_file
                  and i.version = o.version::text
           ) end
$$;
revoke all on function public.profile_archive_path(uuid,text) from public, anon, authenticated, service_role;
grant execute on function public.profile_archive_path(uuid,text) to service_role;
commit;
