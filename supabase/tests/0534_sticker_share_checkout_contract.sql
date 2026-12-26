-- Synthetic orders only. The transaction is rolled back, including all addresses.
begin;
do $test$
declare
    first_user uuid := gen_random_uuid();
    second_user uuid := gen_random_uuid();
    first_pack uuid := gen_random_uuid();
    second_pack uuid := gen_random_uuid();
    saved_id uuid;
    cart record;
    address jsonb := '{"name":"Test Recipient","line1":" 1 Sample St ","city":"St. Louis","state":"MO","postal_code":"63130","country":"us"}';
begin
    insert into auth.users(id,email) values(first_user,first_user::text||'@example.invalid'),
        (second_user,second_user::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(first_user,'chatgpt'),(second_user,'chatgpt');
    insert into private.personality_claim_reports(user_id,import_id,revision,prediction_sha256)
        values(first_user,first_pack,'test',repeat('a',64)),(second_user,second_pack,'test',repeat('b',64));
    perform set_config('request.jwt.claim.sub',first_user::text,true);
    set local role authenticated;
    select * into strict cart from api.sticker_share_checkout(first_pack);
    if (cart.status,cart.discount_cents,cart.total_cents) is distinct from ('full_price',0,349) then raise exception 'Full price'; end if;
    begin
        perform api.sticker_share_checkout(first_pack,'place','pickup');
        raise exception 'Ordered without opening';
    exception when invalid_parameter_value then null; end;
    begin
        perform api.sticker_share_checkout(second_pack,'opened');
        raise exception 'Granted another account’s pack';
    exception when insufficient_privilege then null; end;
    select * into strict cart from api.sticker_share_checkout(first_pack,'opened');
    if (cart.status,cart.subtotal_cents,cart.discount_cents,cart.total_cents) is distinct from ('discounted',349,349,0) then
        raise exception 'Wrong cart after handoff'; end if;
    perform api.sticker_share_checkout(first_pack,'opened');
    begin
        perform api.sticker_share_checkout(first_pack,'place','pickup',address);
        raise exception 'Pickup collected an address';
    exception when invalid_parameter_value then null; end;
    select * into strict cart from api.sticker_share_checkout(first_pack,'place','pickup');
    if cart.order_id is null or cart.status<>'ordered' or cart.fulfillment<>'pickup' then raise exception 'Pickup receipt'; end if;
    saved_id := cart.order_id;
    select * into strict cart from api.sticker_share_checkout(first_pack,'place','mail',address);
    if (cart.order_id,cart.fulfillment) is distinct from (saved_id,'pickup') then raise exception 'Duplicate or overwritten order'; end if;
    perform set_config('request.jwt.claim.sub',second_user::text,true);
    select * into strict cart from api.sticker_share_checkout(first_pack);
    if cart.order_id is not null or cart.status<>'full_price' then raise exception 'Another user’s receipt exposed'; end if;
    perform api.sticker_share_checkout(second_pack,'opened');
    begin
        perform api.sticker_share_checkout(second_pack,'place','mail',address-'postal_code');
        raise exception 'Incomplete mailing address accepted';
    exception when invalid_parameter_value then null; end;
    select * into strict cart from api.sticker_share_checkout(second_pack,'place','mail',address);
    if cart.order_id is null or cart.total_cents<>0 or cart.fulfillment<>'mail' then raise exception 'Mail receipt'; end if;
    reset role;
    if not exists (select from private.sticker_share_checkouts where order_id=saved_id and shipping is null)
       or not exists (select from private.sticker_share_checkouts where order_id=cart.order_id and shipping=
           (address||'{"line1":"1 Sample St","country":"US"}'::jsonb)) then raise exception 'Fulfillment data missing'; end if;
    if has_table_privilege('authenticated','private.sticker_share_checkouts','SELECT')
       or has_function_privilege('anon','api.sticker_share_checkout(uuid,text,text,jsonb)','EXECUTE')
       then raise exception 'Private checkout exposed'; end if;
end;
$test$;
rollback;
