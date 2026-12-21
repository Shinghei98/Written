-- While a non-photo batch is pending, reading it, answering a card and
-- publishing the next batch must not enumerate the photo library. A queued
-- or running job is still open. Once completed, the full revision and
-- receipt must agree before any batch can be used.
begin;
set local lock_timeout = '3s';

-- The candidate revision is a hint, never proof. Recompute the non-photo
-- revision from connected sources and consent before taking the short path.
-- A sealed card has no preview candidate and only needs the full digest.
create or replace function private.personality_question_scope(
    p_owner uuid, p_import_id uuid, p_candidate text
) returns table (input_revision text, fingerprint text, preview text)
language sql stable security invoker set search_path = '' as $$
    with eligible as materialized (
        select case when p_candidate is not null then private.personality_preview_revision(p_owner) end as pre
         where p_owner is not null and p_import_id is not null and private.profile_test_eligible(p_owner)
           and exists (select from storage.objects where bucket_id = 'library-photos'
                        and name = p_owner::text || '/internal-import.json')
           and exists (
               select from public.summary_distilled_records d
                 join public.source_connections c using (user_id, source)
                where d.user_id = p_owner and d.source = 'chatgpt'
                  and d.data_type = 'personality_v4' and d.item_id = 'current'
                  and d.removed_at is null and d.extra->>'import_id' = p_import_id::text
                  and p_import_id <> '00000000-0000-0000-0000-000000000000'
                  and coalesce(d.extra->>'provider', 'chatgpt') in ('chatgpt', 'claude', 'gemini')
                  and coalesce(d.extra->>'lifecycle_state', 'active') = 'active'
                  and not exists (select from jsonb_each_text(d.extra) as f(k,v)
                      where f.k in ('synthetic','is_synthetic','excluded','is_excluded','removed','revoked',
                                    'deleted','removed_at','removed_by_user','revoked_at','excluded_at','deleted_at')
                        and lower(trim(f.v)) not in ('0','','false','none'))
           )
    ), snapshot as materialized (
        select e.pre,
               case when p_candidate = e.pre and not exists (
                   select from private.personality_jobs j
                    where j.user_id = p_owner and j.import_id = p_import_id and j.completed_at is not null
               ) then e.pre else private.personality_revision(p_owner) end as rev
          from eligible e
    )
    select s.rev, d.extra->>'prediction_sha256', s.pre
      from snapshot s
      left join private.personality_jobs j on j.user_id = p_owner and j.import_id = p_import_id
           and j.revision = s.rev and j.completed_at is not null
      left join public.summary_distilled_records d on d.user_id = j.user_id and d.source = j.source
           and d.data_type = 'personality_result' and d.item_id = 'current' and d.removed_at is null
           and d.extra->>'import_id' = p_import_id::text
     where j.user_id is null or d.extra->>'prediction_sha256' ~ '^[0-9a-f]{64}$'
$$;
revoke all on function private.personality_question_scope(uuid,uuid,text) from public, anon, authenticated;

-- Preserve the full-snapshot helper for callers without a batch hint.
create or replace function private.personality_question_scope(p_owner uuid, p_import_id uuid)
returns table (input_revision text, fingerprint text)
language sql stable strict security invoker set search_path = '' as $$
    select s.input_revision, s.fingerprint
      from private.personality_question_scope(p_owner,p_import_id,null) s
$$;

create or replace function private.replace_personality_questions(
    p_owner uuid, p_import_id uuid, p_revision text, p_cards jsonb, p_digest text
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    snapshot text;
    receipt text;
    preview text;
begin
    if jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;
    if exists (
        select from jsonb_array_elements(p_cards) as a(item)
         where jsonb_typeof(item->'id') is distinct from 'string'
            or item->>'id' !~ '^Q[0-9a-f]{24}$'
            or jsonb_typeof(item->'question') is distinct from 'string'
            or length(item->>'question') not between 1 and 160
            or right(item->>'question',1) <> '?'
    ) then return false; end if;

    -- Serialize with an incoming answer, reconnect and the final receipt.
    perform from public.source_connections
     where user_id = p_owner and source = 'chatgpt' for update;
    if not found or p_revision is null then return false; end if;
    select s.input_revision, s.fingerprint, s.preview into snapshot, receipt, preview
      from private.personality_question_scope(p_owner,p_import_id,p_revision) s;
    if not found or receipt is distinct from p_digest then return false; end if;

    if p_revision = preview then
        -- The worker checks each contributing evidence partition before this
        -- call. Require an explicit list of connected non-photo dependencies
        -- for every preview card. A sealed result always needs the full hash.
        if p_digest is not null or exists (
            select from jsonb_array_elements(p_cards) as a(item)
             where jsonb_typeof(item->'sources') is distinct from 'array'
                or item->'sources' = '[]'::jsonb
        ) then return false; end if;
        if exists (
            select from jsonb_array_elements(p_cards) as a(item)
             where exists (
                 select from jsonb_array_elements_text(item->'sources') as dep(source)
                  where not exists (select from public.source_connections c
                                     where c.user_id = p_owner and c.source = dep.source
                                       and c.source not in ('photos','user'))
             ) or exists (
                 select from jsonb_array_elements_text(item->'sources') as dep(source)
                  group by dep.source having count(*) > 1
             )
        ) then return false; end if;
    elsif p_revision <> snapshot then
        return false;
    end if;

    delete from private.personality_questions q
     where q.user_id = p_owner and (q.import_id <> p_import_id or
           (q.answer is null and not exists (select from jsonb_array_elements(p_cards) as a(item)
                                             where item->>'id' = q.question_id)));
    with incoming as (
        select distinct on (item->>'id') item->>'id' as id, item->>'question' as wording, ord
          from jsonb_array_elements(p_cards) with ordinality as a(item,ord)
         order by item->>'id', ord
    )
    insert into private.personality_questions as q
        (user_id, import_id, revision, prediction_sha256, question_id, card_id, ordinal, question)
    select p_owner, p_import_id, p_revision, p_digest, id,
           'Q' || left(encode(sha256(convert_to(jsonb_build_array(
               p_owner, p_import_id, p_revision, id, wording)::text,'UTF8')), 'hex'),24),
           ord::integer, wording
      from incoming
    on conflict (user_id, question_id) do update
       set revision = excluded.revision, prediction_sha256 = excluded.prediction_sha256,
           -- Preserve a pending tap across an unchanged preview-to-full handoff.
           card_id = case when q.revision in (preview, excluded.revision)
                            and q.question = excluded.question then q.card_id else excluded.card_id end,
           ordinal = excluded.ordinal, question = excluded.question
     where q.answer is null and (q.revision, q.question, q.prediction_sha256, q.ordinal)
           is distinct from (excluded.revision, excluded.question, excluded.prediction_sha256, excluded.ordinal);

    insert into public.personality_question_signals(user_id,import_id)
    values (p_owner,p_import_id)
    on conflict (user_id) do update
       set import_id = excluded.import_id, changed_at = clock_timestamp();
    return true;
end;
$$;
revoke all on function private.replace_personality_questions(uuid,uuid,text,jsonb,text)
    from public, anon, authenticated;

create or replace function api.personality_questions(p_import_id uuid)
returns table (id text, question text, "position" integer)
language sql stable security definer set search_path = '' as $$
    -- One scope check per pending batch, none for an empty deck.
    with pending as materialized (
        select q.revision, q.prediction_sha256, q.card_id, q.question, q.ordinal
          from private.personality_questions q
         where q.user_id = (select auth.uid()) and q.import_id = p_import_id and q.answer is null
    ), batches as materialized (
        select r.revision, s.fingerprint
          from (select revision, bool_or(prediction_sha256 is null) as open_batch
                  from pending group by revision) r
          cross join lateral private.personality_question_scope(
              auth.uid(),p_import_id,case when r.open_batch then r.revision end
          ) s
         where r.revision = s.input_revision or (s.fingerprint is null and r.revision = s.preview)
    )
    select q.card_id, q.question, q.ordinal
      from pending q join batches b on q.revision = b.revision
       and q.prediction_sha256 is not distinct from b.fingerprint
     order by q.ordinal
$$;

create or replace function api.answer_personality_question(p_import_id uuid, p_question_id text, p_answer boolean)
returns boolean language plpgsql security definer set search_path = '' as $$
declare
    owner_id uuid := auth.uid();
    current_rev text;
    preview text;
    digest text;
begin
    if owner_id is null or p_answer is null or p_question_id is null then return false; end if;
    perform from public.source_connections
     where user_id = owner_id and source = 'chatgpt' for update;
    if not found then return false; end if;
    select s.input_revision, s.fingerprint, s.preview into current_rev, digest, preview
      from private.personality_questions q
      cross join lateral private.personality_question_scope(
          owner_id,p_import_id,case when q.prediction_sha256 is null then q.revision end
      ) s
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id;
    if not found then return false; end if;
    update private.personality_questions q set answer = p_answer, answered_at = clock_timestamp()
     where q.user_id = owner_id and q.import_id = p_import_id and q.card_id = p_question_id
       and (q.revision = current_rev or (digest is null and q.revision = preview))
       and q.prediction_sha256 is not distinct from digest
       and q.answer is null;
    if not found then
        -- Retry after a lost acknowledgment, including across finalization.
        return exists (select from private.personality_questions q
                        where q.user_id = owner_id and q.import_id = p_import_id
                          and q.revision in (current_rev, preview) and q.card_id = p_question_id
                          and q.answer = p_answer);
    end if;
    update public.personality_question_signals set changed_at = clock_timestamp()
     where user_id = owner_id and import_id = p_import_id;
    return true;
end;
$$;
notify pgrst, 'reload schema';
commit;
