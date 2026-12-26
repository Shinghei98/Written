-- Synthetic city editions and two private reports in an isolated database.
begin;
set local lock_timeout = '3s';
do $test$
declare
    first_id uuid := gen_random_uuid();
    second_id uuid := gen_random_uuid();
    who uuid;
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('d',64);
    requested_city text := 'Victoria';
    pending record;
    other record;
    expired uuid;
    page jsonb;
    bad bytea;
    -- Transparent 384 x 576 RGBA test image with one deflated IDAT chunk.
    png bytea := decode('89504e470d0a1a0a0000000d494844520000018000000240080600000084c7b196' ||
        '0000037149444154789cedc13101000000c2a0f54f6d0b2fa' || repeat('00',857) ||
        '080b70183030001aebdae540000000049454e44ae426082','hex');
begin
    if has_function_privilege('anon','private.lease_origin_art()','execute')
       or has_function_privilege('anon','api.personality_origin_art(uuid)','execute')
       or not has_function_privilege('authenticated','api.personality_origin_art(uuid)','execute')
       or has_function_privilege('authenticated','private.lease_origin_art()','execute')
       or has_function_privilege('authenticated','private.fail_origin_art(uuid)','execute')
       or has_function_privilege('authenticated','private.finish_origin_art(uuid,text,bytea)','execute')
       or has_table_privilege('authenticated','private.origin_art','select,update')
       or has_table_privilege('authenticated','private.requested_origin_art','select')
       or has_table_privilege('service_role','private.origin_art','insert,update')
       or has_column_privilege('authenticated','private.personality_claim_reports','origin_country','select,update')
    then raise exception 'Artwork cache accessible outside private worker'; end if;

    perform set_config('written.card_selection',private.personality_card_selection(),true);
    foreach who in array array[first_id,second_id] loop
        insert into auth.users(id,email) values(who,who::text||'@example.invalid');
        perform set_config('request.jwt.claim.sub',who::text,true);
        insert into public.source_connections(user_id,source) values(who,'chatgpt');
        insert into storage.objects(bucket_id,name,owner_id,version)
        values('library-photos',who::text||'/internal-import.json',who::text,'1');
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
        update private.personality_claim_reports set origin_city=requested_city where user_id=who;
    end loop;
    if exists(select from private.lease_origin_art()) then raise exception 'Unknown country guessed'; end if;
    if exists(select from api.personality_origin_art(reply)) then raise exception 'Unscoped origin poll'; end if;
    begin
        update private.personality_claim_reports set origin_country='ca' where user_id=first_id;
        raise exception 'Invalid origin country accepted';
    exception when check_violation then null;
    end;
    update private.personality_claim_reports set origin_country='CA' where user_id in (first_id,second_id);
    select * into strict pending from private.lease_origin_art();
    if (pending.city,pending.country,pending.style) is distinct from (requested_city,'CA'::text,'origin-v1'::text)
       or exists(select from private.lease_origin_art())
    then raise exception 'Duplicate or misnamed lease'; end if;
    set local role authenticated;
    select payload into strict page from api.personality_origin_art(reply);
    if page is distinct from jsonb_build_object('originCity',requested_city,'originCountry','CA',
            'originLandmark',null,'originArt',null)
       or exists(select from api.personality_origin_art(gen_random_uuid()))
    then raise exception 'Invalid pending status or wrong import'; end if;
    reset role;
    foreach bad in array array[''::bytea, set_byte(png,19,0), substring(png from 1 for 70),
                                png||decode(repeat('00',1048576),'hex')] loop
        begin
            perform private.finish_origin_art(pending.ticket,'Print',bad);
            raise exception 'Invalid PNG envelope accepted';
        exception when check_violation then null;
        end;
    end loop;
    if private.fail_origin_art(pending.ticket) is not true then raise exception 'Failed to release lease'; end if;
    if private.fail_origin_art(pending.ticket) or exists(select from private.lease_origin_art())
       or not exists(select from private.origin_art where country='CA' and city_key=lower(requested_city)
                      and retry_at>=statement_timestamp()+interval '5 minutes')
    then raise exception 'Failed lease did not back off'; end if;
    update private.origin_art set retry_at=statement_timestamp()-interval '5 seconds'
     where city_key=lower(requested_city) and country='CA';

    -- A new city's first attempt precedes the retry, even with the same spelling.
    update private.personality_claim_reports set origin_country='SC' where user_id=second_id;
    select * into strict other from private.lease_origin_art();
    if other.country<>'SC' or private.finish_origin_art(other.ticket,'Clock Tower',png) is not true
    then raise exception 'New city starved by retry'; end if;
    select ticket into strict expired from private.lease_origin_art();
    if (select retry_at-leased_until from private.origin_art where ticket=expired)
        is distinct from interval '30 minutes' then raise exception 'Second delay missing'; end if;
    update private.origin_art set leased_until=statement_timestamp()-interval '1 second' where ticket=expired;
    if private.finish_origin_art(expired,'Late print',png) or private.fail_origin_art(expired)
       or exists(select from private.lease_origin_art())
    then raise exception 'Expired lease remained live or skipped backoff'; end if;
    update private.origin_art set retry_at=statement_timestamp() where ticket=expired;
    select * into strict pending from private.lease_origin_art();
    if pending.ticket=expired or private.finish_origin_art(expired,'Stale',png)
       or private.finish_origin_art(pending.ticket,'Inner Harbour',png) is not true
    then raise exception 'Replacement lease failed'; end if;
    if private.finish_origin_art(pending.ticket,'Replay',png) or exists(select from private.lease_origin_art())
    then raise exception 'Completed edition was not immutable'; end if;

    set local role authenticated;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCountry' is distinct from 'SC' or page->>'originLandmark' is distinct from 'Clock Tower'
       or page->>'originArt' is distinct from replace(encode(png,'base64'),E'\n','')
       or (select payload from api.personality_origin_art(reply)) is distinct from
          (page-array['ready','unavailable','items'])
       or page->'items' is distinct from '[]'::jsonb
    then raise exception 'Wrong city artwork or malformed delivery'; end if;
    perform set_config('request.jwt.claim.sub',first_id::text,true);
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCountry' is distinct from 'CA' or page->>'originLandmark' is distinct from 'Inner Harbour'
    then raise exception 'Wrong country edition'; end if;
    perform set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
    if exists(select from api.personality_claim_review(reply)) or exists(select from api.personality_origin_art(reply))
    then raise exception 'Wrong owner'; end if;
    reset role;
    perform set_config('request.jwt.claim.sub',first_id::text,true);

    update private.origin_art set style='obsolete' where country='CA' and city_key=lower(requested_city);
    if (select payload->>'originArt' from api.personality_claim_review(reply)) is not null
    then raise exception 'Obsolete style delivered'; end if;
    select * into strict pending from private.lease_origin_art();
    update private.personality_claim_reports set prediction_sha256=repeat('e',64) where user_id=first_id;
    if private.finish_origin_art(pending.ticket,'Withdrawn',png)
       or (select payload->>'originArt' from api.personality_claim_review(reply)) is not null
       or exists(select from api.personality_origin_art(reply))
    then raise exception 'Stale report authorized image'; end if;
    if not private.fail_origin_art(pending.ticket) then raise exception 'Release failed'; end if;
    update private.origin_art a set retry_at=statement_timestamp() where a.png is null and country='CA';
    if exists(select from private.lease_origin_art()) then raise exception 'Stale report queued'; end if;
    -- Even after the report returns and the cooldown passes, there are only
    -- two retries left for this edition. A new owner cannot reset the budget.
    update private.personality_claim_reports set prediction_sha256=digest where user_id=first_id;
    for attempt in 2..3 loop
        select * into strict pending from private.lease_origin_art();
        if not private.fail_origin_art(pending.ticket) then raise exception 'Retry failed'; end if;
        update private.origin_art a set retry_at=statement_timestamp() where a.png is null and country='CA';
    end loop;
    update private.personality_claim_reports set origin_country='CA' where user_id=second_id;
    if exists(select from private.lease_origin_art()) then raise exception 'Fourth lease allowed'; end if;
    update private.personality_claim_reports set prediction_sha256=digest,origin_country='SC',
        origin_city=lower(requested_city) where user_id=first_id;
    if (select payload->>'originLandmark' from api.personality_claim_review(reply)) is distinct from 'Clock Tower'
       or exists(select from private.lease_origin_art())
    then raise exception 'Shared artwork was not reused'; end if;
    select revision into strict rev from private.personality_jobs where user_id=first_id;
    if private.publish_personality_claims(first_id,reply,rev,digest,'[]') is not true
    then raise exception 'Replacement failed'; end if;
    if (select payload->>'originArt' from api.personality_claim_review(reply)) is not null
       or exists(select from api.personality_origin_art(reply))
    then raise exception 'Replacement retained private stamp'; end if;
end;
$test$;
rollback;
