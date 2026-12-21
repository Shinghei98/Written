-- Carry the worker's session features on the existing authenticated deck read.
-- A phone can rank locally between reads. No extra queue or mutable score table.
begin;
set local lock_timeout = '3s';

-- Return only the fields used for ranking. Never send an entire receipt,
-- evidence, or any cached answers included in a worker payload.
create or replace function private.personality_music_rank(proof jsonb)
returns jsonb language sql immutable strict security invoker set search_path = '' as $$
    select jsonb_build_object(
        'id',proof->'question_id','session',m->'session','strategy',m->'strategy',
        'score',m->'score','role',m->'role','action',m->'action',
        'releases',m->'releases','genres',m->'genres','area',m->'area')
      from (values (proof->'music_rank')) v(m)
     where jsonb_typeof(m)='object' and m->>'session'<>''
$$;
revoke all on function private.personality_music_rank(jsonb) from public,anon,authenticated;

-- The extra nullable result column requires replacing the function in this
-- transaction. Keep the same visible queue, current scope and opaque tap token.
drop function api.personality_questions(uuid);
create function api.personality_questions(p_import_id uuid)
returns table (id text,question text,"position" integer,skip_if_yes text[],music_rank jsonb)
language sql stable security definer set search_path = '' as $$
    with pending as materialized (
        select * from private.visible_personality_questions(auth.uid(),p_import_id)
    ), batches as materialized (
        select r.revision, s.fingerprint
          from (select revision, bool_or(prediction_sha256 is null) as open_batch
                  from pending group by revision) r
          cross join lateral private.personality_question_scope(
              auth.uid(),p_import_id,case when r.open_batch then r.revision end
          ) s
         where r.revision = s.input_revision or (s.fingerprint is null and r.revision = s.preview)
    ), playable as materialized (
        select q.card_id,q.question,q.ordinal,q.parents,
               private.personality_music_rank(c.provenance) as features,
               c.provenance->>'implementation' as implementation
          from pending q join batches b on q.revision = b.revision
           and q.prediction_sha256 is not distinct from b.fingerprint
          join private.personality_questions c
            on c.user_id=auth.uid() and c.import_id=p_import_id and c.card_id=q.card_id
    )
    select p.card_id,p.question,p.ordinal,p.parents,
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
             else p.features end
      from playable p order by p.ordinal
$$;
revoke all on function api.personality_questions(uuid) from public,anon;
grant execute on function api.personality_questions(uuid) to authenticated;
notify pgrst, 'reload schema';
commit;
