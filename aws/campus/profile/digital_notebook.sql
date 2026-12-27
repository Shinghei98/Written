-- One-time campus overlay after 0550 and admission.sql. This is also the
-- standalone upgrade for an already installed, closed pilot.
begin;
set local lock_timeout='3s';
lock table private.campus_profile_routes in share mode;
do $$ begin
    if exists (select from private.campus_profile_routes) then
        raise exception 'Install digital checkout controls before assigning campus accounts';
    end if;
end $$;

-- Keep 0534's existing receipts, validations and checkout for other accounts.
-- Neither the client build nor an arbitrary pack identifier identifies a cohort.
alter function api.sticker_share_checkout(uuid,text,text,jsonb) set schema private;
revoke all on function private.sticker_share_checkout(uuid,text,text,jsonb)
    from public,anon,authenticated,service_role;

create function api.sticker_share_checkout(
    p_pack uuid, p_action text default 'status', p_fulfillment text default null, p_shipping jsonb default null
) returns table (subtotal_cents integer, discount_cents integer, total_cents integer,
                 status text, fulfillment text, order_id uuid)
language plpgsql security definer set search_path='' as $$
declare
    owner_id uuid := auth.uid();
begin
    if owner_id is null then raise insufficient_privilege; end if;
    -- Use the route fence from admission.sql. Enrollment cannot race a free
    -- order, and stopping, withdrawing or expiring a route cannot enable sales.
    if not pg_try_advisory_xact_lock(hashtextextended(owner_id::text,550)) then
        raise exception 'profile-route-busy' using errcode='55P03';
    end if;
    if exists (select from private.campus_profile_routes r where r.user_id=owner_id) then
        if p_action is distinct from 'status' then
            raise exception 'Sticker orders disabled' using errcode='42501';
        end if;
        -- A prior free receipt remains readable, but never return a payable or
        -- discounted cart, even for a previous pack or an unrecognized pack.
        return query select c.subtotal_cents,c.discount_cents,c.total_cents,'ordered'::text,
                            c.fulfillment,c.order_id
                       from private.sticker_share_checkouts c
                      where (c.user_id,c.pack_id)=(owner_id,p_pack) and c.order_id is not null;
        if not found then
            return query select null::integer,null::integer,null::integer,'disabled'::text,null::text,null::uuid;
        end if;
        return;
    end if;
    return query select * from private.sticker_share_checkout(p_pack,p_action,p_fulfillment,p_shipping);
end $$;
revoke all on function api.sticker_share_checkout(uuid,text,text,jsonb) from public,anon,authenticated,service_role;
grant execute on function api.sticker_share_checkout(uuid,text,text,jsonb) to authenticated;
notify pgrst, 'reload schema';
commit;
