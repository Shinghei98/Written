-- Muse is another provider of a user-pasted reply. Keep one replaceable
-- chatgpt connection for consent, receipts, withdrawal and corrections.
-- Update only the provider lists in 0544 and the optional campus overlay.
-- Preserve the installed function bodies, ownership and grants otherwise.
do $migration$
declare
    target regprocedure;
    previous text;
    updated text;
    original text;
    replacement text;
begin
    for target, previous, updated in values
        ('private.active_personality_reply(uuid,uuid)'::regprocedure,
         $$coalesce(d.extra->>'provider','chatgpt') in ('chatgpt','claude','gemini')$$,
         $$coalesce(d.extra->>'provider','chatgpt') in ('chatgpt','claude','gemini','muse')$$),
        (to_regprocedure('private.anchor_global_response()'),
         $$case when s in ('claude','gemini') then 'chatgpt' else s end$$,
         $$case when s in ('claude','gemini','muse') then 'chatgpt' else s end$$)
    loop
        -- New installations can receive the separate campus overlay later.
        if target is null then continue; end if;
        original := pg_get_functiondef(target);
        if strpos(original,updated)>0 and strpos(original,previous)=0 then continue; end if;
        if array_length(string_to_array(original,previous),1) is distinct from 2
           or strpos(original,updated)>0 then
            raise exception 'Unexpected provider check in %',target;
        end if;
        replacement := replace(original,previous,updated);
        execute replacement;
        if pg_get_functiondef(target) is distinct from replacement then
            raise exception 'Unexpected Personality function change in %',target;
        end if;
    end loop;
end $migration$;
