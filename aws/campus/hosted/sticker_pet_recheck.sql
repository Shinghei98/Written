-- Isolated replay only. Expose one synthetic paint to the pet reviewer,
-- never the original job or a user-selectable image.
do $$ begin
    if to_regprocedure('written_campus.sticker_drain(uuid)') is null
       or exists(select from auth.users) or exists(select from storage.objects)
       or to_regclass('private.personality_jobs') is not null
       or exists(select from pg_roles where rolname='written_sticker_pet' and rolcanlogin)
       or exists(select from pg_stat_activity where usename='written_sticker_pet')
    then raise exception 'Expected idle campus replay database'; end if;
end $$;

create function written_campus.sticker_pet_source(p_job uuid,p_ticket uuid) returns bytea
language sql security definer set search_path='' as $$
    select src.preview_png from written_campus.sticker_jobs src
    where session_user='written_sticker_pet' and written_campus.sticker_current(p_job,p_ticket)
        and exists(select from written_campus.sticker_jobs where job=p_job and mode='live' and lane='pet')
        and src.lane='pet' and src.mode='live' and src.ticket is null
        and src.finished is null and src.started is not null and src.job<>p_job
        and sha256(src.preview_png)=decode('bdc1a7b1b22bff7022f70ed1d2c4e4d338b3a5c1435c4ddd73fea4a9d1b9d888','hex')
    order by src.created limit 1
$$;
revoke all on function written_campus.sticker_pet_source(uuid,uuid) from public,anon,
    authenticated,service_role,written_campus_runner,written_sticker_origin;
grant execute on function written_campus.sticker_pet_source(uuid,uuid) to written_sticker_pet;
