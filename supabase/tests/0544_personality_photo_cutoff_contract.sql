-- Isolated owners, no file transfers or analysis. All fixtures roll back.
begin;
do $test$
declare
    me uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    ticket uuid := gen_random_uuid();
    first_file text := repeat('f',32)||'.jpg';
    second_file text := repeat('a',32)||'.jpg';
    late_file text := repeat('b',32)||'.jpg';
    foreign_file text := repeat('c',32)||'.jpg';
    hidden_file text := repeat('d',32)||'.jpg';
    payload jsonb := jsonb_build_object('selection','visible-library-v1',
        'visibility','visible-only-v1','photos_still_to_upload',0,'count',5,'photos',
        jsonb_build_array(jsonb_build_object('file',first_file,'kind','saved','city','Test'),
                          jsonb_build_object('file',second_file,'kind','captured'),
                          jsonb_build_object('file',late_file,'kind','saved'),
                          jsonb_build_object('file',foreign_file,'kind','saved'),
                          jsonb_build_object('file',hidden_file,'kind','saved','hidden',true)));
    empty_payload jsonb := payload||'{"photos":[],"count":0}';
    retry_payload jsonb := empty_payload;
    uploaded integer;
    snap record;
    rev text;
    digest text := repeat('e',64);
begin
    if has_function_privilege('anon','api.request_personality_analysis(uuid,jsonb)','execute')
       or has_table_privilege('authenticated','private.personality_photo_inputs','select')
       or has_table_privilege('authenticated','private.personality_photo_cutoffs','select')
    then raise exception 'Exposed photo cutoff'; end if;
    insert into auth.users(id,email) values
        (me,me::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values
        (me,'chatgpt'),(me,'photos'),(me,'apple_music');
    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',me||'/internal-import.json',me::text,'marker'),
        ('library-photos',me||'/'||first_file,me::text,'v1'),
        ('library-photos',me||'/'||second_file,me::text,'v2'),
        ('library-photos',me||'/'||hidden_file,me::text,'v3'),
        ('library-photos',other_id||'/'||foreign_file,other_id::text,'v4');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(me,'chatgpt','personality_v4','current','Synthetic',jsonb_build_object('import_id',ticket),now());
    perform set_config('request.jwt.claim.sub',me::text,true);

    -- There is no uploaded manifest and three requested files are ineligible.
    set local role authenticated;
    if api.request_personality_analysis(gen_random_uuid(),payload) is not false
       or api.request_personality_analysis(ticket,'{}') is not false
       or api.request_personality_analysis(ticket,null) is not false
       or api.request_personality_analysis(ticket,payload) is not true
    then raise exception 'Wrong request scope'; end if;
    reset role;
    select * into strict snap from private.personality_photo_cutoffs where user_id=me and import_id=ticket;
    if snap.versions<>jsonb_build_object(first_file,'v1',second_file,'v2')
       or snap.manifest->'photos'<>jsonb_build_array(payload#>'{photos,0}',payload#>'{photos,1}')
       or snap.manifest->>'count'<>'2' or snap.manifest->>'photos_still_to_upload'<>'0'
    then raise exception 'Wrong subset, ordering or metadata'; end if;
    select revision into strict rev from private.personality_jobs
     where user_id=me and ready_at<=now() and completed_at is null;
    update private.personality_jobs set story_phase=3 where user_id=me;

    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',me||'/'||late_file,me::text,'later'),
        ('library-photos',me||'/manifest-'||repeat('a',64)||'.json',me::text,'page'),
        ('library-photos',me||'/manifest.json',me::text,'index');
    update public.source_connections set record_count=5,last_distilled_at=clock_timestamp()
     where user_id=me and source='photos';
    if private.personality_revision(me)<>rev
       or api.request_personality_analysis(ticket,payload) is not true
       or api.request_personality_analysis(gen_random_uuid(),empty_payload) is not false
       or not exists (select from api.personality_story_status(ticket) where phase=3 and revision=rev)
    then raise exception 'An upload or invalid request restarted analysis'; end if;

    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(me,'chatgpt','personality_result','current',jsonb_build_object('import_id',ticket,
           'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=clock_timestamp() where user_id=me;
    insert into private.personality_claim_reports(user_id,import_id,revision,prediction_sha256,selection_version)
    values(me,ticket,rev,digest,private.personality_card_selection());
    update storage.objects set version='late-again' where name=me||'/'||late_file;
    if api.request_personality_analysis(ticket,empty_payload) is not true
       or api.request_personality_analysis(ticket,null) is not true
       or api.request_personality_analysis(ticket) is not true
       or not exists (select from api.personality_story_status(ticket) where completed and revision=rev)
    then raise exception 'Late uploads or retries invalidated a completed run'; end if;

    update storage.objects set version='replacement' where name=me||'/'||first_file;
    update storage.objects set name=me||'/gone' where name=me||'/'||second_file;
    if private.personality_revision(me)=rev or exists (
            select from api.personality_story_status(ticket) where completed)
       or api.request_personality_analysis(ticket,payload) is not true
    then raise exception 'A replaced photo could still be published'; end if;
    select * into strict snap from private.personality_photo_cutoffs where user_id=me;
    if snap.manifest<>empty_payload or snap.versions<>'{}'
       or not exists (select from private.personality_jobs where user_id=me and revision<>rev
                      and story_phase=1 and completed_at is null)
    then raise exception 'A replacement or late image entered the snapshot'; end if;
    rev := private.personality_revision(me);
    update public.source_connections set last_distilled_at=clock_timestamp()
     where user_id=me and source='apple_music';
    if rev=private.personality_revision(me) then raise exception 'Changes to another source ignored'; end if;

    delete from public.source_connections where user_id=me and source='photos';
    if api.request_personality_analysis(ticket,payload) is not true
       or exists (select from private.personality_photo_inputs where user_id=me)
    then raise exception 'Disconnected Photos still eligible'; end if;
    insert into public.source_connections(user_id,source) values(me,'photos');
    if api.request_personality_analysis(ticket,empty_payload) is not true
    then raise exception 'Empty connected Photos rejected'; end if;
    if not exists (select from private.personality_photo_cutoffs where user_id=me and manifest=empty_payload)
    then raise exception 'Empty connected Photos blocked handoff'; end if;
    rev := private.personality_revision(me);
    if api.request_personality_analysis(ticket,payload) is not true or private.personality_revision(me)<>rev
    then raise exception 'An empty cutoff grew on retry'; end if;

    -- Reopening during each refill can resubmit a larger set of upload receipts.
    -- Even the last partial batch must leave the original analysis running.
    update private.personality_jobs set story_phase=3 where user_id=me;
    foreach uploaded in array array[64,128,192,256,320,384,448,500] loop
        insert into storage.objects(bucket_id,name,owner_id,version)
        select 'library-photos',me||'/'||lpad(to_hex(i),32,'0')||'.jpg',me::text,'v'||i
          from generate_series((retry_payload->>'count')::int+1,uploaded) i;
        update public.source_connections set record_count=uploaded,last_distilled_at=clock_timestamp()
         where user_id=me and source='photos';
        select empty_payload||jsonb_build_object('count',uploaded,'photos',jsonb_agg(
                   jsonb_build_object('file',lpad(to_hex(i),32,'0')||'.jpg','kind','captured') order by i))
          into retry_payload from generate_series(1,uploaded) i;
        set local role authenticated;
        if api.request_personality_analysis(ticket,retry_payload) is not true
           or api.request_personality_analysis(ticket,null) is not true
           or not exists (select from api.personality_story_status(ticket)
                           where revision=rev and phase=3 and not completed)
        then raise exception 'Analysis changed at % uploaded photos',uploaded; end if;
        reset role;
    end loop;

    ticket := gen_random_uuid();
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values(me,'chatgpt','personality_v4','current','New',jsonb_build_object('import_id',ticket),
           now(),clock_timestamp()+interval '1 second');
    if api.request_personality_analysis(ticket,payload) is not true
    then raise exception 'New import rejected'; end if;
    if not exists (select from private.personality_photo_cutoffs where user_id=me and import_id=ticket
            and versions=jsonb_build_object(first_file,'replacement',late_file,'late-again'))
    then raise exception 'New import failed to take its own cutoff'; end if;
    delete from public.source_connections where user_id=me and source='chatgpt';
    if exists (select from private.personality_photo_inputs where user_id=me)
    then raise exception 'Personality disconnect kept private photo metadata'; end if;
end;
$test$;

-- A trusted upgrade pins the original export without republishing a
-- completed one-argument job. Only that exact evidence keeps its old ID.
do $test$
declare
    me uuid := gen_random_uuid();
    ticket uuid := gen_random_uuid();
    image text := repeat('a',32)||'.jpg';
    photo jsonb := jsonb_build_object('file',image,'kind','saved');
    late jsonb := jsonb_build_object('file',repeat('b',32)||'.jpg','kind','saved');
    rev text;
    digest text := repeat('e',64);
    finished timestamptz;
begin
    insert into auth.users(id,email) values(me,me::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(me,'chatgpt'),(me,'photos');
    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',me||'/internal-import.json',me::text,'marker'),
        ('library-photos',me||'/manifest.json',me::text,'flat'),
        ('library-photos',me||'/'||image,me::text,'v1');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(me,'chatgpt','personality_v4','current','Synthetic',jsonb_build_object('import_id',ticket),now());
    perform set_config('request.jwt.claim.sub',me::text,true);
    if api.request_personality_analysis(ticket) is not true
       or exists (select from private.personality_photo_inputs where user_id=me)
    then raise exception 'Expected a pre-cutoff job'; end if;
    insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
    values(me,'chatgpt','personality_result','current',
           jsonb_build_object('import_id',ticket,'prediction_sha256',digest),now());
    update private.personality_jobs set completed_at=clock_timestamp(),story_phase=4
     where user_id=me returning revision,completed_at into strict rev,finished;
    insert into private.personality_claim_reports(user_id,import_id,revision,prediction_sha256,selection_version)
    values(me,ticket,rev,digest,private.personality_card_selection());
    if not exists (select from api.personality_story_status(ticket) where completed and revision=rev)
    then raise exception 'Original job invalid before upgrade'; end if;

    insert into private.personality_photo_inputs(user_id,import_id) values(me,ticket);
    insert into private.personality_photo_items(user_id,ordinal,object_name,version,photo,fingerprint)
    values(me,1,me||'/'||image,'v1',photo,
           encode(sha256(convert_to(jsonb_build_array(photo,'v1')::text,'UTF8')),'hex'));
    update private.personality_photo_inputs set old_revision=rev,cutoff_revision=private.personality_revision(me)
     where user_id=me;
    insert into storage.objects(bucket_id,name,owner_id,version) values
        ('library-photos',me||'/'||(late->>'file'),me::text,'v2'),
        ('library-photos',me||'/manifest-'||repeat('c',64)||'.json',me::text,'page');
    update storage.objects set version='paged' where name=me||'/manifest.json';
    update public.source_connections set record_count=2,last_distilled_at=clock_timestamp()
     where user_id=me and source='photos';
    if api.request_personality_analysis(ticket,jsonb_build_object('visibility','visible-only-v1',
           'selection','visible-library-v1','count',2,'photos',jsonb_build_array(photo,late))) is not true
       or api.request_personality_analysis(ticket,null) is not true
       or not exists (select from api.personality_story_status(ticket) where revision=rev and completed and phase=4)
       or not exists (select from private.personality_jobs where user_id=me and completed_at=finished)
       or not exists (select from private.personality_photo_cutoffs where user_id=me
                        and versions=jsonb_build_object(image,'v1'))
    then raise exception 'Upgrade or late uploads changed a completed job'; end if;

    insert into public.source_connections(user_id,source) values(me,'apple_music');
    if private.personality_revision(me)=rev or exists (select from api.personality_story_status(ticket) where completed)
    then raise exception 'Upgraded job ignored a new source'; end if;
    delete from public.source_connections where user_id=me and source='apple_music';
    if private.personality_revision(me)<>rev then raise exception 'Could not restore original inputs'; end if;
    update storage.objects set version='replacement' where name=me||'/'||image;
    if private.personality_revision(me)=rev or exists (select from api.personality_story_status(ticket) where completed)
    then raise exception 'Upgraded job ignored a replaced original'; end if;
end;
$test$;

-- 500 is a transport page size. Eleven fixture pages deliberately exceed
-- five MiB in aggregate; they must never be sent as one RPC argument.
do $test$
declare
    me uuid := gen_random_uuid();
    other_id uuid := gen_random_uuid();
    ticket uuid := gen_random_uuid();
    abandoned uuid := gen_random_uuid();
    snapshot uuid := gen_random_uuid();
    descriptor jsonb := jsonb_build_object('selection','visible-library-v1',
        'visibility','visible-only-v1','snapshot_id',snapshot,'page_count',11,'count',5001);
    one_photo jsonb := '[{"file":"00000000000000000000000000000001.jpg","kind":"saved"}]';
    batch jsonb;
    flat jsonb;
    payload_bytes bigint := 0;
    rev text;
begin
    if has_function_privilege('anon','api.stage_personality_photo_page(uuid,uuid,integer,jsonb)','execute')
       or has_table_privilege('authenticated','private.personality_photo_pages','select')
       or has_table_privilege('authenticated','private.personality_photo_items','insert')
       or has_table_privilege('authenticated','private.current_personality_photos','select')
    then raise exception 'Staged or pinned metadata exposed'; end if;

    insert into auth.users(id,email) values
        (me,me::text||'@example.invalid'),(other_id,other_id::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(me,'chatgpt');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(me,'chatgpt','personality_v4','current','Synthetic',jsonb_build_object('import_id',ticket),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',me||'/internal-import.json',me::text,'marker');
    perform set_config('request.jwt.claim.sub',me::text,true);
    if api.stage_personality_photo_page(ticket,snapshot,0,one_photo) is not false
    then raise exception 'Staged without Photos permission'; end if;
    insert into public.source_connections(user_id,source) values(me,'photos');
    perform set_config('request.jwt.claim.sub',other_id::text,true);
    if api.stage_personality_photo_page(ticket,snapshot,0,one_photo) is not false
    then raise exception 'Another account staged this import'; end if;
    perform set_config('request.jwt.claim.sub',me::text,true);
    select jsonb_agg(jsonb_build_object('file',lpad(to_hex(i),32,'0')||'.jpg'))
        into batch from generate_series(1,501) i;
    set local role authenticated;
    if api.stage_personality_photo_page(gen_random_uuid(),snapshot,0,one_photo) is not false
       or api.stage_personality_photo_page(ticket,snapshot,-1,one_photo) is not false
       or api.stage_personality_photo_page(ticket,snapshot,1,one_photo) is not false
       or api.stage_personality_photo_page(ticket,snapshot,0,batch) is not false
       or api.stage_personality_photo_page(ticket,snapshot,0,'[]') is not false
    then raise exception 'Accepted invalid stage'; end if;
    flat := jsonb_build_array(jsonb_build_object('file',one_photo#>>'{0,file}','city',repeat('X',5*1024*1024)));
    if api.stage_personality_photo_page(ticket,snapshot,0,flat) is not false
       or api.request_personality_analysis(ticket,(descriptor-'snapshot_id'-'page_count')||
           jsonb_build_object('count',1,'photos',flat)) is not false
    then raise exception 'Accepted an oversized transfer'; end if;
    flat := null;
    if api.stage_personality_photo_page(ticket,abandoned,0,one_photo) is not true
       or api.stage_personality_photo_page(ticket,abandoned,1,batch-0) is not true
       or api.request_personality_analysis(ticket,descriptor||jsonb_build_object(
          'snapshot_id',abandoned,'page_count',2,'count',501)) is not false
    then raise exception 'Accepted a short nonfinal page'; end if;
    reset role;

    insert into storage.objects(bucket_id,name,owner_id,version)
    select 'library-photos',me||'/'||lpad(to_hex(i),32,'0')||'.jpg',me::text,'v'||i
      from generate_series(1,5001) i;
    for part in 0..10 loop
        select jsonb_agg(jsonb_build_object('file',lpad(to_hex(i),32,'0')||'.jpg','kind','saved',
                                           'city',repeat('X',1024)) order by i)
          into batch from generate_series(part*500+1,least(5001,(part+1)*500)) i;
        payload_bytes := payload_bytes+octet_length(batch::text);
        set local role authenticated;
        if api.stage_personality_photo_page(ticket,snapshot,part,batch) is not true
        then raise exception 'Rejected valid page %',part; end if;
        if part=0 then
            if api.stage_personality_photo_page(ticket,snapshot,0,batch) is not true
               or api.stage_personality_photo_page(ticket,snapshot,0,one_photo) is not false
               or api.stage_personality_photo_page(ticket,abandoned,1,one_photo) is not false
               or api.request_personality_analysis(ticket,descriptor) is not false
            then raise exception 'Page conflict, partial finalization or stale page'; end if;
        end if;
        reset role;
    end loop;
    if payload_bytes<=5*1024*1024 or exists (select from private.personality_jobs where user_id=me)
       or exists (select from private.personality_photo_pages where user_id=me and snapshot_id<>snapshot)
    then raise exception 'Staging started analysis early or retained a previous attempt'; end if;
    set local role authenticated;
    if api.request_personality_analysis(ticket,descriptor||'{"page_count":10}') is not false
       or api.request_personality_analysis(ticket,descriptor||'{"count":5000}') is not false
       or api.request_personality_analysis(ticket,descriptor||'{"photos":[]}') is not false
       or api.request_personality_analysis(ticket,descriptor) is not true
    then raise exception 'Incorrect finalization of paged input'; end if;
    reset role;
    if exists (select from private.personality_photo_pages where user_id=me)
       or not exists (select from private.personality_photo_cutoffs where user_id=me
         and manifest->>'count'='5001' and manifest#>>'{photos,500,file}'=lpad(to_hex(501),32,'0')||'.jpg'
         and manifest#>>'{photos,5000,file}'=lpad(to_hex(5001),32,'0')||'.jpg'
         and versions->>(lpad(to_hex(5001),32,'0')||'.jpg')='v5001')
    then raise exception 'Wrong ordered contents or leftover staging rows'; end if;

    select revision into strict rev from private.personality_jobs where user_id=me;
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',me||'/'||lpad(to_hex(5002),32,'0')||'.jpg',me::text,'later');
    if api.stage_personality_photo_page(ticket,abandoned,0,one_photo) is not true
       or api.request_personality_analysis(ticket,descriptor) is not true
       or api.request_personality_analysis(ticket,null) is not true
    then raise exception 'Could not retry pinned request'; end if;
    if private.personality_revision(me)<>rev
       or exists (select from private.personality_photo_pages where user_id=me)
       or (select count(*) from private.personality_photo_items where user_id=me)<>5001
    then raise exception 'Late page or upload changed the cutoff'; end if;

    ticket := gen_random_uuid();
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values(me,'chatgpt','personality_v4','current','Replacement',jsonb_build_object('import_id',ticket),
           now(),clock_timestamp()+interval '1 second');
    if api.stage_personality_photo_page(ticket,snapshot,0,one_photo) is not true
    then raise exception 'New import could not stage'; end if;
    ticket := gen_random_uuid();
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at,distilled_at)
    values(me,'chatgpt','personality_v4','current','Next',jsonb_build_object('import_id',ticket),
           now(),clock_timestamp()+interval '2 seconds');
    if exists (select from private.personality_photo_pages where user_id=me)
    then raise exception 'Abandoned import retained metadata'; end if;
    if api.stage_personality_photo_page(ticket,snapshot,0,one_photo) is not true
    then raise exception 'Restart could not stage'; end if;
    delete from public.source_connections where user_id=me and source='photos';
    if exists (select from private.personality_photo_pages where user_id=me)
       or exists (select from private.personality_photo_items where user_id=me)
    then raise exception 'Disconnect left staged or frozen photo rows'; end if;
    insert into public.source_connections(user_id,source) values(me,'photos');
    select (descriptor-'snapshot_id'-'page_count')||jsonb_build_object('count',5002,'photos',
           jsonb_agg(jsonb_build_object('file',lpad(to_hex(i),32,'0')||'.jpg','kind','saved') order by i))
      into flat from generate_series(1,5002) i;
    if api.request_personality_analysis(ticket,flat) is not true
    then raise exception 'Small flat body incorrectly capped at 500'; end if;
    if (select count(*) from private.personality_photo_items where user_id=me)<>5002
    then raise exception 'Flat snapshot truncated'; end if;
end;
$test$;
rollback;
