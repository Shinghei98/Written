-- Database-only fixture. No network, provider, scheduler or user photo.
-- Roll back every access change before returning the result.
create temporary table test_result (digest text, delivered boolean, isolated boolean, removed boolean) on commit drop;
do $$
declare
    owner_id uuid; other_id uuid; item uuid; grant_scope text; t uuid:=gen_random_uuid();
    shape bytea; value jsonb; before_row written_phone.pet_art; after_row written_phone.pet_art;
begin
    if exists(select from written_phone.sticker_dispatch_config where enabled_until>now())
       or exists(select from auth.sessions) or exists(select from storage.objects)
       or (select count(*) from auth.users where raw_app_meta_data->>'written_test'='phone-v1')<>3
    then raise exception 'Expected idle isolated replay'; end if;
    select user_id,import_id into strict owner_id,item from written_phone.personality_claim_reports;
    select user_id into strict other_id from written_phone.participants where user_id<>owner_id;
    select * into strict before_row from written_phone.pet_art where user_id=owner_id and outcome='removed';
    select scope into strict grant_scope from written_phone.pet_art_input(owner_id,item);
    select png into strict shape from written_campus.sticker_jobs
     where mode='fixture' and lane='pet' and finished is not null order by finished desc limit 1;
    begin
        -- Model the moment just before delivery under the synthetic lease.
        update written_phone.pet_art set ticket=t,expires_at=now()+interval '3 minutes',
            scope=grant_scope,outcome=null,png=null where user_id=owner_id;
        if written_phone.finish_pet_art(t,'portrait',shape) is not true
        then raise exception 'Publication failed'; end if;
        if written_phone.finish_pet_art(t,'portrait',shape) is not false
        then raise exception 'Duplicate publication'; end if;
        perform set_config('request.jwt.claims',jsonb_build_object('sub',owner_id,'role','authenticated')::text,true);
        set local role authenticated;
        select payload into strict value from public.written_test_pet_sticker(item,'status',null);
        if value->>'state' is distinct from 'ready' or value->>'basis' is distinct from 'portrait'
           or decode(value->>'png','base64') is distinct from shape
        then raise exception 'Readback failed'; end if;
        perform set_config('request.jwt.claims',jsonb_build_object('sub',other_id,'role','authenticated')::text,true);
        if auth.uid() is distinct from other_id
           or exists(select from public.written_test_pet_sticker(item,'status',null))
           or exists(select from public.written_test_pet_sticker(item,'remove',grant_scope))
        then raise exception 'Cross-account access'; end if;
        perform set_config('request.jwt.claims',jsonb_build_object('sub',owner_id,'role','authenticated')::text,true);
        select payload into strict value from public.written_test_pet_sticker(item,'remove',grant_scope);
        if value->>'state' is distinct from 'removed' then raise exception 'Removal failed'; end if;
        select payload into strict value from public.written_test_pet_sticker(item,'status',null);
        if value->>'state' is distinct from 'removed' or value->>'png' is not null then raise exception 'Stale read'; end if;
        reset role;
        raise exception sqlstate 'ZQ001' using message='end fixture';
    exception when sqlstate 'ZQ001' then null;
    end;
    select * into strict after_row from written_phone.pet_art where user_id=owner_id;
    if after_row is distinct from before_row then raise exception 'Rollback failed'; end if;
    insert into test_result values(encode(sha256(shape),'hex'),true,true,true);
end $$;
select * from test_result;
