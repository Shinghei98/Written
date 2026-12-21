-- Synthetic feedback only. Run after 0519.
begin;
set local lock_timeout = '3s';

create function pg_temp.check_feedback(who uuid, prior uuid, step text, changed boolean default true)
returns uuid language plpgsql as $$
declare
    current_id uuid;
begin
    select generation into current_id from private.personality_source_generations
     where user_id=who and source='@feedback';
    if (current_id is distinct from prior) <> changed or (changed and current_id is null)
    then raise exception 'Unexpected feedback generation after %',step; end if;
    return current_id;
end;
$$;

do $test$
declare
    who uuid := gen_random_uuid();
    other uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    q text := 'Q'||repeat('1',24);
    k text := 'C'||repeat('1',32);
    deferred text := 'Q'||repeat('2',24);
    v uuid;
begin
    insert into auth.users(id,email) values(who,who::text||'@example.invalid'),
                                          (other,other::text||'@example.invalid');
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(other,'chatgpt');
    insert into private.personality_concept_aliases(user_id,question_id,concept_key) values(who,q,k);
    perform pg_temp.check_feedback(who,null,'first unreviewed card',false);

    insert into private.personality_response_history(user_id,import_id,question_id,concept_key,response)
    values(who,reply,q,k,'yes');
    v := pg_temp.check_feedback(who,null,'swipe');
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,'Q'||repeat('3',24),'C'||repeat('3',32)),(other,q,k);
    perform pg_temp.check_feedback(who,v,'unrelated spellings',false);
    perform pg_temp.check_feedback(other,null,'another owner’s answer',false);
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,'Q'||repeat('4',24),k);
    v := pg_temp.check_feedback(who,v,'new spelling of answered concept');
    update private.personality_concept_aliases set concept_key='C'||repeat('5',32)
     where user_id=who and question_id=q;
    v := pg_temp.check_feedback(who,v,'corrected alias');

    insert into private.personality_claim_edits(user_id,edit_id,import_id,claim_id,operation,value,
        request_sha256,original_import_id,kind,label,evidence_ids)
    values(who,gen_random_uuid(),reply,'K'||repeat('6',32),'no','',repeat('a',64),
           reply,'interest','Synthetic interest','{}');
    v := pg_temp.check_feedback(who,v,'claim edit');
    insert into private.personality_question_deferrals(user_id,import_id,question_id)
    values(who,reply,deferred);
    v := pg_temp.check_feedback(who,v,'deferral');
    insert into private.personality_concept_aliases(user_id,question_id,concept_key)
    values(who,deferred,'C'||repeat('2',32));
    v := pg_temp.check_feedback(who,v,'alias bound after deferral');
    delete from private.personality_question_deferrals where user_id=who and import_id=reply;
    perform pg_temp.check_feedback(who,v,'removed deferral');
end;
$test$;
rollback;
