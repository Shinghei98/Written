-- Both the final publisher and a refresh accept only the current sealed envelope.
begin;
do $test$
declare
    policy jsonb := '{"policy_version":"written-card-policy-v2","category":"creator"}';
    card jsonb;
    value jsonb;
begin
    if private.personality_card_selection() <> 'written-cards-15' then
        raise exception 'Unexpected current selector';
    end if;
    card := policy || jsonb_build_object('provenance', jsonb_build_object(
        'policy', policy, 'selection', policy->>'policy_version', 'intent', 'person_preference',
        'stage', 'sealed', 'prediction_sha256', repeat('a',64), 'skip_if_yes', '[]'::jsonb,
        'ontology', jsonb_build_object('selection_version',private.personality_card_selection(),
            'decision','ready','selected',true),
        'structure', jsonb_build_object('nonmusic_identity', true)));
    if private.current_personality_card(card) is distinct from true then
        raise exception 'Verified nonmusic identity refused';
    end if;
    if private.current_personality_card(card #- '{provenance,structure,nonmusic_identity}')
       or private.current_personality_card(jsonb_set(card,'{provenance,ontology,selection_version}',
                                                      '"written-cards-14"')) then
        raise exception 'Missing subject classification or superseded selection accepted';
    end if;
    foreach value in array array['null'::jsonb,'false'::jsonb,'"true"'::jsonb] loop
        if private.current_personality_card(jsonb_set(card,'{provenance,structure,nonmusic_identity}',value)) then
            raise exception 'Invalid subject classification accepted';
        end if;
    end loop;
end;
$test$;
rollback;
