-- Cut over with the previous worker stopped. Migration 0516 checks the
-- projection version both on activation and delivery. Leave all originals,
-- sealed decks, answers, aliases and linked evidence available for audit.
begin;
set local lock_timeout = '3s';

update private.personality_staged_previews
   set selection_version = null
 where selection_version = private.personality_card_selection();

update private.personality_card_policies p
   set selection_version = null
  from private.personality_questions q
 where (p.user_id,p.question_id) = (q.user_id,q.question_id)
   and p.selection_version = private.personality_card_selection()
   and p.prediction_sha256 is null and q.prediction_sha256 is null
   and q.answer is null and q.neutral_at is null;

commit;
