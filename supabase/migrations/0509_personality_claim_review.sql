-- Preserve a person's decisions across replacements of the sealed report.
-- Keep model claims, their own additions and actual swipe receipts in separate
-- namespaces. Never infer a swipe from a related claim or a display choice.
-- The only public change signal is the existing owner-only wakeup.
begin;
set local lock_timeout = '3s';

-- One header distinguishes a completed empty report from a pending one.
create table if not exists private.personality_claim_reports (
    user_id uuid primary key,
    source text not null default 'chatgpt' check (source='chatgpt'),
    import_id uuid not null,
    revision text not null,
    prediction_sha256 text not null,
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);
create table if not exists private.personality_claims (
    user_id uuid not null references private.personality_claim_reports(user_id) on delete cascade,
    claim_id text not null,
    ordinal integer not null,
    kind text not null,
    label text not null,
    reason text not null,
    confidence text not null,
    receipt text not null,
    model text not null,
    evidence_ids text[] not null,
    evidence jsonb not null,
    primary key (user_id,claim_id),
    unique (user_id,receipt)
);

-- A preview question may have been answered before the report existed.
-- Its own projected citations are never filled from a later prediction.
create table if not exists private.personality_question_evidence (
    user_id uuid not null,
    source text not null default 'chatgpt' check (source='chatgpt'),
    import_id uuid not null,
    question_id text not null,
    receipt text not null,
    evidence jsonb not null,
    primary key (user_id,import_id,question_id,receipt),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);

-- import_id identifies the active page. The original import, model and
-- receipt identify what was reviewed, even when the swipe is much older.
-- A legacy swipe or typed addition has no model receipt. The client can
-- supply only the opaque page token, never its own training attribution.
create table if not exists private.personality_claim_edits (
    user_id uuid not null,
    source text not null default 'chatgpt' check (source='chatgpt'),
    edit_id uuid not null,
    seq bigint generated always as identity,
    edited_at timestamptz not null default clock_timestamp(),
    import_id uuid not null,
    claim_id text not null,
    operation text not null check (operation in ('yes','no','neutral','correct','add','hide','restore','reset')),
    value text not null,
    request_sha256 text not null,
    original_import_id uuid not null,
    revision text,
    prediction_sha256 text,
    question_id text,
    receipt text,
    model text,
    kind text not null,
    label text not null,
    evidence_ids text[] not null,
    primary key (user_id,edit_id),
    foreign key (user_id,source) references public.source_connections(user_id,source) on delete cascade
);
create index if not exists personality_claim_edits_latest
    on private.personality_claim_edits(user_id,claim_id,seq desc);

alter table private.personality_claim_reports enable row level security;
alter table private.personality_claims enable row level security;
alter table private.personality_question_evidence enable row level security;
alter table private.personality_claim_edits enable row level security;
revoke all on private.personality_claim_reports, private.personality_claims,
              private.personality_question_evidence, private.personality_claim_edits
    from public, anon, authenticated;

create or replace function private.protect_personality_claim_edit() returns trigger
language plpgsql security invoker set search_path = '' as $$
begin
    if tg_op = 'DELETE' and not exists (
        select from public.source_connections where user_id=old.user_id and source=old.source
    ) then return old; end if;
    raise exception 'Personality reviews are append-only' using errcode='23514';
end;
$$;
revoke all on function private.protect_personality_claim_edit() from public, anon, authenticated;
create or replace trigger protect_personality_claim_edit
    before update or delete on private.personality_claim_edits
    for each row execute function private.protect_personality_claim_edit();

-- Only the worker's projected fields are allowed in an owner-facing response.
create or replace function private.personality_evidence_ids(p_rows jsonb) returns text[]
language sql immutable strict security invoker set search_path = '' as $$
    select case when jsonb_typeof(p_rows)='array' then (
        select array_agg(e->>'id' order by ord) from jsonb_array_elements(p_rows) with ordinality a(e,ord)
        having count(*) = count(distinct e->>'id') and bool_and(case when jsonb_typeof(e)='object' then
            e - array['id','source','action','date','context'] = '{}'::jsonb
            and e->>'id' ~ '[^[:space:]]' and e->>'source' ~ '[^[:space:]]' and e->>'action' ~ '[^[:space:]]'
            and length(e->>'context')<=320
            and not exists (select from unnest(array['id','source','action','date','context']) k
                             where jsonb_typeof(e->k) is distinct from 'string')
        else false end)
    ) end
$$;
revoke all on function private.personality_evidence_ids(jsonb) from public, anon, authenticated;

create or replace function private.publish_personality_claims(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_claims jsonb,p_excluded text[] default '{}'
) returns boolean language plpgsql security invoker set search_path = '' as $$
begin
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
    insert into public.personality_question_signals(user_id,import_id) values(p_owner,p_import_id)
        on conflict (user_id) do update set import_id=excluded.import_id, changed_at=clock_timestamp();
    return true;
end;
$$;
revoke all on function private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])
    from public, anon, authenticated;

-- Called in the same transaction as replace_personality_questions. A worker
-- may submit cards the queue has retained as answered. Only currently
-- pending receipts can acquire a display, with exactly their own cited IDs.
create or replace function private.publish_personality_question_evidence(
    p_owner uuid,p_import_id uuid,p_items jsonb
) returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    candidate text;
    scope record;
begin
    if jsonb_typeof(p_items) is distinct from 'array' then return false; end if;
    perform from public.source_connections where user_id=p_owner and source='chatgpt' for update;
    if not found then return false; end if;
    select q.revision into candidate from private.personality_questions q
     where q.user_id=p_owner and q.import_id=p_import_id and q.prediction_sha256 is null
       and q.answer is null and q.neutral_at is null limit 1;
    select * into scope from private.personality_question_scope(p_owner,p_import_id,candidate);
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
           and (q.revision<>scope.input_revision or q.prediction_sha256 is distinct from scope.fingerprint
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
revoke all on function private.publish_personality_question_evidence(uuid,uuid,jsonb)
    from public, anon, authenticated;

-- The page, follow-up gates and authorized offline reader use the same
-- ordering. A display choice has no effect on a factual answer, and a
-- correction or addition is never represented as a Yes or No swipe.
create or replace function private.personality_latest_claim_edits(p_owner uuid)
returns setof private.personality_claim_edits
language sql stable security invoker set search_path = '' as $$
    select distinct on (e.claim_id,case when e.question_id is not null then e.original_import_id end) e.*
      from private.personality_claim_edits e
     where e.user_id=p_owner and e.operation not in ('hide','restore')
     order by e.claim_id,case when e.question_id is not null then e.original_import_id end,e.seq desc
$$;
revoke all on function private.personality_latest_claim_edits(uuid) from public, anon, authenticated;

create or replace function private.personality_claim_visibility(p_owner uuid)
returns table (claim_key text,hidden boolean)
language sql stable security invoker set search_path = '' as $$
    select distinct on (coalesce(a.concept_key,h.concept_key,e.claim_id))
           coalesce(a.concept_key,h.concept_key,e.claim_id),e.operation='hide'
      from private.personality_claim_edits e
      left join private.personality_response_history h
        on (h.user_id,h.import_id,h.question_id)=(e.user_id,e.original_import_id,e.question_id)
      left join private.personality_concept_aliases a
        on (a.user_id,a.question_id)=(e.user_id,e.question_id)
     where e.user_id=p_owner and e.operation in ('hide','restore')
     order by coalesce(a.concept_key,h.concept_key,e.claim_id),e.seq desc
$$;
revoke all on function private.personality_claim_visibility(uuid) from public, anon, authenticated;

create or replace function private.personality_effective_responses(p_owner uuid)
returns table (user_id uuid,import_id uuid,question_id text,question text,concept_key text,response text,
               answered_at timestamptz,origin text,provenance jsonb,original_response text,
               original_answered_at timestamptz,edited boolean,correction text,hidden boolean,recency bigint)
language sql stable security invoker set search_path = '' as $$
    with history as (
        select h.user_id,h.import_id,h.question_id,h.question,coalesce(a.concept_key,h.concept_key) as concept,
               coalesce(e.operation,h.response) as response,coalesce(e.edited_at,h.answered_at) as answered_at,
               h.origin,h.provenance,h.response as original_response,h.answered_at as original_answered_at,
               e.seq is not null as edited
          from private.personality_response_history h
          left join private.personality_concept_aliases a using (user_id,question_id)
          left join private.personality_latest_claim_edits(p_owner) e
            on (e.original_import_id,e.question_id)=(h.import_id,h.question_id)
           and e.receipt is not distinct from h.provenance->>'receipt' and e.operation in ('yes','no','neutral')
         where h.user_id=p_owner
    )
    select h.*,null::text,coalesce(v.hidden,false),
           dense_rank() over (partition by coalesce(h.concept,h.question_id) order by h.answered_at desc nulls last)
      from history h left join private.personality_claim_visibility(p_owner) v
        on v.claim_key=coalesce(h.concept,h.question_id)
$$;
revoke all on function private.personality_effective_responses(uuid) from public, anon, authenticated;

-- Retain the historical tie, deferral and parent-order rules from 0507.
-- Only the source of the effective answer changes.
create or replace function private.visible_personality_questions(p_owner uuid, p_import_id uuid)
returns table (card_id text, question text, ordinal integer, parents text[],
               revision text, prediction_sha256 text)
language sql stable security invoker set search_path = '' as $$
    with latest as (
        select coalesce(h.concept_key,h.question_id) as concept,bool_and(h.response='yes') as confirmed
          from private.personality_effective_responses(p_owner) h
         where h.recency=1 group by 1
    ), cards as materialized (
        select q.question_id, q.card_id, q.question, q.ordinal, q.skip_if_yes,
               q.revision, q.prediction_sha256, coalesce(a.concept_key,q.concept_key,q.question_id) as concept,
               h.confirmed, q.answer is null and q.neutral_at is null as unanswered,
               d.question_id is not null as deferred
          from private.personality_questions q
          left join private.personality_concept_aliases a using (user_id,question_id)
          left join latest h on h.concept = coalesce(a.concept_key,q.concept_key,q.question_id)
          left join private.personality_question_deferrals d
                 on (d.user_id,d.import_id,d.question_id) = (q.user_id,q.import_id,q.question_id)
         where q.user_id = p_owner and q.import_id = p_import_id
    ), links as materialized (
        select child.card_id, parent.concept, parent.confirmed, link.ord
          from cards child
          cross join lateral unnest(child.skip_if_yes) with ordinality as link(id,ord)
          join cards parent on parent.question_id = link.id
    ), visible as materialized (
        select distinct on (c.concept) c.*
          from cards c
         where c.unanswered and c.confirmed is null
           and not exists (select from cards d where d.deferred and d.concept = c.concept)
           and not exists (select from links l where l.card_id = c.card_id and l.confirmed)
         order by c.concept,c.ordinal,c.card_id
    )
    select v.card_id,v.question,v.ordinal,
           array(
               select p.card_id
                 from links l join visible p on p.concept = l.concept
                where l.card_id = v.card_id and p.ordinal < v.ordinal
                  and p.revision = v.revision
                  and p.prediction_sha256 is not distinct from v.prediction_sha256
                group by p.card_id order by min(l.ord)
           ),
           v.revision,v.prediction_sha256
      from visible v
$$;
revoke all on function private.visible_personality_questions(uuid,uuid) from public, anon, authenticated;

-- Reduce before sending to the phone. The raw receipt, revision, model,
-- evidence and original import stay server-side. The opaque edit token
-- changes across imports, replacements and edits on a second device.
create or replace function private.personality_review_items(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_preview text
) returns table (claim_id text,kind text,label text,reason text,confidence text,
                 original_import_id uuid,revision text,prediction_sha256 text,receipt text,
                 model text,evidence_ids text[],answer text,correction text,hidden boolean,
                 edited boolean,evidence_count integer,ordinal bigint,token text)
language sql stable security invoker set search_path = '' as $$
    with latest as materialized (
        select * from private.personality_latest_claim_edits(p_owner) where question_id is null
    ), claims as (
        select c.claim_id,c.kind,c.label,c.reason,c.confidence,
               r.import_id,r.revision,r.prediction_sha256,c.receipt,c.model,c.evidence_ids,c.ordinal::bigint
          from private.personality_claim_reports r join private.personality_claims c using (user_id)
         where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=(p_owner,p_import_id,p_revision,p_digest)
        union all
        select e.claim_id,e.kind,e.label,'','',e.original_import_id,e.revision,e.prediction_sha256,
               null,null,'{}'::text[],-e.seq
          from latest e where left(e.claim_id,1)='U'
    ), swipes as (
        -- An unresolved tie does not infer a Yes. Show each distinct question
        -- from the tied set once, never an unrelated label from a newer run.
        select distinct on (h.question_id) h.*
          from private.personality_effective_responses(p_owner) h
         where h.recency=1 and h.question is not null
         order by h.question_id,h.answered_at desc nulls last,h.import_id
    ), items as (
        select c.claim_id,c.kind,c.label,c.reason,c.confidence,c.import_id,c.revision,c.prediction_sha256,
               c.receipt,c.model,c.evidence_ids,case when e.operation in ('yes','no','neutral') then e.operation end,
               case when e.operation='correct' then e.value end,coalesce(v.hidden,false) as hidden,
               coalesce(e.operation not in ('add','reset'),false),cardinality(c.evidence_ids) as evidence_count,c.ordinal
          from claims c left join latest e using (claim_id)
          left join private.personality_claim_visibility(p_owner) v on v.claim_key=c.claim_id
        union all
        select h.question_id,'other',h.question,'','',h.import_id,h.provenance->>'revision',
               h.provenance->>'prediction_sha256',h.provenance->>'receipt',h.provenance->>'model',
               array(select jsonb_array_elements_text(h.provenance->'evidence_ids')),
               h.response,null,h.hidden,h.edited,
               case when d.receipt is not null then jsonb_array_length(h.provenance->'evidence_ids') else 0 end,
               2147483647 + row_number() over (order by h.answered_at desc nulls last,h.question_id)
          from swipes h left join private.personality_question_evidence d
            on (d.user_id,d.import_id,d.question_id,d.receipt)=
               (h.user_id,h.import_id,h.question_id,h.provenance->>'receipt')
           and h.provenance->>'revision' in (p_revision,p_preview)
    )
    select i.*,encode(sha256(convert_to(jsonb_build_array(
        p_owner,p_import_id,p_revision,p_digest,i.claim_id,i.import_id,i.receipt,i.evidence_count,i.hidden,
        (select max(e.seq) from private.personality_claim_edits e
          where e.user_id=p_owner and e.claim_id=i.claim_id)
    )::text,'UTF8')),'hex')
      from items i
$$;
revoke all on function private.personality_review_items(uuid,uuid,text,text,text)
    from public, anon, authenticated;

-- As in 0505, a non-photo preview avoids hashing a camera roll still being
-- uploaded. Check the full snapshot when reviewing photo-backed previews or
-- a completed job, including one that produced no questions or no claims.
create or replace function private.personality_review_scope(p_owner uuid,p_import_id uuid)
returns table (input_revision text,fingerprint text,preview text)
language sql stable strict security invoker set search_path = '' as $$
    select * from private.personality_question_scope(p_owner,p_import_id,
        case when exists (select from private.personality_jobs j
                           where j.user_id=p_owner and j.import_id=p_import_id and j.completed_at is not null)
             then '' else coalesce((
                 select h.provenance->>'revision' from private.personality_response_history h
                  where h.user_id=p_owner and h.import_id=p_import_id and h.provenance is not null
                  order by h.answered_at desc nulls last limit 1
             ),private.personality_preview_revision(p_owner)) end)
$$;
revoke all on function private.personality_review_scope(uuid,uuid) from public, anon, authenticated;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',i.answer,'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
        ),'[]'::jsonb))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      left join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
$$;
revoke all on function api.personality_claim_review(uuid) from public, anon;
grant execute on function api.personality_claim_review(uuid) to authenticated;

create or replace function api.personality_claim_evidence(p_import_id uuid,p_id text,p_receipt text)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object('evidence',case when i.evidence_count>0 then coalesce(c.evidence,d.evidence)
                                               else '[]'::jsonb end)
      from private.personality_review_scope(auth.uid(),p_import_id) s
      cross join lateral private.personality_review_items(
          auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
      left join private.personality_claims c
        on (c.user_id,c.claim_id,c.receipt)=(auth.uid(),i.claim_id,i.receipt)
      left join private.personality_question_evidence d
        on (d.user_id,d.import_id,d.question_id,d.receipt)=(auth.uid(),i.original_import_id,i.claim_id,i.receipt)
     where i.claim_id=p_id and i.token=p_receipt
$$;
revoke all on function api.personality_claim_evidence(uuid,text,text) from public, anon;
grant execute on function api.personality_claim_evidence(uuid,text,text) to authenticated;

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
    insert into public.personality_question_signals(user_id,import_id) values(who,p_import_id)
        on conflict (user_id) do update set import_id=excluded.import_id, changed_at=clock_timestamp();
    return true;
end;
$$;
revoke all on function api.edit_personality_claim(uuid,text,text,text,text,uuid) from public, anon;
grant execute on function api.edit_personality_claim(uuid,text,text,text,text,uuid) to authenticated;

notify pgrst, 'reload schema';
commit;
