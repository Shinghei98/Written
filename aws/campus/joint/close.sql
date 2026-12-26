-- Run only after disabling both rules and confirming client removal and sign-out.
-- Pass the two synthetic UUIDs in this transaction's written.test_owner and
-- written.test_other settings. No production accounts or application schema.
set local lock_timeout='4s';
do $$ declare
  fixture_owner uuid := current_setting('written.test_owner')::uuid;
  other_id uuid := current_setting('written.test_other')::uuid;
begin
  if fixture_owner=other_id or not exists(
       select from written_unified.admission where user_id=fixture_owner)
    or (select count(*) from auth.users where id in (fixture_owner,other_id)
        and email like 'joint-%@example.com'
        and raw_app_meta_data->>'written_test'='profile-v1')<>2
    or exists(select from storage.objects s where s.owner_id in (fixture_owner::text,other_id::text)
                   or split_part(name,'/',1) in (fixture_owner::text,other_id::text))
    or exists(select from auth.sessions where user_id in (fixture_owner,other_id))
    or exists(select from written_unified.campus_profile_runs where ticket is not null)
    or exists(select from written_unified.pet_art where ticket is not null or png is not null)
    or exists(select from written_unified.origin_art where ticket is not null)
    or exists(select from written_unified.requested_origin_art)
    or (select count(*) from pg_policies where schemaname='storage' and tablename='objects'
        and policyname in ('written_joint_rehearsal_insert','written_joint_rehearsal_select',
                           'written_joint_rehearsal_delete')
        and position(fixture_owner::text in concat(qual,with_check))>0)<>3 then
    raise exception 'unexpected staging state';
  end if;
end $$;

update written_unified.campus_profile_dispatch set enabled_until=now(),remaining=0;
update written_unified.sticker_dispatch_config set enabled_until=now(),pet_checked_until=now();
update written_unified.pet_art_service set until_at=now();
update written_unified.admission set deadline=now();
revoke execute on function public.written_joint_profile_request(uuid),
    public.written_joint_profile_review(uuid), public.written_joint_save_memory_hometown(text,text),
    public.written_joint_pet_sticker(uuid,text,text),public.written_joint_personality_origin_art(uuid)
    from authenticated;
revoke execute on function public.written_joint_profile_dispatch(text),
    public.written_joint_sticker_dispatch(text) from anon;
revoke execute on function public.written_joint_profile_archive_path(uuid,text) from service_role;
drop policy written_joint_rehearsal_insert on storage.objects;
drop policy written_joint_rehearsal_select on storage.objects;
drop policy written_joint_rehearsal_delete on storage.objects;
alter role written_joint_pet_job nologin password null;
alter role written_joint_origin_job nologin password null;
alter role written_joint_profile_job nologin password null;
delete from auth.users where id in (current_setting('written.test_owner')::uuid,
    current_setting('written.test_other')::uuid) and raw_app_meta_data->>'written_test'='profile-v1'
    and email like 'joint-%@example.com';
notify pgrst,'reload schema';
