-- Disposable database only. No calls to X. All fixture rows roll back.
begin;
do $test$
declare
    person uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    capture uuid := gen_random_uuid();
    second_capture uuid := gen_random_uuid();
    stamp timestamptz := now() - interval '5 minutes';
    payload jsonb;
    header jsonb;
    outcome jsonb;
    saved_body jsonb;
    n integer;
begin
    if has_function_privilege('authenticated','public.apply_x_replay_notices(jsonb)','execute')
       or has_function_privilege('anon','public.apply_x_replay_notices(jsonb)','execute')
       or not has_function_privilege('service_role','public.apply_x_replay_notices(jsonb)','execute')
    then raise exception 'wrong permissions'; end if;
    insert into auth.users(id,email) select id,id::text||'@example.invalid' from unnest(array[person,other]) t(id);
    insert into public.source_connections (user_id,source,last_distilled_at,record_count)
    values (person,'twitter',stamp,7),(other,'twitter',stamp,1);
    insert into public.x_replay_archives(user_id,run_id,captured_at,account_id,username,report)
    values (person,capture,stamp,'98011','fixture', '{"outcomes":[
        {"endpoint":"likes","items":4,"pages":1,"reasons":[]},
        {"endpoint":"bookmarks","items":1,"pages":1,"reasons":[]},
        {"endpoint":"authored","items":1,"pages":1,"reasons":[]},
        {"endpoint":"following","items":1,"pages":1,"reasons":[]}]}'),
           (other,second_capture,stamp,'98012','fixture2','{"outcomes":[{"endpoint":"likes","items":1}]}');
    payload := '{"data":[
      {"id":"99001","author_id":"98021","text":"remove this"},
      {"id":"99002","author_id":"98022","text":"keep this","geo":{"place_id":"X"}},
      {"id":"99003","author_id":"98023","text":"stale revision"},
      {"id":"99004","author_id":"98024","text":"unrelated"}],
      "includes":{"tweets":[{"id":"99001","text":"remove this"}]},"meta":{"result_count":4}}';
    insert into public.x_replay_archive_pages values
      (person,capture,'likes',1,4,payload::text,
        array['99001','99002','99003','99004'],array['98011','98021','98022','98023','98024']),
      (person,capture,'bookmarks',1,1,'{"data":[{"id":"99005","referenced_tweets":[{"id":"99001"}]}]}',
        array['99005','99001'],array['98011']),
      (person,capture,'authored',1,1,'{"data":[{"id":"99006","text":"untouched"}]}',
        array['99006'],array['98011']),
      (person,capture,'following',1,1,'{"data":[{"id":"98026","name":"Studio"}]}',
        '{}',array['98011','98026']),
      (other,second_capture,'likes',1,1,'{"data":[{"id":"99007"}]}',array['99007'],array['98012']);

    select public.apply_x_replay_notices('[
      {"kind":"post","id":"99001","action":"delete","reason":"protected"},
      {"kind":"post","id":"99002","action":"scrub_geo","reason":"geo_scrubbed"},
      {"kind":"post","id":"99003","action":"rehydrate","reason":"tweet_edited"}
    ]') into n;
    if n<>1 or (select record_count from public.source_connections where user_id=person and source='twitter')<>4
       or (select record_count from public.source_connections where user_id=other and source='twitter')<>1
       or not exists (select from public.x_replay_archive_pages where user_id=other and item_count=1)
       or not exists (select from public.x_replay_archive_pages where user_id=person and endpoint='authored'
                      and raw_body like '%untouched%')
       or not exists (select from public.x_replay_archive_pages where user_id=person and endpoint='bookmarks'
                      and item_count=0 and x_post_ids='{}' and raw_body not like '%99001%')
       or not exists (select from private.x_replay_invalidations where kind='post' and subject_id='99003'
                      and action='rehydrate' and reason='tweet_edited')
    then raise exception 'cross-account, reference or count failure'; end if;

    select p.raw_body::jsonb into strict saved_body from public.x_replay_archive_pages p
     where p.user_id=person and p.endpoint='likes' and p.item_count=2 and p.x_post_ids @> array['99002','99004']
       and not p.x_post_ids && array['99001','99003'] and p.x_user_ids @> array['98011','98022','98024']
       and not p.x_user_ids && array['98021','98023'];
    if saved_body::text ~ 'remove this|stale revision|place_id|geo' or saved_body#>>'{data,0,text}'<>'keep this'
       or saved_body#>>'{data,1,text}'<>'unrelated'
    then raise exception 'location-only action or edited item failure'; end if;
    select report into strict outcome from public.x_replay_archives where user_id=person;
    if outcome#>>'{outcomes,0,items}' is distinct from '2' or outcome#>>'{outcomes,1,items}' is distinct from '0'
    then raise exception 'stale report'; end if;
    perform public.purge_x_replay_matches(array['99001'],array['98026']);
    if (select record_count from public.source_connections where user_id=person and source='twitter')<>3
       or not exists(select from public.x_replay_archive_pages where user_id=person and endpoint='following'
                     and item_count=0 and x_user_ids=array['98011'])
    then raise exception 'follow cleanup or retry failure'; end if;

    perform set_config('request.jwt.claim.sub',person::text,true);
    perform set_config('request.jwt.claims',json_build_object('sub',person,'role','authenticated')::text,true);
    update private.x_replay_config set enabled=true where id;
    if exists(select from information_schema.columns where table_schema='private'
              and table_name='x_replay_config' and column_name='compliance_url') then
        update private.x_replay_config set compliance_url='https://test.supabase.co/functions/v1/x-replay-compliance' where id;
    end if;
    header := jsonb_build_object('runID',capture,'capturedAt',stamp,'accountID','98011','username','fixture');
    begin
        perform public.ingest_x_replay_entry(jsonb_build_object('capture',header,'page',
            jsonb_build_object('endpoint','likes','number',1,'count',4,'body',payload::text)));
        raise exception 'stale page restored';
    exception when sqlstate 'PT410' then null;
    end;
    perform public.purge_x_replay_matches('{}',array['98011']);
    if exists(select from public.x_replay_archive_pages where user_id=person)
       or (select record_count from public.source_connections where user_id=person and source='twitter')<>0
       or not exists(select from public.x_replay_archives where user_id=other)
    then raise exception 'account-level removal failure';end if;
end;
$test$;

-- A notice about one endpoint must not discard other endpoints. This
-- independent fixture intentionally contains no overlapping references.
do $example$
declare
    person uuid := gen_random_uuid();
    capture uuid := gen_random_uuid();
    notices jsonb;
begin
    insert into auth.users(id,email) values(person,person::text||'@example.invalid');
    insert into public.source_connections(user_id,source,last_distilled_at,record_count)
        values(person,'twitter',now(),133);
    insert into public.x_replay_archives(user_id,run_id,captured_at,account_id,username,report)
        values(person,capture,now(),'98760','fixture3','{"outcomes":[
            {"endpoint":"likes","items":86},{"endpoint":"bookmarks","items":4},
            {"endpoint":"authored","items":26},{"endpoint":"following","items":17}]}');
    insert into public.x_replay_archive_pages
        select person,capture,ep,1,n,jsonb_build_object('data',
            jsonb_agg(jsonb_build_object('id',i::text) order by i))::text,
            case when ep='following' then '{}' else array_agg(i::text) end,
            case when ep='following' then array_agg(i::text)||array['98760'] else array['98760'] end
        from (values ('likes',86,11000),('bookmarks',4,12000),('authored',26,13000),
                     ('following',17,14000)) s(ep,n,base)
        cross join lateral generate_series(base+1,base+n) i group by ep,n;
    select jsonb_agg(jsonb_build_object('kind','post','id',i::text,'action','delete'))
        into notices from generate_series(13001,13026) i;
    perform public.apply_x_replay_notices(notices);
    if (select record_count from public.source_connections where user_id=person and source='twitter') is distinct from 107
       or (select sum(item_count) from public.x_replay_archive_pages where user_id=person) is distinct from 107::bigint
       or not exists(select from public.x_replay_archive_pages where user_id=person and endpoint='authored'
                     and item_count=0 and x_post_ids='{}')
    then raise exception 'dropped unrelated records';end if;
end;
$example$;
rollback;
