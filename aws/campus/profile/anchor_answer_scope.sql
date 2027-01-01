-- Apply after anchors.sql. Keep the private question identity at the tap,
-- before global admission clears the deck. The worker can then distinguish
-- context from a Memory proposition without classifying the owner's wording.
-- Never take a proposition from the client, rewrite prior taps, or expose
-- the hash via the app RPC. Existing answers without a hash remain valid.
do $upgrade$
declare
    src text := pg_get_functiondef('api.answer_campus_anchor(uuid,text,text)'::regprocedure);
    original text := $old$answers=answers||jsonb_build_array(jsonb_build_object('id',p_id,'question',questions->>p_id,'answer',p_answer))$old$;
    replacement text := $new$answers=answers||jsonb_build_array(jsonb_strip_nulls(jsonb_build_object(
            'id',p_id,'question',questions->>p_id,'answer',p_answer,'proposition',propositions->>p_id)))$new$;
begin
    if strpos(src,replacement)>0 then return; end if;
    if cardinality(string_to_array(src,original))<>2 then
        raise exception 'Unexpected campus answer function';
    end if;
    execute replace(src,original,replacement);
end $upgrade$;
