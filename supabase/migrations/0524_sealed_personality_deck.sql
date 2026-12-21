-- Stop the previous worker before cutover. Source investigations stay with
-- the worker. Only its completed, full-revision result can own a deck.
begin;
set local lock_timeout = '3s';

-- 0521 checks this stamp for every writer, including empty projections.
-- Prior receipts keep their original generation. Never upgrade them in place.
create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-11'::text
$$;

drop trigger if exists activate_staged_personality_previews on public.distilled_records;
drop trigger if exists forget_staged_personality_source on public.source_connections;
drop function if exists private.activate_staged_personality_previews();
drop function if exists private.forget_staged_personality_source();
drop function if exists private.activate_personality_previews(uuid,uuid);
drop function if exists private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text);
drop function if exists private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb);
drop function if exists private.personality_preview_versions(uuid,uuid);
drop function if exists private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb);
drop function if exists private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb,text[]);
drop function if exists private.bind_personality_preview(uuid,uuid,text,jsonb);
drop function if exists private.personality_receipt_json(jsonb);

-- Input triggers existed solely to invalidate staged packets. Keep 0519's
-- independent @feedback generation, aliases, edits and all response history.
do $retire$
declare t text;
begin
    -- An unfinished pre-cutover request may have been started automatically.
    -- Require a fresh readiness request from the phone, once at cutover.
    if to_regclass('private.personality_staged_previews') is not null then
        delete from private.personality_jobs where completed_at is null;
    end if;
    foreach t in array array['distilled_records','x_replay_archives','x_replay_archive_pages'] loop
        execute format('drop trigger if exists personality_inputs_insert on public.%I',t);
        execute format('drop trigger if exists personality_inputs_update on public.%I',t);
        execute format('drop trigger if exists personality_inputs_delete on public.%I',t);
    end loop;
end;
$retire$;
drop function if exists private.touch_personality_inputs();
drop function if exists private.invalidate_personality_source(uuid,text);
drop function if exists private.personality_source_version(uuid,text[]);
drop table if exists private.personality_staged_previews;
drop table if exists private.personality_preview_refreshes;

-- Withdraw pre-cutover projections, including unreachable rows. Answers,
-- original receipts and edits survive. A prior seal never becomes a new deck.
delete from private.personality_card_policies
 where selection_version is distinct from private.personality_card_selection()
    or prediction_sha256 is null;
delete from private.personality_questions q
 where q.answer is null and q.neutral_at is null
   and (q.prediction_sha256 is null or q.provenance->>'stage' is distinct from 'sealed'
        or not exists (select from private.personality_card_policies p
                        where (p.user_id,p.question_id)=(q.user_id,q.question_id)));
delete from private.personality_question_evidence e
 where not exists (select from private.personality_questions q
                    where (q.user_id,q.import_id,q.question_id,q.provenance->>'receipt')=
                          (e.user_id,e.import_id,e.question_id,e.receipt))
   and not exists (select from private.personality_response_history h
                    where (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')=
                          (e.user_id,e.import_id,e.question_id,e.receipt));
alter table private.personality_card_policies drop column if exists preview_override,
    alter column prediction_sha256 set not null;

-- Use the same full-snapshot digest as 0503. There is no partial revision.
create or replace function private.personality_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    with photo_scope as materialized (
        select 1 where exists (
            select from public.source_connections c where c.user_id = p_owner and c.source = 'photos'
        )
    ), published_index as materialized (
        select o.name, o.version from storage.objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name = p_owner::text || '/manifest.json'
           and exists (
               select from storage.objects p
                where p.bucket_id = 'library-photos'
                  and p.name like p_owner::text || '/manifest-%'
                  and p.name ~ ('^' || p_owner::text || '/manifest-[0-9a-f]{64}[.]json$')
                  and p.created_at <= o.updated_at
           )
    ), objects as (
        select name, version from published_index
        union all
        select o.name, o.version from storage.objects o
         where o.bucket_id = 'library-photos' and o.name = p_owner::text || '/recall-consent.json'
        union all
        select o.name, o.version from storage.objects o
         where exists (select from photo_scope)
           and o.bucket_id = 'library-photos' and o.name like p_owner::text || '/%'
           and o.name ~ ('^' || p_owner::text || '/[0-9a-f]{32}[.]jpg$')
    )
    select encode(sha256(convert_to(
        jsonb_build_array(
        (select jsonb_agg(to_jsonb(c) - 'user_id' order by c.source collate "C")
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
    )::text, 'UTF8')), 'hex')
$$;

-- One snapshot for requests and reads. A missing or mismatched result is
-- an eligible input awaiting investigation, never a completion receipt.
create or replace function private.active_personality_input(p_owner uuid,p_import_id uuid)
returns table (input_revision text,fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select private.personality_revision(p_owner),r.extra->>'prediction_sha256'
      from public.summary_distilled_records d
      join public.source_connections c using (user_id,source)
      left join public.summary_distilled_records r
        on r.user_id=d.user_id and r.source=d.source and r.data_type='personality_result'
       and r.item_id='current' and r.removed_at is null and r.extra->>'import_id'=p_import_id::text
       and coalesce(r.extra->>'provider','chatgpt')=coalesce(d.extra->>'provider','chatgpt')
       and r.extra->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
     where private.profile_test_eligible(p_owner)
       and exists (select from storage.objects where bucket_id='library-photos'
                   and name=p_owner::text||'/internal-import.json')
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
revoke all on function private.active_personality_input(uuid,uuid) from public,anon,authenticated;

create or replace function private.enqueue_personality_analysis(p_owner uuid, p_import_id uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    current_revision text;
    receipt text;
begin
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found then return false; end if;
    select s.input_revision,s.fingerprint into current_revision,receipt
      from private.active_personality_input(p_owner,p_import_id) s;
    if not found then return false; end if;

    -- Reuse a pending job or a complete current report, even an empty one.
    -- A restored phone can recover an earlier release or a missing receipt.
    insert into private.personality_jobs as j (user_id, import_id, revision, ready_at)
    values (p_owner, p_import_id, current_revision, now())
    on conflict (user_id) do update
       set import_id = excluded.import_id, revision = excluded.revision,
           ready_at = excluded.ready_at, completed_at = null
     where (j.import_id,j.revision) is distinct from (excluded.import_id,excluded.revision)
        or (j.completed_at is not null and not exists (
            select from private.personality_claim_reports r
             where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
                   (p_owner,p_import_id,current_revision,receipt)
               and r.selection_version=private.personality_card_selection()
        ));
    if not found then return true; end if;

    -- A repaired publication may legitimately produce the same digest.
    -- Withdraw only the invalid live projection's stamp, never swipe receipts.
    update private.personality_claim_reports
       set selection_version=null
     where (user_id,import_id,revision)=(p_owner,p_import_id,current_revision)
       and selection_version=private.personality_card_selection();

    -- The prior receipt no longer proves the current evidence was read.
    -- Append a tombstone directly, preserving the connection's sync timestamp.
    insert into public.distilled_records
        (user_id, source, data_type, item_id, name, creator, detail, extra,
         collected_at, removed_at, removed_reason, distilled_at)
    select d.user_id, d.source, d.data_type, d.item_id, d.name, d.creator, d.detail, d.extra,
           d.collected_at, clock_timestamp(), 'superseded',
           greatest(clock_timestamp(), d.distilled_at + interval '1 microsecond')
      from public.summary_distilled_records d
     where d.user_id = p_owner and d.source = 'chatgpt' and d.data_type = 'personality_result'
       and d.item_id = 'current' and d.removed_at is null;
    return true;
end;
$$;

create or replace function private.clear_personality_questions() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    delete from private.personality_questions
     where user_id=new.user_id and (import_id<>new.import_id
        or (answer is null and neutral_at is null and revision<>new.revision));
    return new;
end;
$$;

-- One gate for both publication and delivery. A pending job, stale receipt,
-- changed evidence or disconnected reply produces no row, even for a retry.
create or replace function private.personality_question_scope(p_owner uuid,p_import_id uuid)
returns table(input_revision text,fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select s.input_revision,s.fingerprint
      from private.active_personality_input(p_owner,p_import_id) s
      join private.personality_jobs j on j.user_id=p_owner and j.import_id=p_import_id
       and j.revision=s.input_revision and j.completed_at is not null
     where s.fingerprint is not null
$$;

-- Preserve the claim review RPC layout. Old answers survive, but evidence
-- from a different revision is never substituted into a current explanation.
create or replace function private.personality_review_scope(p_owner uuid,p_import_id uuid)
returns table (input_revision text,fingerprint text,preview text)
language sql stable security invoker set search_path = '' as $$
    select s.input_revision,s.fingerprint,null::text
      from private.personality_question_scope(p_owner,p_import_id) s
$$;

-- The worker owns editorial choices. Check the exact selected, signed wire
-- record and its one optional prerequisite, without scoring a second time.
create or replace function private.current_personality_card(c jsonb)
returns boolean language sql stable security invoker set search_path = '' as $$
    select coalesce(
        c->>'policy_version'='written-card-policy-v2'
        and v->>'selection'=c->>'policy_version'
        and v#>>'{ontology,selection_version}'=private.personality_card_selection()
        and v->>'stage'='sealed' and v->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
        and v#>'{ontology,selected}'='true'::jsonb
        and v#>>'{ontology,decision}'=case when c ? 'requires_yes' then 'conditional' else 'ready' end
        and v#>>'{ontology,comparison_only}' is distinct from 'true'
        and coalesce(c->'skip_if_yes','[]')='[]' and v->'skip_if_yes'='[]'
        and not (c ?| array['inherit_ids','auto_verify_ids','topic_pair','_refresh','requires_any_yes'])
        and not (v ?| array['topic_pair','pair_snapshot','_refresh'])
        and v->'policy'=(select jsonb_object_agg(k,val) from jsonb_each(c) fields(k,val)
                          where k in ('policy_version','category','artist_type','requires_yes'))
        and (not (c ? 'requires_yes') or
             (kind in ('topic','activity','game') and jsonb_typeof(c->'requires_yes')='string'))
        and (case when kind='artist' then c->>'artist_type' in ('group','solo')
                  else not (c ? 'artist_type') end)
        and (case when kind='city' then intent='place_visit'
                  when kind in ('activity','game') then
                      intent=kind||case when c ? 'requires_yes' then '_preference' else '_experience' end
                  when kind='occasion' then intent='activity_experience'
                  when kind in ('cuisine','topic') then intent='concept_preference'
                  when kind in ('artist','creator') then intent='person_preference'
                  when kind='screen' then intent='screen_experience'
                  when kind='book' then intent='book_experience' end),false)
      from (values (c->'provenance',c->>'category',c#>>'{provenance,intent}')) as x(v,kind,intent)
$$;

-- One write, in the same transaction as the receipt, evidence and claim
-- report. Keep the immutable tap and the current ordering separate.
create or replace function private.replace_personality_questions(
    p_owner uuid,p_import_id uuid,p_revision text,p_cards jsonb,p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if not private.current_personality_writer() or p_digest is null
       or jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;
    if exists (select from jsonb_array_elements(p_cards) a(c) where jsonb_typeof(c)<>'object')
    then return false; end if;

    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id) s
         where (s.input_revision,s.fingerprint)=(p_revision,p_digest)
    ) or exists (
        select from private.personality_claim_reports r
         where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=(p_owner,p_import_id,p_revision,p_digest)
           and r.selection_version=private.personality_card_selection()
    ) then return false; end if;

    if exists (
        with cards as materialized (
            select c,c->'provenance' as v,c->>'id' as id,ord,
                   count(*) over (partition by c->>'id') as copies,
                   count(*) over (partition by c#>>'{provenance,receipt}') as receipts
              from jsonb_array_elements(p_cards) with ordinality a(c,ord)
        )
        select from cards b left join cards parent on parent.id=b.c->>'requires_yes'
         where b.copies<>1 or b.receipts<>1
            or not private.current_personality_card(b.c)
            or b.id !~ '^Q[0-9a-f]{24}$' or jsonb_typeof(b.c->'id') is distinct from 'string'
            or jsonb_typeof(b.c->'question') is distinct from 'string'
            or length(b.c->>'question') not between 1 and 160 or right(b.c->>'question',1)<>'?'
            or jsonb_typeof(b.c->'concept_key') is distinct from 'string'
            or b.c->>'concept_key' !~ '^C[0-9a-f]{32}$'
            or not b.v @> jsonb_build_object(
                 'schema','written-swipe-v1','owner',p_owner,'import_id',p_import_id,
                 'revision',p_revision,'prediction_sha256',p_digest,'question_id',b.id,
                 'concept_key',b.c->'concept_key',
                 'wording_sha256',encode(sha256(convert_to(b.c->>'question','UTF8')),'hex'))
            or jsonb_typeof(b.v->'receipt') is distinct from 'string'
            or b.v->>'receipt' !~ '^[0-9a-f]{64}$'
            or jsonb_typeof(b.v->'model') is distinct from 'string' or b.v->>'model' !~ '[^[:space:]]'
            or case when jsonb_typeof(b.v->'evidence_ids') is distinct from 'array' then true
                    else b.v->'evidence_ids'='[]' or exists (
                         select from jsonb_array_elements(b.v->'evidence_ids') e(val)
                          group by val having count(*)>1 or jsonb_typeof(val)<>'string'
                             or val#>>'{}' !~ '[^[:space:]]') end
            or (b.c ? 'requires_yes' and (parent.ord is null or parent.ord>=b.ord
                 or parent.c ? 'requires_yes' or parent.c->>'category'<>b.c->>'category'
                 or parent.c->>'concept_key'=b.c->>'concept_key'))
    ) then return false; end if;

    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    select p_owner,c->>'id',c->>'concept_key' from jsonb_array_elements(p_cards) a(c)
    on conflict (user_id,question_id) do nothing;

    delete from private.personality_card_policies where user_id=p_owner;
    delete from private.personality_questions
     where user_id=p_owner and (import_id<>p_import_id or (answer is null and neutral_at is null));
    insert into private.personality_questions
        (user_id,import_id,revision,prediction_sha256,question_id,card_id,ordinal,question,concept_key,provenance)
    select p_owner,p_import_id,p_revision,p_digest,c->>'id','Q'||left(replace(gen_random_uuid()::text,'-',''),24),
           ord::integer,c->>'question',c->>'concept_key',c->'provenance'
      from jsonb_array_elements(p_cards) with ordinality a(c,ord)
    on conflict (user_id,question_id) do nothing;
    insert into private.personality_card_policies
        (user_id,question_id,revision,prediction_sha256,ordinal,policy,skip_if_yes,selection_version)
    select p_owner,c->>'id',p_revision,p_digest,ord::integer,c#>'{provenance,policy}',
           '{}'::text[],private.personality_card_selection()
      from jsonb_array_elements(p_cards) with ordinality a(c,ord);
    return true;
end;
$$;

create or replace function private.publish_personality_question_evidence(
    p_owner uuid,p_import_id uuid,p_items jsonb
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    scope record;
begin
    if not private.current_personality_writer()
       or jsonb_typeof(p_items) is distinct from 'array' then return false; end if;
    select * into scope from private.personality_question_scope(p_owner,p_import_id);
    if not found or exists (
        with submitted as (
            select item->>'receipt' as receipt, item->'evidence' as evidence
              from jsonb_array_elements(p_items) a(item)
        )
        select from private.personality_questions q
          left join submitted s on s.receipt=q.provenance->>'receipt'
          left join private.personality_question_evidence d
            on (d.user_id,d.import_id,d.question_id,d.receipt)=(q.user_id,q.import_id,q.question_id,s.receipt)
         where q.user_id=p_owner and q.import_id=p_import_id and q.provenance is not null
           and q.answer is null and q.neutral_at is null
           and (q.revision is distinct from scope.input_revision
                or q.prediction_sha256 is distinct from scope.fingerprint
                or to_jsonb(private.personality_evidence_ids(s.evidence)) is distinct from q.provenance->'evidence_ids'
                or (d.receipt is not null and d.evidence<>s.evidence))
    ) or exists (select from jsonb_array_elements(p_items) a(item)
                 group by item->>'receipt' having count(distinct item->'evidence')>1)
    then return false; end if;

    insert into private.personality_question_evidence(user_id,import_id,question_id,receipt,evidence)
    select p_owner,p_import_id,q.question_id,item->>'receipt',item->'evidence'
      from private.personality_questions q
      join jsonb_array_elements(p_items) a(item) on item->>'receipt'=q.provenance->>'receipt'
     where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
    on conflict do nothing;
    delete from private.personality_question_evidence d
     where d.user_id=p_owner
       and not exists (select from private.personality_questions q
                        where (q.user_id,q.import_id,q.question_id,q.provenance->>'receipt')=
                              (d.user_id,d.import_id,d.question_id,d.receipt))
       and not exists (select from private.personality_response_history h
                        where (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')=
                              (d.user_id,d.import_id,d.question_id,d.receipt));
    return true;
end;
$$;

-- Keep the 0509 claim and edit contracts without the old queue wakeup.
create or replace function private.publish_personality_claims(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_claims jsonb,p_excluded text[] default '{}'
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
    if not private.current_personality_writer() then return false; end if;
    if jsonb_typeof(p_claims) is distinct from 'array' or p_excluded is null
       or exists(select from unnest(p_excluded) x where x is null or x !~ '[^[:space:]]')
    then return false; end if;
    if exists (
        select from jsonb_array_elements(p_claims) a(c)
         where jsonb_typeof(c) is distinct from 'object'
            or exists (select from unnest(array['id','kind','label','reason','confidence','model','receipt']) k
                        where jsonb_typeof(c->k) is distinct from 'string')
            or c->>'id' !~ '^K[0-9a-f]{32}$' or c->>'receipt' !~ '^[0-9a-f]{64}$'
            or c->>'kind' not in ('interest','experience','other')
            or c->>'label' !~ '[^[:space:]]' or c->>'model' !~ '[^[:space:]]'
            or private.personality_evidence_ids(c->'evidence') is null
            or (cardinality(p_excluded)>0 and private.personality_evidence_ids(c->'evidence') && p_excluded)
    ) or (select count(*)<>count(distinct c->>'id') or count(*)<>count(distinct c->>'receipt')
            from jsonb_array_elements(p_claims) a(c))
    then return false; end if;

    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found or not exists (
        select from private.personality_question_scope(p_owner,p_import_id) s
         where s.input_revision=p_revision and s.fingerprint=p_digest
    ) then return false; end if;

    -- A source correction can invalidate a previously shown explanation.
    -- Retire the whole display, keeping the exact historical swipe and its
    -- original evidence references intact. Never show a misleading subset.
    if cardinality(p_excluded)>0 then
        if exists (
            select from private.personality_questions q
             where q.user_id=p_owner and q.import_id=p_import_id and q.answer is null and q.neutral_at is null
               and q.provenance->'evidence_ids' ?| p_excluded
        ) then return false; end if;
        delete from private.personality_question_evidence d using private.personality_response_history h
         where d.user_id=p_owner and (d.user_id,d.import_id,d.question_id,d.receipt)=
               (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')
           and h.provenance->'evidence_ids' ?| p_excluded;
    end if;

    delete from private.personality_claim_reports where user_id=p_owner;
    insert into private.personality_claim_reports(user_id,import_id,revision,prediction_sha256)
        values(p_owner,p_import_id,p_revision,p_digest);
    insert into private.personality_claims
        (user_id,claim_id,ordinal,kind,label,reason,confidence,receipt,model,evidence_ids,evidence)
    select p_owner,c->>'id',ord,c->>'kind',c->>'label',c->>'reason',c->>'confidence',
           c->>'receipt',c->>'model',private.personality_evidence_ids(c->'evidence'),c->'evidence'
      from jsonb_array_elements(p_claims) with ordinality a(c,ord);
    return true;
end;
$$;

create or replace function api.edit_personality_claim(
    p_import_id uuid,p_id text,p_receipt text,p_operation text,p_value text,p_edit_id uuid
) returns boolean language plpgsql security definer set search_path = '' as $$
declare
    who uuid := auth.uid();
    scope record;
    item record;
    request_hash text;
    previous_hash text;
    addition jsonb;
    typed text := '';
begin
    if who is null or p_import_id is null or p_id is null or p_edit_id is null
       or p_receipt is null or p_operation is null or p_value is null
       or p_operation not in ('yes','no','neutral','correct','hide','restore','reset','add')
       or (p_operation not in ('correct','add') and p_value<>'')
       or length(p_value)>4096 then return false; end if;

    perform from public.source_connections where user_id=who and source='chatgpt' for update;
    if not found then return false; end if;
    select * into scope from private.personality_review_scope(who,p_import_id);
    if not found then return false; end if;
    request_hash := encode(sha256(convert_to(jsonb_build_array(
        p_import_id,p_id,p_receipt,p_operation,p_value)::text,'UTF8')),'hex');
    select request_sha256 into previous_hash from private.personality_claim_edits
     where user_id=who and edit_id=p_edit_id;
    if found then return previous_hash=request_hash; end if;

    if p_operation='add' then
        if p_id !~ '^U[0-9a-f]{32}$' or p_receipt<>'' then return false; end if;
        begin
            addition := p_value::jsonb;
        exception when data_exception then return false;
        end;
        if jsonb_typeof(addition) is distinct from 'object' then return false; end if;
        if addition - array['kind','label'] <> '{}'::jsonb
           or jsonb_typeof(addition->'label') is distinct from 'string'
           or jsonb_typeof(addition->'kind') is distinct from 'string'
           or addition->>'kind' not in ('interest','experience','other') then return false; end if;
        typed := btrim(addition->>'label');
        if exists (
            select from private.personality_latest_claim_edits(who) e where left(e.claim_id,1)='U'
               and (e.claim_id=p_id or (e.kind=addition->>'kind' and lower(typed)=
                    lower(case when e.operation='correct' then e.value else e.label end)))
        ) then return false; end if;
        select p_import_id as original_import_id,scope.input_revision as revision,
               scope.fingerprint as prediction_sha256,null::text as receipt,null::text as model,
               addition->>'kind' as kind,typed as label,'{}'::text[] as evidence_ids into item;
    else
        select i.* into item from private.personality_review_items(
            who,p_import_id,scope.input_revision,scope.fingerprint,scope.preview) i
         where i.claim_id=p_id and i.token=p_receipt;
        if not found then return false; end if;
        if p_operation='correct' then
            if left(p_id,1)='Q' then return false; end if;
            typed := btrim(p_value);
        elsif p_operation in ('yes','no','neutral') and (left(p_id,1)='U' or item.correction is not null)
        then return false; end if;
    end if;
    if p_operation in ('add','correct') and (length(typed) not between 1 and 320
       or typed !~ '[^[:space:]]' or typed ~ '[[:cntrl:]]') then return false; end if;

    insert into private.personality_claim_edits(
        user_id,edit_id,import_id,claim_id,operation,value,request_sha256,original_import_id,
        revision,prediction_sha256,question_id,receipt,model,kind,label,evidence_ids
    ) values (
        who,p_edit_id,p_import_id,p_id,p_operation,typed,request_hash,item.original_import_id,
        item.revision,item.prediction_sha256,case when left(p_id,1)='Q' then p_id end,
        item.receipt,item.model,item.kind,item.label,item.evidence_ids
    );
    return true;
end;
$$;

-- Deliver a current claim report and its evidence-backed cards together.
-- Resolve one direct follow-up per relationship without a recursive graph.
-- Keep child tokens in the sealed snapshot. Only a confirmed parent makes
-- its children playable, including when a client submits a token directly.
drop function if exists api.personality_questions(uuid);
drop function if exists private.visible_personality_questions(uuid,uuid);
drop function if exists private.personality_policy_cards(uuid,uuid);
create function private.personality_policy_cards(p_owner uuid,p_import_id uuid)
returns table (question_id text,card_id text,question text,concept text,ordinal integer,
               show_card boolean,locked_by text)
language sql stable security invoker set search_path = '' as $$
    with current_report as materialized (
        select r.revision,r.prediction_sha256,r.selection_version
          from private.personality_question_scope(p_owner,p_import_id) s
          join private.personality_claim_reports r
            on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
               (p_owner,p_import_id,s.input_revision,s.fingerprint)
         where r.selection_version=private.personality_card_selection()
    ), latest as (
        select coalesce(h.concept_key,h.question_id) as key,bool_and(h.response='yes') as confirmed,
               max(h.answered_at) as answered_at
          from private.personality_effective_responses(p_owner) h where h.recency=1 group by 1
    ), deferred as (
        select distinct coalesce(a.concept_key,d.question_id) as key
          from private.personality_question_deferrals d
          left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(d.user_id,d.question_id)
         where d.user_id=p_owner and d.import_id=p_import_id
    ), resolved as materialized (
        select p.question_id,q.card_id,q.question,p.ordinal,p.policy->>'requires_yes' as parent,
               coalesce(a.concept_key,q.concept_key,q.question_id) as key,
               case when e.edited_at is not null and (h.answered_at is null or e.edited_at>h.answered_at)
                    then e.operation='yes' else h.confirmed end as confirmed,
               q.answer is null and q.neutral_at is null and d.key is null as pending
          from current_report m
          join private.personality_card_policies p
            on (p.user_id,p.revision,p.prediction_sha256,p.selection_version)=
               (p_owner,m.revision,m.prediction_sha256,m.selection_version)
          join private.personality_questions q on (q.user_id,q.question_id)=(p.user_id,p.question_id)
          left join private.personality_concept_aliases a on (a.user_id,a.question_id)=(q.user_id,q.question_id)
          left join latest h on h.key=coalesce(a.concept_key,q.concept_key,q.question_id)
          -- Only a direct edit of this exact typed claim can stand in
          -- for a tap. Hide, restore and additions never supply answers.
          left join private.personality_latest_claim_edits(p_owner) e
            on e.question_id is null and e.operation in ('yes','no','neutral','correct')
           and e.claim_id='K'||left(q.provenance#>>'{ontology,proposition}',32)
          left join deferred d on d.key=coalesce(a.concept_key,q.concept_key,q.question_id)
         where q.import_id=p_import_id
           and (q.answer is not null or q.neutral_at is not null or
                (q.revision=p.revision and q.prediction_sha256=p.prediction_sha256
                 and q.provenance->>'stage'='sealed' and q.provenance->'policy'=p.policy
                 and exists (select from private.personality_question_evidence e
                              where (e.user_id,e.import_id,e.question_id,e.receipt)=
                                    (p_owner,p_import_id,q.question_id,q.provenance->>'receipt'))))
    )
    select distinct on (r.key) r.question_id,r.card_id,r.question,r.key,r.ordinal,
           r.parent is null or p.confirmed is true,
           case when p.confirmed is null and p.pending then p.question_id end
      from resolved r left join resolved p on p.question_id=r.parent and p.parent is null
     where r.pending and r.confirmed is null
       and (r.parent is null or p.confirmed is true or (p.pending and p.confirmed is null))
     order by r.key,r.ordinal,r.card_id
$$;
revoke all on function private.personality_policy_cards(uuid,uuid) from public,anon,authenticated;

create function api.personality_questions(p_import_id uuid)
returns table (id text,question text,"position" integer,skip_if_yes text[],music_rank jsonb,follow_ups jsonb)
language sql stable security definer set search_path = '' as $$
    with eligible as materialized (
        select * from private.personality_policy_cards(auth.uid(),p_import_id)
    ), playable as materialized (
        select q.card_id,q.question,q.ordinal,q.question_id,
               private.personality_music_rank(c.provenance) as features,
               c.provenance->>'implementation' as implementation
          from eligible q join private.personality_questions c
            on c.user_id=auth.uid() and c.import_id=p_import_id and c.card_id=q.card_id
         where q.show_card
    )
    select p.card_id,p.question,p.ordinal,'{}'::text[],
           -- Restore only this session on resume, once per snapshot. A tap
           -- uses card_id. The stable question_id deduplicates its feedback.
           case when p.features is not null and row_number() over (
                partition by p.features->>'session',p.features->>'strategy' order by p.ordinal)=1
             then p.features || jsonb_build_object('answered',coalesce((
                select jsonb_agg(private.personality_music_rank(h.provenance) ||
                          jsonb_build_object('answer',h.response) order by h.answered_at,h.question_id)
                  from private.personality_effective_responses(auth.uid()) h
                 where h.import_id=p_import_id and h.recency=1 and h.origin='live'
                   and not h.hidden and not h.edited
                   and h.provenance#>>'{ontology,selection_version}'=private.personality_card_selection()
                   and h.provenance->>'implementation' is not distinct from p.implementation
                   and h.provenance#>>'{music_rank,session}'=p.features->>'session'
                   and h.provenance#>>'{music_rank,strategy}'=p.features->>'strategy'
             ),'[]'::jsonb))
             else p.features end,
           coalesce((select jsonb_agg(jsonb_build_object(
                        'id',child.card_id,'question',child.question,'position',child.ordinal)
                        order by child.ordinal) from eligible child
                      where child.locked_by=p.question_id),'[]'::jsonb)
      from playable p order by p.ordinal
$$;
revoke all on function api.personality_questions(uuid) from public,anon;
grant execute on function api.personality_questions(uuid) to authenticated;

create or replace function private.record_personality_response(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
begin
    if owner_id is null or p_question_id is null then return false; end if;
    perform from public.source_connections where user_id=owner_id and source='chatgpt' for update;
    if not found then return false; end if;
    -- Reads and swipes share the same sealed, eligible set. The existing
    -- trigger snapshots the original receipt for yes, no and neutral.
    update private.personality_questions q
       set answer=p_answer,
           answered_at=case when p_answer is not null then clock_timestamp() end,
           neutral_at=case when p_answer is null then clock_timestamp() end
     where q.user_id=owner_id and q.import_id=p_import_id and q.card_id=p_question_id
       and q.answer is null and q.neutral_at is null
       and exists (select from private.personality_policy_cards(owner_id,p_import_id) v
                    where v.show_card and v.card_id=p_question_id);
    if found then return true; end if;
    -- A lost acknowledgement is safe to retry only for this sealed result.
    return exists (
        select from private.personality_questions q
          join private.personality_question_scope(owner_id,p_import_id) s
            on (s.input_revision,s.fingerprint)=(q.revision,q.prediction_sha256)
         where q.user_id=owner_id and q.import_id=p_import_id and q.card_id=p_question_id
           and (q.answer=p_answer or (p_answer is null and q.neutral_at is not null))
    );
end;
$$;

-- No deferred worker, compatibility writer, alternate snapshot or public
-- change stream can install or reactivate a partial deck.
drop function if exists private.store_personality_questions_0508(uuid,uuid,text,jsonb,text);
drop function if exists private.personality_question_scope(uuid,uuid,text);
drop function if exists private.current_personality_result(uuid,uuid);
drop function if exists private.personality_preview_revision(uuid);
drop function if exists private.personality_input_revision(uuid,boolean);
drop table if exists public.personality_question_signals;

notify pgrst,'reload schema';
commit;
