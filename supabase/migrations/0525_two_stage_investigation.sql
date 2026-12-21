-- Stop the old writer before cutover. The existing writer guard rejects
-- source-level inference and previously sealed decks after this change.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-12'::text
$$;

-- Keep votes, edits and receipts. Retire only prior-generation projections.
delete from private.personality_card_policies
 where selection_version is distinct from private.personality_card_selection();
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

commit;
