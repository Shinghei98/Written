-- Stop the previous writer before applying this cutover. A release changes
-- neither the input revision nor the job. Never requeue completed imports,
-- relabel old receipts, or reactivate a paused preview during an upgrade.
begin;
set local lock_timeout = '3s';

-- A refresh marker holds the input revision, including a deliberately empty
-- result. Carry only the hold forward. No card or report gets a new stamp.
update private.personality_preview_refreshes
   set policy_version='written-cards-10'
 where policy_version='written-cards-9';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-10'::text
$$;
revoke all on function private.personality_card_selection() from public,anon,authenticated;

-- Keep 0516's graph and receipt requirements. Neither kind of retired
-- operator refresh can become a current card, even with a changed selector.
create or replace function private.current_personality_card(c jsonb)
returns boolean language sql stable security invoker set search_path = '' as $$
    select coalesce(
        c->>'policy_version'='written-card-policy-v2'
        and c#>>'{provenance,selection}'=c->>'policy_version'
        and c#>>'{provenance,ontology,selection_version}'=private.personality_card_selection()
        and c#>>'{provenance,stage}' in ('preview','sealed')
        and c#>'{provenance,ontology,selected}'='true'::jsonb
        and c#>>'{provenance,ontology,decision}' in ('ready','conditional')
        and coalesce(c->'skip_if_yes','[]')='[]'
        and c#>'{provenance,skip_if_yes}'='[]'
        and not (c ?| array['inherit_ids','auto_verify_ids','topic_pair','_refresh'])
        and not ((c->'provenance') ?| array['topic_pair','pair_snapshot','_refresh'])
        and c#>>'{provenance,ontology,comparison_only}' is distinct from 'true'
        and not ((c#>'{provenance,policy}') ?| array['inherit_ids','auto_verify_ids'])
        and (c#>>'{provenance,ontology,decision}'<>'conditional'
             or c ?| array['requires_yes','requires_any_yes'])
        and (c#>>'{provenance,intent}' not in ('activity_preference','game_preference')
             or c ? 'requires_yes'),false)
$$;
revoke all on function private.current_personality_card(jsonb) from public,anon,authenticated;

-- A worker can withdraw all cards or send just an order. There is then no
-- incoming receipt to check. Require the release on the writing transaction
-- too. The stamp conveys no privileges and cannot substitute for a receipt.
create or replace function private.current_personality_writer()
returns boolean language sql stable security invoker set search_path = '' as $$
    select current_setting('written.card_selection',true)
           is not distinct from private.personality_card_selection()
$$;
revoke all on function private.current_personality_writer() from public,anon,authenticated;

-- The deferred import trigger also runs on an ordinary phone upload. Scope
-- its writer stamp to this function. 0516 validates the saved packet's own
-- release, current permissions and source versions before binding any card.
create or replace function private.activate_staged_personality_previews()
returns trigger language plpgsql security definer set search_path = '' as $$
declare
    prior text := current_setting('written.card_selection',true);
begin
    perform set_config('written.card_selection',private.personality_card_selection(),true);
    perform private.activate_personality_previews(new.user_id,(new.extra->>'import_id')::uuid);
    perform set_config('written.card_selection',coalesce(prior,''),true);
    return null;
exception when others then
    -- The failed subtransaction already restored the caller's stamp.
    raise log 'Staged preview unavailable (%)',sqlstate;
    return null;
end;
$$;
revoke all on function private.activate_staged_personality_previews() from public,anon,authenticated;

-- A report can contain claims with no questions. Leave historical headers
-- NULL. Only subsequent inserts take their version from the transaction.
alter table private.personality_claim_reports add column if not exists selection_version text;
alter table private.personality_claim_reports alter column selection_version
    set default current_setting('written.card_selection',true);

-- Keep the original signatures, grants and implementations in place. Insert
-- the same guard at the start of each writer, including the scoped merge
-- called by the five-argument form. Refuse an unexpected function or body
-- instead of installing a partial cutover. The entry is unique in each of
-- 0509, 0516 and 0518. A second application finds the exact guarded entry.
do $migration$
declare
    target record;
    definition text;
    entry text;
    guarded text;
begin
    for target in select * from (values
        ('private.store_personality_questions_0508(uuid,uuid,text,jsonb,text)'::regprocedure,
         'false', $$    if jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;$$),
        ('private.replace_personality_questions(uuid,uuid,text,jsonb,text)'::regprocedure,
         'false', $$    if jsonb_typeof(p_cards) is distinct from 'array' then return false; end if;$$),
        ('private.stage_personality_preview(uuid,text[],text,jsonb,jsonb,text)'::regprocedure,
         'false', $$    if p_owner is null or p_version is null or p_packet is null$$),
        ('private.merge_personality_preview(uuid,uuid,text,jsonb,jsonb,text[])'::regprocedure,
         'null', $$    if jsonb_typeof(p_cards) is distinct from 'array'$$),
        ('private.apply_personality_preview(uuid,uuid,text,jsonb,jsonb,jsonb)'::regprocedure,
         'null', $$    if jsonb_typeof(p_order) is distinct from 'array'$$),
        ('private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])'::regprocedure,
         'false', $$    if jsonb_typeof(p_claims) is distinct from 'array' or p_excluded is null$$)
    ) t(signature,refusal,first_line)
    loop
        select pg_get_functiondef(p.oid) into strict definition
          from pg_proc p join pg_language l on l.oid=p.prolang
         where p.oid=target.signature and l.lanname='plpgsql' and p.prokind='f'
           and not p.prosecdef and p.provolatile='v';
        entry := E'\nbegin\n'||target.first_line||E'\n';
        guarded := E'\nbegin\n    if not private.current_personality_writer() then return '
                   ||target.refusal||E'; end if;\n'||target.first_line||E'\n';
        -- Both full and incremental publication reach this low-level store.
        -- An older writer must not replace the proof beneath a current policy.
        if target.signature='private.store_personality_questions_0508(uuid,uuid,text,jsonb,text)'::regprocedure then
            guarded := guarded || $$    if exists (select from jsonb_array_elements(p_cards) a(card)
                                  where not private.current_personality_card(card)) then return false; end if;
$$;
        end if;
        if strpos(definition,guarded)>0 then continue; end if;
        if cardinality(string_to_array(definition,entry))<>2
           or strpos(definition,'private.current_personality_writer()')>0
        then raise exception 'Unexpected writer body in %',target.signature; end if;
        execute replace(definition,entry,guarded);
        if strpos(pg_get_functiondef(target.signature),guarded)=0
        then raise exception 'Missing writer check in %',target.signature; end if;
    end loop;
end;
$migration$;

-- The page, evidence lookup and edit RPC all use these rows. Retire only
-- model suggestions. Keep explicit decisions with their original wording,
-- evidence, visibility controls and corrections, as well as taps and additions.
create or replace function private.personality_review_items(
    p_owner uuid,p_import_id uuid,p_revision text,p_digest text,p_preview text
) returns table (claim_id text,kind text,label text,reason text,confidence text,
                 original_import_id uuid,revision text,prediction_sha256 text,receipt text,
                 model text,evidence_ids text[],answer text,correction text,hidden boolean,
                 edited boolean,evidence_count integer,ordinal bigint,token text,link_status text)
language sql stable security invoker set search_path = '' as $$
    select i.claim_id,i.kind,i.label,i.reason,
           case when left(i.claim_id,1)='K' and i.answer is null and i.correction is null
                then 'tentative' else '' end,
           i.original_import_id,i.revision,i.prediction_sha256,i.receipt,i.model,i.evidence_ids,
           i.answer,i.correction,i.hidden,i.edited,i.evidence_count,i.ordinal,i.token,null::text
      from private.personality_review_items_0509(p_owner,p_import_id,p_revision,p_digest,p_preview) i
     where left(i.claim_id,1)<>'K' or i.answer is not null or i.correction is not null
        or exists (select from private.personality_claim_reports r
                    where (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
                          (p_owner,p_import_id,p_revision,p_digest)
                      and r.selection_version=private.personality_card_selection())
$$;
revoke all on function private.personality_review_items(uuid,uuid,text,text,text)
    from public,anon,authenticated;

create or replace function api.personality_claim_review(p_import_id uuid)
returns table (payload jsonb) language sql stable security definer set search_path = '' as $$
    select jsonb_build_object(
        'ready',r.user_id is not null,'unavailable',s.fingerprint is not null and r.user_id is null,
        'items',coalesce((
            select jsonb_agg(jsonb_build_object(
                'id',i.claim_id,'kind',i.kind,'label',i.label,'reason',i.reason,'confidence',i.confidence,
                'receipt',i.token,'answer',i.answer,'correction',i.correction,'hidden',i.hidden,
                'added',left(i.claim_id,1)='U','question',left(i.claim_id,1)='Q',
                'edited',i.edited,'evidence_count',i.evidence_count,'link_status',i.link_status
            ) order by i.ordinal,i.claim_id)
              from private.personality_review_items(auth.uid(),p_import_id,s.input_revision,s.fingerprint,s.preview) i
        ),'[]'::jsonb))
      from private.personality_review_scope(auth.uid(),p_import_id) s
      left join private.personality_claim_reports r
        on (r.user_id,r.import_id,r.revision,r.prediction_sha256)=
           (auth.uid(),p_import_id,s.input_revision,s.fingerprint)
       and r.selection_version=private.personality_card_selection()
$$;
revoke all on function api.personality_claim_review(uuid) from public,anon;
grant execute on function api.personality_claim_review(uuid) to authenticated;

commit;
