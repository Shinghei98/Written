-- Hometown is an owner-only biography field. It never creates a claim, a
-- swipe, a public profile field or a new Personality analysis.
begin;
set local lock_timeout = '3s';

-- The same IANA iso3166.tab data as the worker (ISO 3166-1 alpha-2).
-- The city is free text. No landmark catalogue or city list governs saves.
create or replace function private.hometown_countries()
returns text[] language sql immutable parallel safe set search_path = '' as $$
    select string_to_array(
            'AD AE AF AG AI AL AM AO AQ AR AS AT AU AW AX AZ BA BB BD BE BF BG BH BI BJ BL BM BN BO BQ ' ||
            'BR BS BT BV BW BY BZ CA CC CD CF CG CH CI CK CL CM CN CO CR CU CV CW CX CY CZ DE DJ DK DM ' ||
            'DO DZ EC EE EG EH ER ES ET FI FJ FK FM FO FR GA GB GD GE GF GG GH GI GL GM GN GP GQ GR GS ' ||
            'GT GU GW GY HK HM HN HR HT HU ID IE IL IM IN IO IQ IR IS IT JE JM JO JP KE KG KH KI KM KN ' ||
            'KP KR KW KY KZ LA LB LC LI LK LR LS LT LU LV LY MA MC MD ME MF MG MH MK ML MM MN MO MP MQ ' ||
            'MR MS MT MU MV MW MX MY MZ NA NC NE NF NG NI NL NO NP NR NU NZ OM PA PE PF PG PH PK PL PM ' ||
            'PN PR PS PT PW PY QA RE RO RS RU RW SA SB SC SD SE SG SH SI SJ SK SL SM SN SO SR SS ST SV ' ||
            'SX SY SZ TC TD TF TG TH TJ TK TL TM TN TO TR TT TV TW TZ UA UG UM US UY UZ VA VC VE VG VI ' ||
            'VN VU WF WS YE YT ZA ZM ZW',
            ' ')
$$;
revoke all on function private.hometown_countries() from public, anon, authenticated, service_role;

create or replace function private.valid_hometown(city text, country text)
returns boolean language sql immutable strict parallel safe set search_path = '' as $$
    select char_length(city) between 1 and 64
       -- PostgreSQL [:alpha:] omits e.g. Thai tone marks and Indic viramas.
       -- Strip marks for this check only. Preserve the complete name in storage.
       -- Generated from contiguous Unicode 15.0.0 Mn/Mc/Me ranges with
       -- Python unicodedata.category(chr(codepoint)).startswith('M').
       and left(city,1) collate pg_catalog.pg_c_utf8 ~ '^[[:alpha:]]$'
       and regexp_replace(city collate pg_catalog.pg_c_utf8,
        U&'[\0300-\036F\0483-\0489\0591-\05BD\05BF\05C1-\05C2\05C4-\05C5\05C7\0610-\061A\064B-\065F' ||
        U&'\0670\06D6-\06DC\06DF-\06E4\06E7-\06E8\06EA-\06ED\0711\0730-\074A\07A6-\07B0\07EB-\07F3\07FD' ||
        U&'\0816-\0819\081B-\0823\0825-\0827\0829-\082D\0859-\085B\0898-\089F\08CA-\08E1\08E3-\0903' ||
        U&'\093A-\093C\093E-\094F\0951-\0957\0962-\0963\0981-\0983\09BC\09BE-\09C4\09C7-\09C8' ||
        U&'\09CB-\09CD\09D7\09E2-\09E3\09FE\0A01-\0A03\0A3C\0A3E-\0A42\0A47-\0A48\0A4B-\0A4D\0A51' ||
        U&'\0A70-\0A71\0A75\0A81-\0A83\0ABC\0ABE-\0AC5\0AC7-\0AC9\0ACB-\0ACD\0AE2-\0AE3\0AFA-\0AFF' ||
        U&'\0B01-\0B03\0B3C\0B3E-\0B44\0B47-\0B48\0B4B-\0B4D\0B55-\0B57\0B62-\0B63\0B82\0BBE-\0BC2' ||
        U&'\0BC6-\0BC8\0BCA-\0BCD\0BD7\0C00-\0C04\0C3C\0C3E-\0C44\0C46-\0C48\0C4A-\0C4D\0C55-\0C56' ||
        U&'\0C62-\0C63\0C81-\0C83\0CBC\0CBE-\0CC4\0CC6-\0CC8\0CCA-\0CCD\0CD5-\0CD6\0CE2-\0CE3\0CF3' ||
        U&'\0D00-\0D03\0D3B-\0D3C\0D3E-\0D44\0D46-\0D48\0D4A-\0D4D\0D57\0D62-\0D63\0D81-\0D83\0DCA' ||
        U&'\0DCF-\0DD4\0DD6\0DD8-\0DDF\0DF2-\0DF3\0E31\0E34-\0E3A\0E47-\0E4E\0EB1\0EB4-\0EBC\0EC8-\0ECE' ||
        U&'\0F18-\0F19\0F35\0F37\0F39\0F3E-\0F3F\0F71-\0F84\0F86-\0F87\0F8D-\0F97\0F99-\0FBC\0FC6' ||
        U&'\102B-\103E\1056-\1059\105E-\1060\1062-\1064\1067-\106D\1071-\1074\1082-\108D\108F' ||
        U&'\109A-\109D\135D-\135F\1712-\1715\1732-\1734\1752-\1753\1772-\1773\17B4-\17D3\17DD' ||
        U&'\180B-\180D\180F\1885-\1886\18A9\1920-\192B\1930-\193B\1A17-\1A1B\1A55-\1A5E\1A60-\1A7C\1A7F' ||
        U&'\1AB0-\1ACE\1B00-\1B04\1B34-\1B44\1B6B-\1B73\1B80-\1B82\1BA1-\1BAD\1BE6-\1BF3\1C24-\1C37' ||
        U&'\1CD0-\1CD2\1CD4-\1CE8\1CED\1CF4\1CF7-\1CF9\1DC0-\1DFF\20D0-\20F0\2CEF-\2CF1\2D7F\2DE0-\2DFF' ||
        U&'\302A-\302F\3099-\309A\A66F-\A672\A674-\A67D\A69E-\A69F\A6F0-\A6F1\A802\A806\A80B\A823-\A827' ||
        U&'\A82C\A880-\A881\A8B4-\A8C5\A8E0-\A8F1\A8FF\A926-\A92D\A947-\A953\A980-\A983\A9B3-\A9C0\A9E5' ||
        U&'\AA29-\AA36\AA43\AA4C-\AA4D\AA7B-\AA7D\AAB0\AAB2-\AAB4\AAB7-\AAB8\AABE-\AABF\AAC1\AAEB-\AAEF' ||
        U&'\AAF5-\AAF6\ABE3-\ABEA\ABEC-\ABED\FB1E\FE00-\FE0F\FE20-\FE2F\+0101FD\+0102E0' ||
        U&'\+010376-\+01037A\+010A01-\+010A03\+010A05-\+010A06\+010A0C-\+010A0F\+010A38-\+010A3A' ||
        U&'\+010A3F\+010AE5-\+010AE6\+010D24-\+010D27\+010EAB-\+010EAC\+010EFD-\+010EFF' ||
        U&'\+010F46-\+010F50\+010F82-\+010F85\+011000-\+011002\+011038-\+011046\+011070' ||
        U&'\+011073-\+011074\+01107F-\+011082\+0110B0-\+0110BA\+0110C2\+011100-\+011102' ||
        U&'\+011127-\+011134\+011145-\+011146\+011173\+011180-\+011182\+0111B3-\+0111C0' ||
        U&'\+0111C9-\+0111CC\+0111CE-\+0111CF\+01122C-\+011237\+01123E\+011241\+0112DF-\+0112EA' ||
        U&'\+011300-\+011303\+01133B-\+01133C\+01133E-\+011344\+011347-\+011348\+01134B-\+01134D' ||
        U&'\+011357\+011362-\+011363\+011366-\+01136C\+011370-\+011374\+011435-\+011446\+01145E' ||
        U&'\+0114B0-\+0114C3\+0115AF-\+0115B5\+0115B8-\+0115C0\+0115DC-\+0115DD\+011630-\+011640' ||
        U&'\+0116AB-\+0116B7\+01171D-\+01172B\+01182C-\+01183A\+011930-\+011935\+011937-\+011938' ||
        U&'\+01193B-\+01193E\+011940\+011942-\+011943\+0119D1-\+0119D7\+0119DA-\+0119E0\+0119E4' ||
        U&'\+011A01-\+011A0A\+011A33-\+011A39\+011A3B-\+011A3E\+011A47\+011A51-\+011A5B' ||
        U&'\+011A8A-\+011A99\+011C2F-\+011C36\+011C38-\+011C3F\+011C92-\+011CA7\+011CA9-\+011CB6' ||
        U&'\+011D31-\+011D36\+011D3A\+011D3C-\+011D3D\+011D3F-\+011D45\+011D47\+011D8A-\+011D8E' ||
        U&'\+011D90-\+011D91\+011D93-\+011D97\+011EF3-\+011EF6\+011F00-\+011F01\+011F03' ||
        U&'\+011F34-\+011F3A\+011F3E-\+011F42\+013440\+013447-\+013455\+016AF0-\+016AF4' ||
        U&'\+016B30-\+016B36\+016F4F\+016F51-\+016F87\+016F8F-\+016F92\+016FE4\+016FF0-\+016FF1' ||
        U&'\+01BC9D-\+01BC9E\+01CF00-\+01CF2D\+01CF30-\+01CF46\+01D165-\+01D169\+01D16D-\+01D172' ||
        U&'\+01D17B-\+01D182\+01D185-\+01D18B\+01D1AA-\+01D1AD\+01D242-\+01D244\+01DA00-\+01DA36' ||
        U&'\+01DA3B-\+01DA6C\+01DA75\+01DA84\+01DA9B-\+01DA9F\+01DAA1-\+01DAAF\+01E000-\+01E006' ||
        U&'\+01E008-\+01E018\+01E01B-\+01E021\+01E023-\+01E024\+01E026-\+01E02A\+01E08F' ||
        U&'\+01E130-\+01E136\+01E2AE\+01E2EC-\+01E2EF\+01E4EC-\+01E4EF\+01E8D0-\+01E8D6' ||
        U&'\+01E944-\+01E94A\+0E0100-\+0E01EF]', '', 'g') ~ '^[[:alpha:]]([[:alpha:] .’''-]*[[:alpha:]])?$'
       and lower(city) not in ('city','unknown','unsure','unclear','none','undetermined',
                               'not sure','not known','not provided')
       and country = any(private.hometown_countries())
$$;
revoke all on function private.valid_hometown(text,text) from public, anon, authenticated, service_role;

-- The nullable second FK makes inferred values follow the connection on
-- disconnect. An explicit edit or clear belongs to the account alone.
create table if not exists private.memory_hometowns (
    user_id uuid primary key references auth.users(id) on delete cascade,
    city text,
    country text,
    inferred_from text check (inferred_from='chatgpt'),
    source text generated always as (
        case when city is null then 'cleared'
             when inferred_from is null then 'user' else 'inferred' end
    ) stored,
    check ((city is null and country is null and inferred_from is null)
        or (city is not null and country is not null and private.valid_hometown(city,country))),
    foreign key (user_id,inferred_from) references public.source_connections(user_id,source) on delete cascade
);
alter table private.memory_hometowns enable row level security;
revoke all on private.memory_hometowns from public, anon, authenticated, service_role;

create or replace function api.memory_hometown()
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('city',h.city,'country',h.country,'source',coalesce(h.source,'empty'),
                              'countries',private.hometown_countries())
      from (select auth.uid() as id) me
      left join private.memory_hometowns h on h.user_id=me.id
     where me.id is not null
$$;

create or replace function api.save_memory_hometown(p_city text, p_country text)
returns table (payload jsonb) language plpgsql volatile security definer set search_path = '' as $$
declare
    who uuid := auth.uid();
    name text := regexp_replace(btrim(normalize(p_city, NFKC)), ' +', ' ', 'g');
    code text := upper(btrim(p_country) collate "C");
begin
    if who is null then
        raise exception 'Sign in to edit your hometown' using errcode='42501';
    end if;
    -- Both arguments must be explicitly null to clear the field.
    if (p_city is not null or p_country is not null) and private.valid_hometown(name,code) is not true then
        raise exception 'Enter a city and country or territory' using errcode='22023';
    end if;
    return query
        insert into private.memory_hometowns as h(user_id,city,country)
             values(who,name,code)
        on conflict (user_id) do update
            set city=excluded.city, country=excluded.country, inferred_from=null
        returning jsonb_build_object('city',h.city,'country',h.country,'source',h.source);
end;
$$;
revoke all on function api.memory_hometown(), api.save_memory_hometown(text,text)
    from public, anon, authenticated, service_role;
grant execute on function api.memory_hometown(), api.save_memory_hometown(text,text) to authenticated;

-- Use exactly the same signed receipt and current selection as the review.
-- A partial, stale or invalid guess must never block publishing a valid deck.
create or replace view private.agreed_hometowns with (security_invoker=true) as
    select r.user_id,r.origin_city as city,r.origin_country as country,r.source as inferred_from
      from private.personality_claim_reports r
      cross join lateral private.personality_review_scope(r.user_id,r.import_id) s
     where (r.revision,r.prediction_sha256)=(s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
       and private.valid_hometown(r.origin_city,r.origin_country);
revoke all on private.agreed_hometowns from public, anon, authenticated, service_role;

-- Both the backfill and future reports can fill only a never-set row.
-- An explicit save wins in either order, including when racing publication.
create or replace function private.fill_memory_hometown()
returns trigger language plpgsql security invoker set search_path = '' as $$
begin
    insert into private.memory_hometowns(user_id,city,country,inferred_from)
        select user_id,city,country,inferred_from from private.agreed_hometowns where user_id=new.user_id
    on conflict (user_id) do nothing;
    return null;
end;
$$;
revoke all on function private.fill_memory_hometown() from public, anon, authenticated, service_role;
create or replace trigger fill_memory_hometown
    after insert or update of origin_city,origin_country on private.personality_claim_reports
    for each row when (new.origin_country is not null) execute function private.fill_memory_hometown();

insert into private.memory_hometowns(user_id,city,country,inferred_from)
    select user_id,city,country,inferred_from from private.agreed_hometowns
on conflict (user_id) do nothing;

-- Respect an explicit clear even if the report still contains an earlier
-- guess. Only 0545's older city-only reports need a label fallback.
create or replace view private.report_hometowns with (security_invoker=true) as
    select r.user_id,r.import_id,r.revision,r.prediction_sha256,r.selection_version,
           case when h.user_id is null and r.origin_country is null then r.origin_city
                else h.city end as origin_city,
           h.country as origin_country,
           coalesce(h.source,case when r.origin_city is not null and r.origin_country is null
                                  then 'inferred' else 'empty' end) as origin_source
      from private.personality_claim_reports r
      left join private.memory_hometowns h using(user_id);
revoke all on private.report_hometowns from public, anon, authenticated, service_role;

-- The queue, the initial review and later polls resolve the same choice.
-- A changed or cleared hometown also withdraws the previous artwork request.
create or replace view private.requested_origin_art with (security_invoker=true) as
    select r.origin_city as city, lower(normalize(r.origin_city, NFC)) as city_key,
           r.origin_country as country
      from private.report_hometowns r
      cross join lateral private.personality_review_scope(r.user_id,r.import_id) s
     where r.origin_country is not null
       and (r.revision,r.prediction_sha256)=(s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection();
revoke all on private.requested_origin_art from public, anon, authenticated, service_role;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    with confirmations as materialized (
        select * from private.personality_confirmed_swipes(auth.uid())
    )
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'originSource',coalesce(r.origin_source,'empty'),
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
      left join private.report_hometowns r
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
-- A current hometown returns one row (null art while pending). A missing,
-- cleared or stale origin returns no row, even if an edition is cached.
create or replace function api.personality_origin_art(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'originSource',r.origin_source,
        'originCity',r.origin_city,'originCountry',r.origin_country,
        'originLandmark',a.landmark,'originArt',replace(encode(a.png,'base64'),E'\n',''))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      join private.report_hometowns r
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
