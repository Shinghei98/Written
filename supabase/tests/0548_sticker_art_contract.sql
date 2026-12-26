-- Three synthetic owners share an import identifier. Use only in an isolated
-- database with empty art queues. No provider or Storage network access.
begin;
set local lock_timeout = '3s';
do $test$
declare
    first_id uuid := gen_random_uuid();
    second_id uuid := gen_random_uuid();
    purchase_id uuid := gen_random_uuid();
    who uuid;
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    role_name text;
    root text;
    prefix text := 'chewy_orders__'||upper(gen_random_uuid()::text)||'__';
    other_prefix text := 'chewy_orders__'||upper(gen_random_uuid()::text)||'__';
    manifest text := prefix||'manifest.json.gz';
    part text := prefix||'page-1.json.gz';
    grant_scope text;
    second_scope text;
    state_row jsonb;
    work record;
    city_job record;
    old_ticket uuid;
    bad bytea;
    -- Valid transparent RGBA 512 x 512 PNG with one deflated IDAT chunk.
    png bytea := decode('89504e470d0a1a0a0000000d4948445200000200000002000806000000f478d4fa'||
        '0000040f49444154789cedc13101000000c2a0f54f6d076fa'||repeat('00',1016)||
        '0e03702f00001d967f1880000000049454e44ae426082','hex');
begin
    foreach role_name in array array['anon','authenticated','service_role'] loop
        if has_table_privilege(role_name,'private.pet_art','select,insert,update,delete')
           or has_table_privilege(role_name,'private.pet_art_service','select,insert,update,delete')
           or has_function_privilege(role_name,'private.pet_art_input(uuid,uuid)','execute')
           or has_function_privilege(role_name,'private.lease_pet_art()','execute')
           or has_function_privilege(role_name,'private.pet_ticket_current(uuid)','execute')
           or has_function_privilege(role_name,'private.finish_pet_art(uuid,text,bytea)','execute')
           or has_function_privilege(role_name,'private.origin_ticket_current(uuid)','execute')
           or has_function_privilege(role_name,'private.lease_origin_art()','execute')
           or has_function_privilege(role_name,'private.finish_origin_art(uuid,text,bytea)','execute')
           or has_function_privilege(role_name,'private.fail_origin_art(uuid)','execute')
           or has_function_privilege(role_name,'api.pet_sticker(uuid,text,text)','execute') <> (role_name='authenticated')
           or has_function_privilege(role_name,'public.pet_archive_path(uuid,text)','execute') <> (role_name='service_role')
        then raise exception 'Unexpected art privileges for %',role_name; end if;
    end loop;

    perform set_config('written.card_selection',private.personality_card_selection(),true);
    foreach who in array array[first_id,second_id,purchase_id] loop
        insert into auth.users(id,email) values(who,who::text||'@example.invalid');
        perform set_config('request.jwt.claim.sub',who::text,true);
        if who=first_id then
            insert into private.import_storage_generations(user_id,generation) values(who,gen_random_uuid());
            root := private.import_storage_root(who);
        end if;
        insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'chewy');
        insert into storage.objects(bucket_id,name,owner_id,version)
        values('library-photos',private.import_storage_root(who)||'/internal-import.json',who::text,'1');
        insert into public.distilled_records(user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
        values(who,'chewy','purchased_product','order','Cat food','Cat','Cat · Tabby','{}',now());
        if who<>purchase_id then
            insert into public.distilled_records(user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
            values(who,'chewy','pet','pet-1','Synthetic','Cat','Cat · Tabby',
                   '{"color":"Gray","birthday":"private"}',now());
        end if;
        insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
        values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
        set constraints all immediate;
        if api.request_personality_analysis(reply) is not true then raise exception 'No job'; end if;
        select revision into strict rev from private.personality_jobs where user_id=who;
        insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
        values(who,'chatgpt','personality_result','current',
               jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
        update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;
        if private.publish_personality_claims(who,reply,rev,digest,'[]') is not true
        then raise exception 'Missing report'; end if;
    end loop;

    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('raw-source-archives',root||'/'||manifest,first_id::text,'1'),
        ('raw-source-archives',root||'/'||part,first_id::text,'1'),
        ('raw-source-archives',root||'/'||prefix||'page-2.json.gz',second_id::text,'1'),
        ('raw-source-archives',root||'/'||other_prefix||'page-1.json.gz',first_id::text,'1'),
        ('raw-source-archives',first_id::text||'/'||other_prefix||'manifest.json.gz',first_id::text,'old'),
        ('raw-source-archives',second_id::text||'/'||part,second_id::text,'1');

    -- No implicit consent, including when a current profile has an archived photo.
    perform set_config('request.jwt.claim.sub',first_id::text,true);
    select scope into strict grant_scope from private.pet_art_input(first_id,reply);
    set local role authenticated;
    if exists(select from api.pet_sticker(reply)) or exists(select from api.pet_sticker(reply,'request_v1',grant_scope))
    then raise exception 'Offline worker accepted a new request'; end if;
    reset role;
    if exists(select from private.lease_pet_art()) then raise exception 'Implicit work'; end if;
    set local role authenticated;
    foreach who in array array[purchase_id,null::uuid] loop
        perform set_config('request.jwt.claim.sub',coalesce(who::text,''),true);
        if exists(select from api.pet_sticker(reply)) or exists(select from api.pet_sticker(reply,'request_v1',grant_scope))
        then raise exception 'Anonymous or purchase-only user became eligible'; end if;
    end loop;
    perform set_config('request.jwt.claim.sub',first_id::text,true);
    select payload into strict state_row from api.pet_sticker(reply);
    if state_row->>'state' is distinct from 'available' or state_row->>'scope' is distinct from grant_scope
       or state_row->>'png' is not null or exists(select from api.pet_sticker(gen_random_uuid()))
       or exists(select from api.pet_sticker(reply,'request_v1'))
       or exists(select from api.pet_sticker(reply,'request_v1','old'))
    then raise exception 'Invalid eligibility, import or consent'; end if;
    reset role;
    if exists(select from private.lease_pet_art()) then raise exception 'Status created an art job'; end if;
    set local role authenticated;
    if (select payload->>'state' from api.pet_sticker(reply,'request_v1',grant_scope)) is distinct from 'pending'
    then raise exception 'Could not opt in'; end if;
    reset role;
    select * into strict work from private.lease_pet_art();
    if work.profiles is distinct from jsonb_build_array(jsonb_build_object('source','chewy','item_id','pet-1',
          'name','Synthetic','creator','Cat','detail','Cat · Tabby','color','Gray','manifest',manifest))
       or private.pet_ticket_current(work.ticket) is not true or exists(select from private.lease_pet_art())
    then raise exception 'Bad profile projection or concurrent lease'; end if;
    set local role service_role;
    if public.pet_archive_path(work.ticket,manifest) is distinct from root||'/'||manifest
       or public.pet_archive_path(work.ticket,part) is distinct from root||'/'||part
       or public.pet_archive_path(work.ticket,prefix||'page-2.json.gz') is not null
       or public.pet_archive_path(work.ticket,other_prefix||'page-1.json.gz') is not null
       or public.pet_archive_path(work.ticket,'../'||part) is not null
       or public.pet_archive_path(work.ticket,second_id::text||'/'||part) is not null
       or public.pet_archive_path(gen_random_uuid(),part) is not null
    then raise exception 'Archive path escaped its lease'; end if;
    reset role;

    -- A failed render releases the ticket and delays retry, even after an app replay.
    if not private.finish_pet_art(work.ticket,'retry',null) then raise exception 'Retry failed'; end if;
    if private.pet_ticket_current(work.ticket)
       or public.pet_archive_path(work.ticket,part) is not null
       or private.finish_pet_art(work.ticket,'portrait',png)
    then raise exception 'Released ticket remained usable'; end if;
    perform api.pet_sticker(reply,'request_v1',grant_scope);
    if exists(select from private.lease_pet_art())
       or not exists(select from private.pet_art where user_id=first_id and attempts=1
                     and due_at>=statement_timestamp()+interval '5 minutes')
    then raise exception 'Retry backoff bypassed'; end if;
    old_ticket := work.ticket;
    update private.pet_art set due_at=statement_timestamp() where user_id=first_id;
    select * into strict work from private.lease_pet_art();
    if work.ticket=old_ticket then raise exception 'Reused private ticket'; end if;
    foreach bad in array array[''::bytea,set_byte(png,18,3),substring(png from 1 for 100),
                               png||decode(repeat('00',1048576),'hex')] loop
        begin
            perform private.finish_pet_art(work.ticket,'portrait',bad);
            raise exception 'Invalid portrait envelope accepted';
        exception when check_violation then null;
        end;
    end loop;
    begin
        perform private.finish_pet_art(work.ticket,'description',null);
        raise exception 'Missing image accepted';
    exception when invalid_parameter_value then null;
    end;
    if not private.finish_pet_art(work.ticket,'portrait',png) then raise exception 'Portrait refused'; end if;
    if private.finish_pet_art(work.ticket,'portrait',png) or private.pet_ticket_current(work.ticket)
    then raise exception 'Non-unique publication'; end if;
    set local role authenticated;
    select payload into strict state_row from api.pet_sticker(reply,'request_v1',grant_scope);
    if state_row->>'state' is distinct from 'ready' or state_row->>'basis' is distinct from 'portrait'
       or state_row->>'png' is distinct from replace(encode(png,'base64'),E'\n','')
    then raise exception 'Could not restore approved art'; end if;
    perform set_config('request.jwt.claim.sub',second_id::text,true);
    select payload into strict state_row from api.pet_sticker(reply);
    second_scope := state_row->>'scope';
    if second_scope is null or second_scope=grant_scope or state_row->>'state' is distinct from 'available'
       or state_row->>'png' is not null or exists(select from api.pet_sticker(reply,'request_v1',grant_scope))
       or exists(select from api.pet_sticker(reply,'remove',grant_scope))
    then raise exception 'Other owner saw or changed artwork'; end if;
    perform api.pet_sticker(reply,'request_v1',second_scope);
    reset role;
    select * into strict work from private.lease_pet_art();
    if work.profiles#>>'{0,manifest}' is not null or public.pet_archive_path(work.ticket,part) is not null
       or private.finish_pet_art(work.ticket,'description',png) is not true
    then raise exception 'Description-only lease failed'; end if;
    if (select payload->>'basis' from api.pet_sticker(reply)) is distinct from 'description'
    then raise exception 'Description-only render failed'; end if;
    perform api.pet_sticker(reply,'remove',second_scope);
    if (select payload->>'state' from api.pet_sticker(reply,'request_v1',second_scope)) is distinct from 'removed'
       or exists(select from private.pet_art a where a.user_id=second_id and a.png is not null)
       or exists(select from private.lease_pet_art())
    then raise exception 'Withdrawn portrait resurfaced'; end if;

    -- An archive replacement invalidates the previous result and all in-flight work.
    perform set_config('request.jwt.claim.sub',first_id::text,true);
    update storage.objects set version='2' where name=root||'/'||manifest;
    select payload into strict state_row from api.pet_sticker(reply);
    if state_row->>'state' is distinct from 'available' or state_row->>'png' is not null
       or exists(select from api.pet_sticker(reply,'request_v1',grant_scope))
    then raise exception 'New capture inherited earlier consent'; end if;
    perform api.pet_sticker(reply,'request_v1',state_row->>'scope');
    select * into strict work from private.lease_pet_art();
    update storage.objects set version='3' where name=root||'/'||manifest;
    if private.pet_ticket_current(work.ticket) or public.pet_archive_path(work.ticket,part) is not null
       or private.finish_pet_art(work.ticket,'portrait',png)
    then raise exception 'Stale capture published'; end if;

    select payload into strict state_row from api.pet_sticker(reply);
    perform api.pet_sticker(reply,'request_v1',state_row->>'scope');
    select * into strict work from private.lease_pet_art();
    perform api.pet_sticker(reply,'remove',state_row->>'scope');
    if private.pet_ticket_current(work.ticket) or private.finish_pet_art(work.ticket,'portrait',png)
    then raise exception 'Withdrawal did not cancel pending generation'; end if;

    -- A rejected reference is a terminal empty slot, never a recurring paid job.
    update storage.objects set version='declined' where name=root||'/'||manifest;
    select payload into strict state_row from api.pet_sticker(reply);
    perform api.pet_sticker(reply,'request_v1',state_row->>'scope');
    select * into strict work from private.lease_pet_art();
    if not private.finish_pet_art(work.ticket,'unavailable',null) then raise exception 'Cannot decline'; end if;
    select payload into strict state_row from api.pet_sticker(reply,'request_v1',state_row->>'scope');
    if state_row->>'state' is distinct from 'unavailable' or state_row->>'png' is not null
       or exists(select from private.lease_pet_art()) then raise exception 'Rejected reference reused'; end if;

    -- A lost worker cannot write after expiry. Two more attempts exhaust the
    -- edition's budget, even if the phone repeats the same approved request.
    update storage.objects set version='expired' where name=root||'/'||manifest;
    select payload into strict state_row from api.pet_sticker(reply);
    perform api.pet_sticker(reply,'request_v1',state_row->>'scope');
    select * into strict work from private.lease_pet_art();
    update private.pet_art set expires_at=statement_timestamp()-interval '1 second' where user_id=first_id;
    if private.pet_ticket_current(work.ticket) or public.pet_archive_path(work.ticket,part) is not null
       or private.finish_pet_art(work.ticket,'portrait',png) or exists(select from private.lease_pet_art())
    then raise exception 'Expired lease valid or crash backoff bypassed'; end if;
    for cycle in 2..3 loop
        update private.pet_art set due_at=statement_timestamp() where user_id=first_id;
        select * into strict work from private.lease_pet_art();
        if not private.finish_pet_art(work.ticket,'retry',null) then raise exception 'Retry refused'; end if;
        if cycle=2 and not exists(select from private.pet_art where user_id=first_id and attempts=2
                         and due_at>=statement_timestamp()+interval '30 minutes')
        then raise exception 'Missing second backoff'; end if;
    end loop;
    update private.pet_art set due_at=statement_timestamp() where user_id=first_id;
    if (select payload->>'state' from api.pet_sticker(reply,'request_v1',state_row->>'scope')) is distinct from 'failed'
       or exists(select from private.lease_pet_art()) then raise exception 'Unbounded attempts'; end if;
    update private.personality_claim_reports set prediction_sha256=repeat('d',64) where user_id=second_id;
    if exists(select from private.pet_art where user_id=second_id)
    then raise exception 'Replaced report retained old consent'; end if;

    -- The city ticket is independently invalidated by a hometown change.
    perform api.save_memory_hometown('York','GB');
    select * into strict city_job from private.lease_origin_art();
    if not private.origin_ticket_current(city_job.ticket) or private.pet_ticket_current(city_job.ticket)
    then raise exception 'Wrong ticket domain'; end if;
    perform api.save_memory_hometown(null,null);
    if private.origin_ticket_current(city_job.ticket) then raise exception 'Cleared city still in demand'; end if;

    update storage.objects set version='4' where name=root||'/'||manifest;
    select payload into strict state_row from api.pet_sticker(reply);
    perform api.pet_sticker(reply,'request_v1',state_row->>'scope');
    select * into strict work from private.lease_pet_art();
    delete from public.source_connections where user_id=first_id and source='chewy';
    if exists(select from private.pet_art where user_id=first_id) or private.pet_ticket_current(work.ticket)
       or private.finish_pet_art(work.ticket,'portrait',png) or exists(select from api.pet_sticker(reply))
    then raise exception 'Disconnected retailer left private art or a valid ticket'; end if;
end;
$test$;
rollback;
