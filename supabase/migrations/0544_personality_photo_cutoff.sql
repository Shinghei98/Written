-- Pin the confirmed, visible photos at the first accepted analysis request.
-- A retry can arrive with a larger library. It must reuse the original set.
begin;
set local lock_timeout = '3s';

create table private.personality_photo_inputs (
    user_id uuid primary key,
    import_id uuid not null,
    source text not null default 'chatgpt' check (source='chatgpt'),
    photo_source text not null default 'photos' check (photo_source='photos'),
    -- Only a verified pre-cutoff receipt may carry its existing revision
    -- across the change in digest format. New requests leave both null.
    old_revision text,
    cutoff_revision text,
    check ((old_revision is null) = (cutoff_revision is null)),
    check (old_revision ~ '^[0-9a-f]{64}$' and cutoff_revision ~ '^[0-9a-f]{64}$'),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade,
    foreign key (user_id,photo_source) references public.source_connections(user_id,source) on delete cascade
);
alter table private.personality_photo_inputs enable row level security;
revoke all on private.personality_photo_inputs from public,anon,authenticated,service_role;

-- Store each frozen object version once. Revision checks only need the
-- fingerprints of rows still present. Only the worker needs the full JSON.
create table private.personality_photo_items (
    user_id uuid not null references private.personality_photo_inputs(user_id) on delete cascade,
    ordinal bigint not null,
    object_name text not null,
    version text not null,
    photo jsonb not null,
    fingerprint text not null,
    primary key (user_id,ordinal)
);
alter table private.personality_photo_items enable row level security;
revoke all on private.personality_photo_items from public,anon,authenticated,service_role;

-- Store full paths at admission so joins use Storage's (bucket_id,name)
-- index. A folder rotation deletes the owning connections and their cutoff.
create view private.current_personality_photos as
select i.* from private.personality_photo_items i
  join storage.objects o on o.bucket_id='library-photos' and o.name=i.object_name
   and o.owner_id=i.user_id::text and o.version::text=i.version;
revoke all on private.current_personality_photos from public,anon,authenticated,service_role;

create view private.personality_photo_cutoffs as
select p.user_id,p.import_id,
       jsonb_build_object('selection','visible-library-v1','visibility','visible-only-v1',
                          'photos_still_to_upload',0,'count',jsonb_array_length(live.photos),
                          'photos',live.photos) as manifest,
       live.versions
  from private.personality_photo_inputs p
 cross join lateral (
     select coalesce(jsonb_agg(i.photo order by i.ordinal),'[]') as photos,
            coalesce(jsonb_object_agg(i.photo->>'file',i.version),'{}') as versions
       from private.current_personality_photos i where i.user_id=p.user_id
 ) live;
revoke all on private.personality_photo_cutoffs from public,anon,authenticated,service_role;

-- Keep the digest for existing requests, including the original paged
-- manifest contract. For a cutoff, only that snapshot supplies photo data.
create or replace function private.personality_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    with cutoff as materialized (
        select f.user_id,f.old_revision,f.cutoff_revision from private.personality_photo_inputs f
         where f.user_id=p_owner and exists (
             select from public.summary_distilled_records d
              where d.user_id=p_owner and d.source='chatgpt' and d.data_type='personality_v4'
                and d.item_id='current' and d.removed_at is null
                and d.extra->>'import_id'=f.import_id::text
         )
    ), photo_scope as materialized (
        select 1 where not exists (select from cutoff) and exists (
            select from public.source_connections c where c.user_id = p_owner and c.source = 'photos'
        )
    ), published_index as materialized (
        select o.name, o.version from private.current_import_objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name = p_owner::text || '/manifest.json'
           and exists (
               select from private.current_import_objects p
                where p.bucket_id = 'library-photos'
                  and p.name like p_owner::text || '/manifest-%'
                  and p.name ~ ('^' || p_owner::text || '/manifest-[0-9a-f]{64}[.]json$')
                  and p.created_at <= o.updated_at
           )
    ), objects as (
        select name, version from published_index
        union all
        select p_owner::text || '/cutoff',encode(sha256(convert_to(
            coalesce((select string_agg(i.fingerprint,'' order by i.ordinal)
                        from private.current_personality_photos i where i.user_id=f.user_id),''),
            'UTF8')),'hex') from cutoff f
        union all
        select p_owner::text || '/recall-consent.json',o.version from storage.objects o
         where o.bucket_id='library-photos' and o.name=private.import_storage_root(p_owner)||'/recall-consent.json'
        union all
        select o.name, o.version from private.current_import_objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name like p_owner::text || '/%'
           and o.name ~ ('^' || p_owner::text || '/[0-9a-f]{32}[.]jpg$')
    ), computed as (
    select encode(sha256(convert_to(
        jsonb_build_array(
        (select jsonb_agg(case when c.source='photos' and exists (select from cutoff)
              then to_jsonb(c) - 'user_id' - 'last_distilled_at' - 'record_count'
              else to_jsonb(c) - 'user_id' end order by c.source collate "C")
           from public.source_connections c
          where c.user_id = p_owner and c.source <> 'user'),
        (select jsonb_agg(jsonb_build_array(p.run_id, p.endpoint, p.page_number, p.item_count,
                    encode(sha256(convert_to(p.raw_body, 'UTF8')), 'hex'))
                    order by p.endpoint collate "C", p.page_number)
           from public.x_replay_archive_pages p
           join public.x_replay_archives a using (user_id, run_id)
           join public.source_connections c on c.user_id = a.user_id and c.source = 'twitter'
          where a.user_id = p_owner and a.report is not null and a.captured_at = c.last_distilled_at),
        -- Hash each prefix separately so no one JSON value needs to contain
        -- the full camera roll. Keep the original digest for flat manifests.
        case when exists (select from published_index) then (
            select jsonb_agg(jsonb_build_array(part, digest) order by part collate "C")
              from (
                  select left(split_part(o.name, '/', 2), 2) as part,
                         encode(sha256(convert_to(jsonb_agg(jsonb_build_array(o.name, o.version)
                             order by o.name collate "C")::text, 'UTF8')), 'hex') as digest
                    from objects o group by 1
              ) as prefixes
        ) else (
            select jsonb_agg(jsonb_build_array(o.name, o.version) order by o.name collate "C")
              from objects o
        ) end
    )::text, 'UTF8')), 'hex') as revision
    )
    -- Changing any selected file, consent or other source still invalidates
    -- the receipt. Additional photos are outside this import's evidence.
    select coalesce(c.old_revision, d.revision)
      from computed d left join cutoff c on c.cutoff_revision=d.revision
$$;

-- Reuse 0542's enrollment and withdrawal checks for each page. Computing
-- the full evidence revision belongs to admission, never to page staging.
create function private.active_personality_reply(p_owner uuid,p_import_id uuid)
returns table (fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select r.extra->>'prediction_sha256'
      from public.summary_distilled_records d
      join public.source_connections c using (user_id,source)
      left join public.summary_distilled_records r
        on r.user_id=d.user_id and r.source=d.source and r.data_type='personality_result'
       and r.item_id='current' and r.removed_at is null and r.extra->>'import_id'=p_import_id::text
       and coalesce(r.extra->>'provider','chatgpt')=coalesce(d.extra->>'provider','chatgpt')
       and r.extra->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
     where private.profile_test_eligible(p_owner)
       and exists (select from storage.objects where bucket_id='library-photos'
                   and name=private.import_storage_root(p_owner)||'/internal-import.json')
       and d.user_id=p_owner and d.source='chatgpt' and d.data_type='personality_v4' and d.item_id='current'
       and d.removed_at is null and d.extra->>'import_id'=p_import_id::text
       and p_import_id<>'00000000-0000-0000-0000-000000000000'
       and coalesce(d.extra->>'provider','chatgpt') in ('chatgpt','claude','gemini')
       and coalesce(d.extra->>'lifecycle_state','active')='active'
       and not exists (select from jsonb_each_text(d.extra) as f(k,v)
            where f.k in ('synthetic','is_synthetic','excluded','is_excluded','removed','revoked',
                          'deleted','removed_at','removed_by_user','revoked_at','excluded_at','deleted_at')
              and lower(trim(f.v)) not in ('0','','false','none'))
$$;
revoke all on function private.active_personality_reply(uuid,uuid) from public,anon,authenticated,service_role;
create or replace function private.active_personality_input(p_owner uuid,p_import_id uuid)
returns table (input_revision text,fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select private.personality_revision(p_owner),r.fingerprint
      from private.active_personality_reply(p_owner,p_import_id) r
$$;

-- One uncommitted snapshot per account. Only page 0 can supersede it.
-- Both source FKs remove interrupted transfers at disconnect.
create table private.personality_photo_pages (
    user_id uuid not null,
    import_id uuid not null,
    snapshot_id uuid not null,
    page integer not null check (page>=0),
    photos jsonb not null,
    n integer generated always as (jsonb_array_length(photos)) stored check (n between 1 and 500),
    source text not null default 'chatgpt' check (source='chatgpt'),
    photo_source text not null default 'photos' check (photo_source='photos'),
    primary key (user_id,page),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade,
    foreign key (user_id,photo_source) references public.source_connections(user_id,source) on delete cascade
);
alter table private.personality_photo_pages enable row level security;
revoke all on private.personality_photo_pages from public,anon,authenticated,service_role;

create function private.discard_superseded_photo_pages() returns trigger
language plpgsql security definer set search_path = '' as $$
begin
    delete from private.personality_photo_pages where user_id=new.user_id
       and (new.removed_at is not null or import_id::text is distinct from new.extra->>'import_id');
    return new;
end;
$$;
revoke all on function private.discard_superseded_photo_pages() from public,anon,authenticated,service_role;
create trigger discard_superseded_photo_pages after insert on public.distilled_records
    for each row when (new.source='chatgpt' and new.data_type='personality_v4' and new.item_id='current')
    execute function private.discard_superseded_photo_pages();

create function api.stage_personality_photo_page(p_import_id uuid,p_snapshot_id uuid,p_page integer,p_photos jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    me uuid := auth.uid();
begin
    if me is null or p_import_id is null or p_snapshot_id is null or p_page is null or p_page<0
       or jsonb_typeof(p_photos) is distinct from 'array' then return false; end if;
    if jsonb_array_length(p_photos) not between 1 and 500 or octet_length(p_photos::text)>5*1024*1024
    then return false; end if;

    perform from public.source_connections where user_id=me and source='chatgpt' for update;
    if not found then return false; end if;
    perform from public.source_connections where user_id=me and source='photos' for key share;
    if not found or not exists (select from private.active_personality_reply(me,p_import_id))
    then return false; end if;
    if exists (select from private.personality_photo_inputs where user_id=me and import_id=p_import_id)
    then return true; end if;

    if p_page=0 then
        delete from private.personality_photo_pages where user_id=me
           and (import_id,snapshot_id)<>(p_import_id,p_snapshot_id);
    elsif not exists (select from private.personality_photo_pages
                       where user_id=me and page=0 and import_id=p_import_id and snapshot_id=p_snapshot_id)
    then return false; end if;

    insert into private.personality_photo_pages(user_id,import_id,snapshot_id,page,photos)
        values(me,p_import_id,p_snapshot_id,p_page,p_photos) on conflict do nothing;
    return found or exists (select from private.personality_photo_pages where user_id=me
         and import_id=p_import_id and snapshot_id=p_snapshot_id and page=p_page and photos=p_photos);
end;
$$;
revoke all on function api.stage_personality_photo_page(uuid,uuid,integer,jsonb) from public,anon,authenticated,service_role;
grant execute on function api.stage_personality_photo_page(uuid,uuid,integer,jsonb) to authenticated;

-- The one-argument request stays available to existing clients. Both use
-- the same eligibility, queue, retry and publication machinery.
create function api.request_personality_analysis(p_import_id uuid,p_photo_manifest jsonb)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    me uuid := auth.uid();
    root text;
    pages bigint;
    total bigint;
    last_page integer;
    short_page integer;
begin
    if me is null or p_import_id is null then return false; end if;
    perform from public.source_connections where user_id=me and source='chatgpt' for update;
    if not found then return false; end if;
    -- Preserve a valid older job on upgrade. If it has already been
    -- invalidated, the next request can establish its first cutoff.
    perform from public.source_connections where user_id=me and source='photos' for key share;
    if not found
       or exists (select from private.personality_photo_inputs where user_id=me and import_id=p_import_id)
       or exists (select from private.personality_jobs where user_id=me and import_id=p_import_id
                   and revision=private.personality_revision(me))
    then
        if not private.enqueue_personality_analysis(me,p_import_id) then return false; end if;
        delete from private.personality_photo_pages where user_id=me;
        return true;
    end if;

    if p_photo_manifest->>'visibility' is distinct from 'visible-only-v1'
       or p_photo_manifest->>'selection' is distinct from 'visible-library-v1'
       or octet_length(p_photo_manifest::text)>5*1024*1024 then return false; end if;
    if p_photo_manifest ? 'photos' then
        if jsonb_typeof(p_photo_manifest->'photos') is distinct from 'array'
           or p_photo_manifest ?| array['snapshot_id','page_count'] then return false; end if;
    else
        -- The primary key guarantees unique nonnegative page numbers.
        -- count=max+1 proves continuity, including the first page.
        select count(*),sum(n),max(page),min(page) filter (where n<500)
          into pages,total,last_page,short_page from private.personality_photo_pages
         where user_id=me and import_id=p_import_id
           and snapshot_id::text=lower(p_photo_manifest->>'snapshot_id');
        if pages=0 or last_page<>pages-1 or short_page<last_page
           or p_photo_manifest->'count' is distinct from to_jsonb(total)
           or p_photo_manifest->'page_count' is distinct from to_jsonb(pages)
        then return false; end if;
    end if;

    -- Locking the connection above prevents competing stage/finalize calls.
    -- Freeze in one database snapshot. Never append to an admitted input.
    root := private.import_storage_root(me)||'/';
    delete from private.personality_photo_inputs where user_id=me;
    insert into private.personality_photo_inputs(user_id,import_id) values(me,p_import_id);
    with parts as (
        select 0 as page,p_photo_manifest->'photos' as photos where p_photo_manifest ? 'photos'
        union all
        select page,photos from private.personality_photo_pages
         where user_id=me and import_id=p_import_id and not (p_photo_manifest ? 'photos')
           and snapshot_id::text=lower(p_photo_manifest->>'snapshot_id')
    ), candidates as (
        select page::bigint*500+seq as pos,photo,count(*) over (partition by photo->>'file') as copies
          from parts cross join lateral jsonb_array_elements(photos) with ordinality t(photo,seq)
    )
    insert into private.personality_photo_items(user_id,ordinal,object_name,version,photo,fingerprint)
    select me,r.pos,o.name,o.version,r.photo,
           encode(sha256(convert_to(jsonb_build_array(r.photo,o.version)::text,'UTF8')),'hex')
      from candidates r
      join storage.objects o on o.bucket_id='library-photos' and o.owner_id=me::text
       and o.name=root||(r.photo->>'file') and o.version is not null
     where r.copies=1 and r.photo->>'file' ~ '^[0-9a-f]{32}[.]jpg$'
       and not (r.photo ?| array['hidden','isHidden','is_hidden','extra','metadata']);
    delete from private.personality_photo_pages where user_id=me;

    -- An ineligible or stale request must roll back the candidate cutoff
    -- along with it. Keep eligibility in the existing enqueue function.
    if private.enqueue_personality_analysis(me,p_import_id) then return true; end if;
    raise sqlstate 'P0544' using message='Ineligible import';
exception when sqlstate 'P0544' then return false;
end;
$$;
revoke all on function api.request_personality_analysis(uuid,jsonb) from public,anon,authenticated,service_role;
grant execute on function api.request_personality_analysis(uuid,jsonb) to authenticated;
notify pgrst,'reload schema';
commit;
