-- The sealed writer and reader both check this generation before using
-- ordinals. Keep historical answers, evidence and corrections intact.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-13'::text
$$;

commit;
