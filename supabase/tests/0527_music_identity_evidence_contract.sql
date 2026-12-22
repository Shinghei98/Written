-- Synthetic envelopes for the current sealed writer. No user rows are needed.
begin;
do $test$
declare
    version text := private.personality_card_selection();
    policy jsonb := '{"policy_version":"written-card-policy-v2","category":"creator"}';
    card jsonb;
    artist jsonb;
    form text;
begin
    card := policy || jsonb_build_object('provenance', jsonb_build_object(
        'policy',policy,'selection',policy->>'policy_version','intent','person_preference',
        'stage','sealed','prediction_sha256',repeat('a',64),'skip_if_yes','[]'::jsonb,
        'ontology',jsonb_build_object('selection_version',version,'decision','ready','selected',true)));
    if version is distinct from 'written-cards-14' or not private.current_personality_card(card)
    then raise exception 'Current nonmusic creator refused'; end if;
    if private.current_personality_card(jsonb_set(card,'{provenance,ontology,selection_version}','"written-cards-13"'))
       or private.current_personality_card(jsonb_set(card,'{provenance,stage}','"preview"'))
       or private.current_personality_card(jsonb_set(card,'{provenance,policy,category}','"artist"'))
       or private.current_personality_card(jsonb_set(card,'{provenance,music_rank}','{}'))
    then raise exception 'Stale or inconsistent envelope accepted'; end if;

    foreach form in array array['solo','group'] loop
        -- Matching policy and provenance used to be valid for both artist types.
        artist := policy || jsonb_build_object('category','artist','artist_type',form);
        if private.current_personality_card(jsonb_set(card || artist,'{provenance,policy}',artist))
        then raise exception 'Published a music identity of type %',form; end if;
        if private.current_personality_card(card || jsonb_build_object('artist_type',form))
           or private.current_personality_card(jsonb_set(card,'{provenance,policy,artist_type}',to_jsonb(form)))
        then raise exception 'Accepted artist subtype on generic creator'; end if;
    end loop;
end;
$test$;
rollback;
