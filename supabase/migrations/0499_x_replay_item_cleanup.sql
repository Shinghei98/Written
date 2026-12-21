-- X returns notices for individual IDs. Keep unrelated records, record the
-- action, and keep the counters in sync. The caller never supplies an owner.
begin;
alter table private.x_replay_invalidations
    add column action text check (action in ('delete', 'rehydrate', 'scrub_geo')),
    add column reason text check (reason ~ '^[a-z_]{1,48}$');

-- Same references as the ingest function in 0490, at item granularity.
create function private.x_item_refs(endpoint text, item jsonb)
returns table(posts text[], users text[])
language sql immutable set search_path = pg_catalog as $$
    select case when endpoint = 'following' then '{}'::text[] else array(
        select distinct id from (
            select item->>'id' as id
            union all select item->>'conversation_id'
            union all select jsonb_path_query(item, '$.referenced_posts[*].id') #>> '{}'
            union all select jsonb_path_query(item, '$.referenced_tweets[*].id') #>> '{}'
            union all select jsonb_path_query(item, '$.edit_history_post_ids[*]') #>> '{}'
            union all select jsonb_path_query(item, '$.edit_history_tweet_ids[*]') #>> '{}'
            union all select jsonb_path_query(item, '$.attachments.media_source_tweet_id[*]') #>> '{}'
        ) refs where id ~ '^[0-9]{1,25}$'
    ) end, case when endpoint = 'following' then array[item->>'id'] else array(
        select distinct id from unnest(array[item->>'author_id', item->>'in_reply_to_user_id']) as ids(id)
         where id ~ '^[0-9]{1,25}$'
    ) end
$$;
revoke all on function private.x_item_refs(text,jsonb) from public, anon, authenticated;

create function public.apply_x_replay_notices(p_notices jsonb)
returns bigint language plpgsql security definer set search_path = pg_catalog as $$
declare
    archive record;
    page record;
    drop_posts text[];
    drop_users text[];
    scrub_posts text[];
    kept jsonb;
    retained integer;
    touched bigint := 0;
begin
    if jsonb_typeof(p_notices) is distinct from 'array' or exists (
        select from jsonb_array_elements(p_notices) n
         where coalesce(n->>'id','') !~ '^[0-9]{1,25}$'
            or coalesce(n->>'kind','') not in ('post','x_user')
            or coalesce(n->>'action','') not in ('delete','rehydrate','scrub_geo')
            or (n->>'kind' = 'x_user' and n->>'action' <> 'delete')
    ) then raise exception 'Invalid X notice'; end if;

    perform pg_advisory_xact_lock(490, 1);
    -- A removal wins over a location-only change in the same batch.
    with notices as (
        select distinct on (v.kind, v.id) v.*
          from jsonb_to_recordset(p_notices) v(kind text, id text, action text, reason text)
         order by v.kind, v.id, case v.action when 'delete' then 1 when 'rehydrate' then 2 else 3 end
    ), recorded as (
        insert into private.x_replay_invalidations(kind,subject_id,invalidated_at,action,reason)
        select kind,id,statement_timestamp(),action,reason from notices
        on conflict(kind,subject_id) do update
           set invalidated_at=greatest(private.x_replay_invalidations.invalidated_at,excluded.invalidated_at),
               action=excluded.action, reason=excluded.reason
        returning kind,subject_id,action
    )
    select coalesce(array_agg(subject_id) filter (where kind='post' and action<>'scrub_geo'),'{}'),
           coalesce(array_agg(subject_id) filter (where kind='x_user'),'{}'),
           coalesce(array_agg(subject_id) filter (where action='scrub_geo'),'{}')
      into drop_posts,drop_users,scrub_posts from recorded;

    for archive in
        select a.* from public.x_replay_archives a
         where a.account_id = any(drop_users) or exists (
            select from public.x_replay_archive_pages p where p.user_id=a.user_id and p.run_id=a.run_id
               and (p.x_post_ids && (drop_posts || scrub_posts) or p.x_user_ids && drop_users))
    loop
        touched := touched + 1;
        if archive.account_id = any(drop_users) then
            delete from public.x_replay_archives where user_id=archive.user_id and run_id=archive.run_id;
            insert into private.x_replay_invalidations(kind,subject_id)
            values ('run', archive.run_id::text) on conflict do nothing;
            update public.source_connections set record_count=0
             where user_id=archive.user_id and source='twitter';
            continue;
        end if;
        for page in
            select p.* from public.x_replay_archive_pages p
             where p.user_id=archive.user_id and p.run_id=archive.run_id
               and (p.x_post_ids && (drop_posts || scrub_posts) or p.x_user_ids && drop_users)
        loop
            -- Remove a stale revision until a fresh capture obtains the edited
            -- text. References to withdrawn material leave with the item.
            select coalesce(jsonb_agg(case when refs.posts && scrub_posts
                        then v.item - 'geo' - 'coordinates' - 'place' - 'place_id'
                        else v.item end order by v.pos), '[]')
              into kept
              from jsonb_array_elements(page.raw_body::jsonb->'data') with ordinality v(item,pos)
              cross join lateral private.x_item_refs(page.endpoint,v.item) refs
             where not (refs.posts && drop_posts or refs.users && drop_users);
            -- Rebuild affected pages from surviving items. Old expansions,
            -- cursors, errors and response metadata must not reintroduce IDs.
            update public.x_replay_archive_pages p
               set item_count = jsonb_array_length(kept),
                   raw_body = jsonb_build_object('data',kept,'meta',
                              jsonb_build_object('result_count',jsonb_array_length(kept)))::text,
                   x_post_ids = array(select distinct unnest(refs.posts)
                             from jsonb_array_elements(kept) v(item)
                             cross join lateral private.x_item_refs(page.endpoint,v.item) refs),
                   x_user_ids = array(select archive.account_id union
                             select unnest(refs.users) from jsonb_array_elements(kept) v(item)
                             cross join lateral private.x_item_refs(page.endpoint,v.item) refs)
             where p.user_id=page.user_id and p.run_id=page.run_id
               and p.endpoint=page.endpoint and p.page_number=page.page_number;
        end loop;

        if archive.report is not null then
            update public.x_replay_archives a set report=jsonb_set(archive.report,'{outcomes}',(
                select jsonb_agg(jsonb_set(o.item,'{items}',to_jsonb(coalesce((
                    select sum(p.item_count) from public.x_replay_archive_pages p
                     where p.user_id=archive.user_id and p.run_id=archive.run_id
                       and p.endpoint=o.item->>'endpoint'),0))) order by o.pos)
                from jsonb_array_elements(archive.report->'outcomes') with ordinality o(item,pos)))
            where a.user_id=archive.user_id and a.run_id=archive.run_id;
            select coalesce(sum(item_count),0) into retained from public.x_replay_archive_pages
             where user_id=archive.user_id and run_id=archive.run_id;
            update public.source_connections set record_count=retained
             where user_id=archive.user_id and source='twitter' and last_distilled_at=archive.captured_at;
        end if;
    end loop;
    return touched;
end;
$$;
revoke all on function public.apply_x_replay_notices(jsonb) from public,anon,authenticated;
grant execute on function public.apply_x_replay_notices(jsonb) to service_role;

-- Compatibility during rollout. Old callers supply IDs without action details.
create or replace function public.purge_x_replay_matches(p_post_ids text[], p_user_ids text[])
returns bigint language sql security definer set search_path = pg_catalog as $$
    select public.apply_x_replay_notices(coalesce(jsonb_agg(
        jsonb_build_object('kind',kind,'id',id,'action','delete')), '[]')) from (
        select 'post' as kind,id from unnest(p_post_ids) as p(id)
        union all select 'x_user',id from unnest(p_user_ids) as u(id)
    ) v where id ~ '^[0-9]{1,25}$'
$$;
revoke all on function public.purge_x_replay_matches(text[],text[]) from public,anon,authenticated;
grant execute on function public.purge_x_replay_matches(text[],text[]) to service_role;

-- Older cleanups left a connection marker after the archive was removed.
update public.source_connections c set record_count=0
 where c.source='twitter' and c.record_count>0
   and not exists (select from public.x_replay_archives a where a.user_id=c.user_id);
commit;
