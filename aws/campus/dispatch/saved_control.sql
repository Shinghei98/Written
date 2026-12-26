-- Public-domain single sample only, never an arbitrary or user-linked input.
create table written_phone.review_control as
select sample from written_phone.receipt
 where sha256(sample)=decode('d9ccbfc95e7ca86986e1981e77609cca3e2bfe27b835d814a621c585755d18d1','hex') and preview is null;
alter table written_phone.review_control enable row level security;
revoke all on written_phone.review_control from public,anon,authenticated,service_role,written_phone_pet,written_phone_origin;
create function written_phone.saved_control() returns bytea
language sql security definer set search_path='' as $$
  select sample from written_phone.review_control
   where session_user='written_phone_pet'
     and exists(select from written_phone.pet_art a where written_phone.pet_ticket_current(a.ticket))
$$;
revoke all on function written_phone.saved_control() from public,anon,authenticated,service_role,written_phone_origin;
grant execute on function written_phone.saved_control() to written_phone_pet;
