-- Isolated synthetic jobs only. A private preview is never a published result.
do $$ begin
    if to_regclass('written_campus.sticker_jobs') is null or exists(select from auth.users)
       or exists(select from storage.objects) or to_regclass('private.personality_jobs') is not null
       or exists(select from pg_roles where rolname in ('written_sticker_pet','written_sticker_origin') and rolcanlogin)
    then raise exception 'Expected idle campus replay database'; end if;
end $$;

alter table written_campus.sticker_jobs add column preview_png bytea;

create function written_campus.sticker_preview(p_job uuid,p_ticket uuid,p_png bytea) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    update written_campus.sticker_jobs j set preview_png=p_png
     where job=p_job and ticket=p_ticket and mode='live' and preview_png is null
       and session_user::text=('written_sticker_'||j.lane)
       and expires>clock_timestamp() and finished is null
       and octet_length(p_png) between 67 and 20971520
       and substring(p_png from 1 for 16)=decode('89504e470d0a1a0a0000000d49484452','hex')
       and substring(p_png from 17 for 8)=decode(case when j.lane='pet'
            then '0000040000000400' else '0000040000000600' end,'hex');
    return found;
end $$;

revoke all on function written_campus.sticker_preview(uuid,uuid,bytea)
    from public,anon,authenticated,service_role,written_campus_runner;
grant execute on function written_campus.sticker_preview(uuid,uuid,bytea)
    to written_sticker_pet,written_sticker_origin;
