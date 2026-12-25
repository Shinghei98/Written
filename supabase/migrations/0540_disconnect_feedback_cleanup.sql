-- Removing a Personality connection cascades through its private feedback.
-- The signed-in owner can remove the connection. The trigger maintains the
-- feedback generation with its own permissions, as it does for worker writes.
begin;
set local lock_timeout = '3s';

alter function private.touch_personality_feedback() security definer;

commit;
