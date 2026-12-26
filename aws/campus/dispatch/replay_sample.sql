-- One disposable, public-domain test photo only. No real imports.
alter table written_phone.receipt add column sample bytea;
create function written_phone.save_sample(p_raw bytea) returns boolean
language plpgsql security definer set search_path='' as $$
begin
    update written_phone.receipt set sample=p_raw
    where singleton and sample is null and session_user='written_phone_pet'
      and octet_length(p_raw) between 67 and 10485760
      and substring(p_raw from 1 for 8)=decode('89504e470d0a1a0a','hex')
      and exists(select from written_phone.pet_art a where written_phone.pet_ticket_current(a.ticket));
    return found;
end;
$$;
revoke all on function written_phone.save_sample(bytea) from public,anon,authenticated,service_role,written_phone_origin;
grant execute on function written_phone.save_sample(bytea) to written_phone_pet;
