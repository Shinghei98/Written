-- The stamp belongs to the owner's current report, even with an empty deck.
begin;
set local lock_timeout = '3s';
do $test$
declare
    who uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    digest text := repeat('a',64);
    city text := 'São João del-Rei';
    invalid text;
    page jsonb;
begin
    if has_function_privilege('anon','api.personality_claim_review(uuid)','execute')
       or has_column_privilege('authenticated','private.personality_claim_reports','origin_city','select')
       or has_column_privilege('authenticated','private.personality_claim_reports','origin_city','update')
    then raise exception 'Origin accessible outside owner review'; end if;

    insert into auth.users(id,email) values
        (who,who::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt');
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    set constraints all immediate;
    if api.request_personality_analysis(reply) is not true then raise exception 'No test job'; end if;
    select revision into strict rev from private.personality_jobs where user_id=who;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(who,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',reply,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=who;
    perform set_config('written.card_selection',private.personality_card_selection(),true);

    if private.publish_personality_claims(who,reply,rev,digest,'[]') is not true
    then raise exception 'Empty review publication failed'; end if;
    foreach invalid in array array['',' ',' Leading','Trailing ',E'Line\nbreak',E'In\tline',U&'\3000City',
                                   U&'City\00A0',repeat('市',65)] loop
        begin
            update private.personality_claim_reports set origin_city=invalid where user_id=who;
            raise exception 'Invalid city accepted';
        exception when check_violation then null;
        end;
    end loop;
    update private.personality_claim_reports set origin_city=repeat('市',64) where user_id=who;
    update private.personality_claim_reports set origin_city=city
     where (user_id,import_id,revision,prediction_sha256)=(who,reply,rev,digest);

    set local role authenticated;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCity' is distinct from city or page->>'ready' is distinct from 'true'
       or page->'items' is distinct from '[]'::jsonb
    then raise exception 'Stamp missing from owner review or created a claim'; end if;
    if exists(select from api.personality_claim_review(gen_random_uuid()))
    then raise exception 'Wrong import accepted'; end if;
    perform set_config('request.jwt.claim.sub',other_id::text,true);
    if exists(select from api.personality_claim_review(reply))
    then raise exception 'Review visible to another owner'; end if;
    reset role;
    perform set_config('request.jwt.claim.sub',who::text,true);

    update private.personality_claim_reports set revision=repeat('b',64) where user_id=who;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCity' is not null or page->>'unavailable' is distinct from 'true'
    then raise exception 'Stale revision visible'; end if;
    update private.personality_claim_reports set revision=rev,prediction_sha256=repeat('c',64) where user_id=who;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCity' is not null or page->>'unavailable' is distinct from 'true'
    then raise exception 'Stale receipt visible'; end if;
    update private.personality_claim_reports set prediction_sha256=digest,selection_version=null where user_id=who;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'originCity' is not null or page->>'unavailable' is distinct from 'true'
    then raise exception 'Withdrawn report visible'; end if;
    update private.personality_claim_reports set selection_version=private.personality_card_selection() where user_id=who;
    if (select payload->>'originCity' from api.personality_claim_review(reply)) is distinct from city
    then raise exception 'Lost current report before replacement'; end if;

    if private.publish_personality_claims(who,reply,rev,digest,'[]',array['E1']) is not true
    then raise exception 'Corrected review publication failed'; end if;
    select payload into strict page from api.personality_claim_review(reply);
    if page->>'ready' is distinct from 'true' or page->'originCity' is distinct from 'null'::jsonb
       or page->'items' is distinct from '[]'::jsonb
    then raise exception 'Same-digest replacement retained old agreement'; end if;

    update private.personality_claim_reports set origin_city=city where user_id=who;
    delete from public.source_connections where user_id=who and source='chatgpt';
    if exists(select from private.personality_claim_reports where user_id=who)
       or exists(select from api.personality_claim_review(reply))
    then raise exception 'Disconnect retained stamp'; end if;
end;
$test$;
rollback;
