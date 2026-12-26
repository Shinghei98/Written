-- Hometown is private and survives re-analysis. All connections and reports
-- here are synthetic. Run in an isolated database with an empty artwork queue.
begin;
set local lock_timeout = '3s';
do $test$
declare
    first_id uuid := gen_random_uuid();
    second_id uuid := gen_random_uuid();
    who uuid;
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    entry jsonb;
    page jsonb;
    pending record;
    bad text;
    country_list jsonb := to_jsonb(private.hometown_countries());
    empty_row jsonb := jsonb_build_object('source','empty','city',null,'country',null,'countries',country_list);
    cleared jsonb := jsonb_build_object('source','cleared','city',null,'country',null);
    inferred jsonb := jsonb_build_object('source','inferred','city','São Luís','country','BR');
    corrected jsonb := jsonb_build_object('source','user','city','Xi’an','country','CN');
    png bytea := decode('89504e470d0a1a0a0000000d494844520000018000000240080600000084c7b196' ||
        '0000037149444154789cedc13101000000c2a0f54f6d0b2fa' || repeat('00',857) ||
        '080b70183030001aebdae540000000049454e44ae426082','hex');
begin
    if not (country_list ?& array['CN','BR','HK','KR','DE']) or country_list ? 'ZZ'
       or jsonb_array_length(country_list) <> 249
    then raise exception 'Country list incomplete'; end if;
    if has_function_privilege('anon','api.memory_hometown()','execute')
       or has_function_privilege('anon','api.save_memory_hometown(text,text)','execute')
       or has_function_privilege('authenticated','private.hometown_countries()','execute')
       or has_function_privilege('authenticated','private.fill_memory_hometown()','execute')
       or has_table_privilege('authenticated','private.memory_hometowns','select,insert,update,delete')
       or has_table_privilege('authenticated','private.report_hometowns','select')
       or has_table_privilege('authenticated','private.agreed_hometowns','select')
       or has_table_privilege('service_role','private.memory_hometowns','select,insert,update,delete')
    then raise exception 'Owner-only hometown permissions failed'; end if;

    perform set_config('request.jwt.claim.sub','',true);
    set local role authenticated;
    if exists(select from api.memory_hometown()) then raise exception 'No owner returned data'; end if;
    begin
        perform api.save_memory_hometown('Brno','CZ');
        raise exception 'No owner wrote data';
    exception when insufficient_privilege then null;
    end;
    reset role;
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    foreach who in array array[first_id,second_id] loop
        insert into auth.users(id,email) values(who,who::text||'@example.invalid');
        perform set_config('request.jwt.claim.sub',who::text,true);
        set local role authenticated;
        select payload into strict entry from api.memory_hometown();
        if entry is distinct from empty_row then raise exception 'Cross-owner or dirty field'; end if;
        if who=second_id then
            if (select payload->>'city' from api.save_memory_hometown('दिल्ली','IN')) is distinct from 'दिल्ली'
               or (select payload->>'city' from api.save_memory_hometown('เชียงใหม่','TH')) is distinct from 'เชียงใหม่'
            then raise exception 'Combining marks lost in a city'; end if;
            -- Can edit before connecting any apps. The city and country are atomic.
            select payload into strict entry from api.save_memory_hometown('  常州  ','cn');
            if entry is distinct from jsonb_build_object('city','常州','country','CN','source','user')
            then raise exception 'Pre-import city did not save'; end if;
            foreach bad in array array[null,'','   ','City','Not sure','123','../City',
                                       E'Line\nbreak','São / Luís',U&'A\200DB','City🏡',repeat('市',65)] loop
                begin
                    perform api.save_memory_hometown(bad,'BR');
                    raise exception 'Invalid city accepted';
                exception when invalid_parameter_value then null;
                end;
            end loop;
            foreach bad in array array[null,'','ZZ','C1','BRA','🇧🇷'] loop
                begin
                    perform api.save_memory_hometown('São Luís',bad);
                    raise exception 'Invalid country accepted';
                exception when invalid_parameter_value then null;
                end;
            end loop;
            if (select payload-'countries' from api.memory_hometown()) is distinct from entry
            then raise exception 'Invalid save changed previous city'; end if;
        end if;
        reset role;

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
        then raise exception 'No report'; end if;
        if who=first_id then
            update private.personality_claim_reports
                set origin_city='York',origin_country='GB',prediction_sha256=repeat('b',64) where user_id=who;
            update private.personality_claim_reports
                set origin_country=null,prediction_sha256=digest where user_id=who;
            update private.personality_claim_reports
                set origin_country='ZZ' where user_id=who;
            if (select payload from api.memory_hometown()) is distinct from empty_row
               or exists(select from private.requested_origin_art)
            then raise exception 'Unverified origin promoted'; end if;
        end if;
        update private.personality_claim_reports set origin_city='São Luís',origin_country='BR' where user_id=who;
        if who=first_id then
            if (select payload-'countries' from api.memory_hometown()) is distinct from inferred
            then raise exception 'Current agreement did not fill empty field'; end if;
            -- Simulate another analysis with a different candidate.
            if private.publish_personality_claims(who,reply,rev,digest,'[]') is not true
            then raise exception 'Replacement failed'; end if;
            update private.personality_claim_reports set origin_city='Setúbal',origin_country='PT' where user_id=who;
            if (select payload-'countries' from api.memory_hometown()) is distinct from inferred
            then raise exception 'Second analysis replaced populated field'; end if;
            select * into strict pending from private.lease_origin_art();
            if (pending.city,pending.country) is distinct from ('São Luís'::text,'BR'::text)
            then raise exception 'Wrong automatic print'; end if;
        end if;

        set local role authenticated;
        select payload into strict page from api.personality_claim_review(reply);
        if page->>'originCity' is distinct from (case when who=first_id then 'São Luís' else '常州' end)
           or page->>'originSource' is distinct from (case when who=first_id then 'inferred' else 'user' end)
           or page->'items' is distinct from '[]'::jsonb
           or (select payload from api.personality_origin_art(reply)) is distinct from
              (page-array['ready','unavailable','items'])
        then raise exception 'Initial review disagrees with Memories or poll'; end if;
        reset role;
    end loop;

    -- A clear is an owner choice, including on the next import.
    set local role authenticated;
    if (select payload from api.save_memory_hometown(null,null)) is distinct from cleared
    then raise exception 'Could not clear'; end if;
    reset role;
    if private.publish_personality_claims(second_id,reply,rev,digest,'[]') is not true
    then raise exception 'Second report failed'; end if;
    update private.personality_claim_reports set origin_city='Setúbal',origin_country='PT' where user_id=second_id;
    select payload into strict page from api.personality_claim_review(reply);
    if (select payload-'countries' from api.memory_hometown()) is distinct from cleared
       or page->>'originSource' is distinct from 'cleared' or page->>'originCity' is not null
       or page->>'originCountry' is not null or page->>'originArt' is not null
       or exists(select from api.personality_origin_art(reply))
       or exists(select from private.lease_origin_art())
    then raise exception 'Cleared city came back'; end if;

    perform set_config('request.jwt.claim.sub',first_id::text,true);
    set local role authenticated;
    select payload into strict entry from api.save_memory_hometown('Xi’an','CN');
    if entry is distinct from corrected
       or (select payload-'countries' from api.memory_hometown()) is distinct from corrected
    then raise exception 'Correction failed to sync'; end if;
    reset role;
    if private.finish_origin_art(pending.ticket,'Late',png)
    then raise exception 'Withdrawn artwork published'; end if;
    select * into strict pending from private.lease_origin_art();
    if (pending.city,pending.country) is distinct from ('Xi’an'::text,'CN'::text)
       or not private.finish_origin_art(pending.ticket,'City Wall',png)
    then raise exception 'Wrong corrected edition'; end if;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originSource' is distinct from 'user' or page->>'originCity' is distinct from 'Xi’an'
       or page->>'originLandmark' is distinct from 'City Wall'
       or page->>'originArt' is distinct from replace(encode(png,'base64'),E'\n','')
       or (select payload from api.personality_origin_art(reply)) is distinct from
          (page-array['ready','unavailable','items'])
    then raise exception 'Corrected artwork failed'; end if;
    update private.personality_claim_reports set selection_version=null where user_id=first_id;
    if exists(select from api.personality_origin_art(reply))
       or (select payload->>'originCity' from api.personality_claim_review(reply)) is not null
       or exists(select from private.requested_origin_art)
       or (select payload-'countries' from api.memory_hometown()) is distinct from corrected
    then raise exception 'Report scope bypassed or correction lost'; end if;

    -- A disconnected import cannot leave an inferred row behind. Explicit
    -- choices survive disconnect and are removed only on account deletion.
    delete from private.memory_hometowns where user_id=second_id;
    update private.personality_claim_reports set origin_city='São Luís',origin_country='BR' where user_id=second_id;
    if not exists(select from private.memory_hometowns where user_id=second_id and source='inferred')
    then raise exception 'Missing inference fixture'; end if;
    delete from public.source_connections where user_id in (first_id,second_id) and source='chatgpt';
    if (select payload-'countries' from api.memory_hometown()) is distinct from corrected
       or exists(select from private.memory_hometowns where user_id=second_id)
    then raise exception 'Disconnect mishandled manual or inferred values'; end if;
    delete from auth.users where id in (first_id,second_id);
    if exists(select from private.memory_hometowns where user_id in (first_id,second_id))
    then raise exception 'Owner deletion left hometown behind'; end if;
end;
$test$;
rollback;
