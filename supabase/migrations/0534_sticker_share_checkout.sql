begin;

-- One offer and at most one complimentary order for a person's notebook.
-- Paid orders remain in Stripe. A free order has no payment instrument.
create table private.sticker_share_checkouts (
    user_id uuid not null references public.users(id) on delete cascade,
    pack_id uuid not null,
    opened_at timestamptz not null default now(),
    subtotal_cents integer not null default 349 check (subtotal_cents = 349),
    discount_cents integer not null default 349 check (discount_cents = subtotal_cents),
    total_cents integer generated always as (subtotal_cents - discount_cents) stored,
    order_id uuid unique,
    ordered_at timestamptz,
    fulfillment text,
    shipping jsonb,
    primary key (user_id, pack_id),
    check ((order_id is null) = (ordered_at is null)),
    check ((order_id is null) = (fulfillment is null)),
    check (fulfillment is null or fulfillment in ('mail','pickup')),
    check ((shipping is not null) = (fulfillment is not distinct from 'mail'))
);
alter table private.sticker_share_checkouts enable row level security;
revoke all on private.sticker_share_checkouts from public, anon, authenticated;

create function api.sticker_share_checkout(
    p_pack uuid, p_action text default 'status', p_fulfillment text default null, p_shipping jsonb default null
) returns table (subtotal_cents integer, discount_cents integer, total_cents integer,
                 status text, fulfillment text, order_id uuid)
language plpgsql security definer set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    cart private.sticker_share_checkouts%rowtype;
    address jsonb;
begin
    if owner_id is null then raise insufficient_privilege; end if;
    if p_pack is null or p_action is null or p_action not in ('status','opened','place')
        or (p_action <> 'place' and (p_fulfillment is not null or p_shipping is not null)) then
        raise exception 'Invalid cart request' using errcode='22023';
    end if;
    if p_action='opened' then
        -- The app reports a successful Stories handoff. Check only that this is
        -- the user's notebook, including older ones with preserved answers.
        if not exists (select from private.sticker_share_checkouts c where (c.user_id,c.pack_id)=(owner_id,p_pack))
           and not exists (select from private.personality_claim_reports r where (r.user_id,r.import_id)=(owner_id,p_pack))
           and not exists (select from private.personality_response_history h where (h.user_id,h.import_id)=(owner_id,p_pack))
           and not exists (select from public.summary_distilled_records d where d.user_id=owner_id
                   and d.source='chatgpt' and d.data_type='personality_result' and d.item_id='current'
                   and d.removed_at is null and lower(d.extra->>'import_id')=p_pack::text) then
            raise exception 'Unknown sticker pack' using errcode='42501';
        end if;
        insert into private.sticker_share_checkouts(user_id,pack_id) values(owner_id,p_pack)
            on conflict (user_id,pack_id) do nothing;
    end if;
    if p_action='place' then
        select c.* into cart from private.sticker_share_checkouts c
          where (c.user_id,c.pack_id)=(owner_id,p_pack) for update;
        if not found then raise exception 'Open the sticker Story first' using errcode='22023'; end if;
        -- Once placed, every retry returns the original receipt and address.
        if cart.order_id is null then
            if p_fulfillment is null or p_fulfillment not in ('pickup','mail')
               or (p_fulfillment='pickup' and p_shipping is not null) then
                raise exception 'Invalid fulfillment' using errcode='22023';
            end if;
            if p_fulfillment='mail' then
                if jsonb_typeof(p_shipping) is distinct from 'object' then
                    raise exception 'Mailing address required' using errcode='22023';
                end if;
                if exists (select from jsonb_each(p_shipping) f(k,v)
                    where k not in ('name','line1','line2','city','state','postal_code','country')
                      or jsonb_typeof(v)<>'string' or length(v#>>'{}')>500) then
                    raise exception 'Invalid mailing address' using errcode='22023';
                end if;
                select jsonb_object_agg(k,case when k='country' then upper(btrim(v)) else btrim(v) end)
                  into address from jsonb_each_text(p_shipping) f(k,v) where btrim(v)<>'';
                if not coalesce(address ?& array['name','line1','country'],false)
                   or address->>'country' !~ '^[A-Z]{2}$'
                   or (address->>'country' in ('US','CA') and not (address ?& array['city','state','postal_code'])) then
                    raise exception 'Incomplete mailing address' using errcode='22023';
                end if;
            end if;
            update private.sticker_share_checkouts c set order_id=gen_random_uuid(), ordered_at=now(),
                fulfillment=p_fulfillment, shipping=address
              where (c.user_id,c.pack_id)=(owner_id,p_pack) returning c.* into cart;
        end if;
    else
        select c.* into cart from private.sticker_share_checkouts c where (c.user_id,c.pack_id)=(owner_id,p_pack);
    end if;
    return query select coalesce(cart.subtotal_cents,349),coalesce(cart.discount_cents,0),coalesce(cart.total_cents,349),
        case when cart.order_id is not null then 'ordered' when cart.opened_at is not null then 'discounted' else 'full_price' end,
        cart.fulfillment, cart.order_id;
end;
$$;
revoke all on function api.sticker_share_checkout(uuid,text,text,jsonb) from public,anon;
grant execute on function api.sticker_share_checkout(uuid,text,text,jsonb) to authenticated;
notify pgrst,'reload schema';
commit;
