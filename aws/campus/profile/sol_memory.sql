-- Apply after 0551 and the current campus profile schema. The claim publisher
-- retains its writer and revision gates. No new RPC, table privilege or role.
begin;
set local lock_timeout='3s';

alter table private.personality_claims
    add column sol_proposition text,
    add column sol_answer text,
    add constraint sol_memory_identity check (sol_proposition is null or
        (model='gpt-6.2-sol' and sol_proposition ~ '^[a-f0-9]{64}$'
         and claim_id='K'||left(sol_proposition,32))),
    add constraint sol_memory_confirmation check (sol_answer is null or
        (sol_proposition is not null and confidence='supported' and sol_answer in ('yes','favourite')));

-- Replace only the two insert expressions and two read expressions in the
-- existing functions. Abort on schema drift so old overlays cannot be mixed.
do $install$
declare
    edit record;
    before text;
    after text;
    visible text := 'c.sol_answer is not null and i.answer is null and not i.hidden and not i.edited and i.correction is null';
begin
    for edit in select * from (values
        ('private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])'::regprocedure,
         'evidence_score,term_id,term_label,term_action)',
         'evidence_score,term_id,term_label,term_action,sol_proposition,sol_answer)'),
        ('private.publish_personality_claims(uuid,uuid,text,text,jsonb,text[])'::regprocedure,
         $q$c->>'term_id',c->>'term_label',c->>'term_action'$q$,
         $q$c->>'term_id',c->>'term_label',c->>'term_action',c->>'sol_proposition',c->>'sol_answer'$q$),
        ('api.personality_claim_review(uuid)'::regprocedure,
         $q$'answer',coalesce(i.answer,case when f.question_id is not null then 'yes' end)$q$,
         $q$'answer',coalesce(i.answer,case when f.question_id is not null or ($q$||visible||$q$) then 'yes' end)$q$),
        ('api.personality_claim_review(uuid)'::regprocedure,
         $q$'favourite',coalesce(f.favourite,false)$q$,
         $q$'favourite',case when $q$||visible||$q$ then c.sol_answer='favourite' else coalesce(f.favourite,false) end$q$)
    ) as edits(signature, fragment, replacement)
    loop
        before := pg_get_functiondef(edit.signature);
        if cardinality(string_to_array(before,edit.fragment)) <> 2 then
            raise exception 'Unexpected Sol memory function %',edit.signature;
        end if;
        after := replace(before,edit.fragment,edit.replacement);
        execute after;
        if pg_get_functiondef(edit.signature) is distinct from after then
            raise exception 'Sol memory installation drift %',edit.signature;
        end if;
    end loop;
end $install$;
commit;
