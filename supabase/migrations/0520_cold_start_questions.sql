-- All existing activation, delivery and publication checks consult this
-- function. Historical answers and evidence stay bound to their old receipts.
begin;
set local lock_timeout = '3s';

create or replace function private.personality_card_selection()
returns text language sql stable security invoker set search_path = '' as $$
    select 'written-cards-9'::text
$$;
revoke all on function private.personality_card_selection() from public,anon,authenticated;

commit;
