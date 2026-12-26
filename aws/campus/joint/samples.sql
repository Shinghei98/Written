-- Optional retention of two synthetic model outputs. Never used for delivery.
begin;
set local lock_timeout='3s';
create table written_unified.art_review_samples(
  lane text primary key check(lane in ('origin','pet')),
  created_at timestamptz not null default clock_timestamp(),
  image bytea not null check(octet_length(image) between 67 and 20971520
    and substring(image for 8)=decode('89504e470d0a1a0a','hex'))
);
alter table written_unified.art_review_samples enable row level security;
revoke all on written_unified.art_review_samples from public,anon,authenticated,service_role,
 written_joint_origin,written_joint_pet,written_joint_worker;

create function written_unified.retain_sample(p_image bytea) returns boolean
language plpgsql security definer set search_path='' as $$
declare lane_name text;
begin
  if session_user='written_joint_pet_job' and octet_length(p_image)<=10485760
      and exists (select from written_unified.pet_art a where a.ticket is not null
             and written_unified.pet_ticket_current(a.ticket)) then lane_name:='pet';
  elsif session_user='written_joint_origin_job'
      and exists (select from written_unified.origin_art a where a.ticket is not null
             and written_unified.origin_ticket_current(a.ticket)) then lane_name:='origin';
  else raise exception 'invalid sample scope' using errcode='42501'; end if;
  if not exists(select from written_unified.admission a join written_unified.campus_profile_runs r
      using(user_id, import_id) join written_unified.personality_claim_reports p using(user_id,import_id)
      where a.deadline>clock_timestamp() and r.state='complete'
        and (p.revision,p.prediction_sha256)=(r.revision,r.receipt)) then
      raise exception 'expired sample' using errcode='42501'; end if;
  insert into written_unified.art_review_samples(lane,image) values(lane_name,p_image);
  return true;
end $$;
revoke all on function written_unified.retain_sample(bytea) from public,anon,authenticated,service_role;
grant execute on function written_unified.retain_sample(bytea) to written_joint_origin,written_joint_pet;
commit;
