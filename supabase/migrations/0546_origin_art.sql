-- Artwork is shared by place and edition. A person's request exists only while
-- their current, eligible report names that city and country together.
begin;
set local lock_timeout = '3s';

alter table private.personality_claim_reports
    add column if not exists origin_country text check (
        origin_country is null or
        (origin_city is not null and origin_country collate "C" ~ '^[A-Z]{2}$')
    );

create or replace function private.origin_art_style() returns text
language sql immutable parallel safe set search_path = '' as $$
    select 'origin-v1'::text
$$;
revoke all on function private.origin_art_style() from public, anon, authenticated, service_role;

-- Case and NFC spelling share an illustration. Distinct names, including
-- accents and internal punctuation, do not silently collapse into one city.
create table if not exists private.origin_art (
    style text not null,
    country text not null check (country collate "C" ~ '^[A-Z]{2}$'),
    city text not null check (char_length(city) between 1 and 64),
    city_key text generated always as (lower(normalize(city, NFC))) stored,
    primary key (style,country,city_key),
    ticket uuid unique,
    leased_until timestamptz,
    attempts integer not null default 1 check (attempts > 0),
    retry_at timestamptz,
    landmark text check (
        char_length(landmark) between 1 and 160 and landmark=btrim(landmark)
        and landmark ~ '[^[:space:]]' and landmark !~ U&'[[:cntrl:]\007F-\009F\2028\2029]'
    ),
    -- The worker decodes and checks the image. Require the finisher's exact
    -- PNG signature and 384 x 576 RGBA8 IHDR, image data and terminal IEND.
    png bytea check (
        octet_length(png) between 67 and 1048576
        and substring(png from 1 for 33) = decode(
            '89504e470d0a1a0a0000000d494844520000018000000240080600000084c7b196','hex')
        and position(decode('49444154','hex') in png)>33
        and substring(png from octet_length(png)-11) = decode('0000000049454e44ae426082','hex')
    ),
    check ((ticket is null) = (leased_until is null)),
    check ((png is null) = (landmark is null)),
    check ((png is null) = (retry_at is not null)),
    check (ticket is null or (png is null and retry_at >= leased_until))
);
alter table private.origin_art enable row level security;
revoke all on private.origin_art from public, anon, authenticated, service_role;

-- Scope checks use exactly the same input revision, receipt and selection as
-- the mobile review. This view records neither ownership nor a history of jobs.
create or replace view private.requested_origin_art with (security_invoker=true) as
    select r.origin_city as city, lower(normalize(r.origin_city, NFC)) as city_key,
           r.origin_country as country
      from private.personality_claim_reports r
      cross join lateral private.personality_review_scope(r.user_id,r.import_id) s
     where r.origin_country is not null
       and (r.revision,r.prediction_sha256)=(s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection();
revoke all on private.requested_origin_art from public, anon, authenticated, service_role;

-- Commit this transaction before generation. A conditional UPSERT on the
-- shared key keeps concurrent workers from earning two tickets for one print.
-- A provider can bill even if a bad result is rejected or a worker dies.
-- Allow at most three leases per edition, waiting 5 then 30 minutes after
-- failure or expiry. New reports never reset the shared budget. Exhausted
-- editions need operator intervention or a new style before trying again.
create or replace function private.lease_origin_art()
returns table(ticket uuid,city text,country text,style text)
language sql volatile security invoker set search_path = '' as $$
    with candidate as (
        select q.city,q.country
          from private.requested_origin_art q
          left join private.origin_art a
            on (a.style,a.country,a.city_key)=(private.origin_art_style(),q.country,q.city_key)
         where a.style is null or (a.attempts<3 and a.retry_at<=statement_timestamp())
         order by a.retry_at nulls first,q.country,q.city_key,q.city
         limit 1
    )
    insert into private.origin_art as a(style,country,city,ticket,leased_until,retry_at)
    select private.origin_art_style(),c.country,c.city,gen_random_uuid(),
           statement_timestamp()+interval '15 minutes', statement_timestamp()+interval '20 minutes'
      from candidate c
    on conflict (style,country,city_key) do update
       set ticket=excluded.ticket, leased_until=excluded.leased_until, attempts=a.attempts+1,
           retry_at=excluded.leased_until + interval '30 minutes'
     where a.attempts<3 and a.retry_at<=statement_timestamp()
    returning a.ticket,a.city,a.country,a.style
$$;

create or replace function private.fail_origin_art(p_ticket uuid)
returns boolean language sql volatile security invoker set search_path = '' as $$
    with failed as (
        update private.origin_art
           set ticket=null, leased_until=null, retry_at=clock_timestamp()+(retry_at-leased_until)
         where ticket=p_ticket and leased_until>clock_timestamp()
           and style=private.origin_art_style()
        returning 1
    )
    select exists(select from failed)
$$;

-- A worker can publish only into its own still-current lease. If every
-- requester withdrew in the meantime, discard the late result.
create or replace function private.finish_origin_art(p_ticket uuid,p_landmark text,p_png bytea)
returns boolean language sql volatile security invoker set search_path = '' as $$
    with finished as (
        update private.origin_art a
           set ticket=null, leased_until=null, retry_at=null, landmark=p_landmark, png=p_png
         where a.ticket=p_ticket and a.leased_until>clock_timestamp()
           and a.style=private.origin_art_style()
           and exists (select from private.requested_origin_art q
                        where (q.country,q.city_key)=(a.country,a.city_key))
        returning 1
    )
    select exists(select from finished)
$$;
revoke all on function private.lease_origin_art(), private.fail_origin_art(uuid),
    private.finish_origin_art(uuid,text,bytea) from public, anon, authenticated, service_role;

-- No public gallery or client-supplied city key. Keep the owner-only 0545
-- review contract and join only the selected edition on that exact report.
create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    with confirmations as materialized (
        select * from private.personality_confirmed_swipes(auth.uid())
    )
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'originCity',r.origin_city,'originCountry',r.origin_country,
        'originLandmark',a.landmark,'originArt',replace(encode(a.png,'base64'),E'\n',''),
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',coalesce(i.answer,case when f.question_id is not null then 'yes' end),
                'favourite',coalesce(f.favourite,false),'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count,'link_status',i.link_status,
                'memory_lists',coalesce(c.memory_lists,'[]'::jsonb),'evidence_score',c.evidence_score,
                'term_id',c.term_id,'term_label',c.term_label,'term_action',c.term_action
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
              left join confirmations f
                on (i.claim_id=f.question_id and i.original_import_id=f.import_id and i.receipt=f.receipt
                    or i.claim_id=f.claim_id and i.answer is null and i.correction is null and not i.edited)
               and not i.hidden
              left join private.personality_claims c
                on (c.user_id,c.claim_id,c.receipt)=(r.user_id,i.claim_id,i.receipt)
               and (i.original_import_id,i.revision,i.prediction_sha256)=
                   (r.import_id,r.revision,coalesce(c.memory_report_sha256,r.prediction_sha256))
               and i.correction is null
        ),'[]'::jsonb))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      left join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
      left join private.origin_art a
        on (a.style,a.country,a.city_key)=
           (private.origin_art_style(),r.origin_country,lower(normalize(r.origin_city, NFC)))
       and a.png is not null
$$;
revoke all on function api.personality_claim_review(uuid) from public,anon;
grant execute on function api.personality_claim_review(uuid) to authenticated;

-- A notebook waiting on the art needs no claim list or swipe history.
-- A current agreement returns one row (null art while pending). A missing,
-- replaced or stale agreement returns no row, even if an edition is cached.
create or replace function api.personality_origin_art(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'originCity',r.origin_city,'originCountry',r.origin_country,
        'originLandmark',a.landmark,'originArt',replace(encode(a.png,'base64'),E'\n',''))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
       and r.origin_country is not null
      left join private.origin_art a
        on (a.style,a.country,a.city_key)=
           (private.origin_art_style(),r.origin_country,lower(normalize(r.origin_city, NFC)))
       and a.png is not null
$$;
revoke all on function api.personality_origin_art(uuid) from public,anon,authenticated,service_role;
grant execute on function api.personality_origin_art(uuid) to authenticated;

notify pgrst, 'reload schema';
commit;
