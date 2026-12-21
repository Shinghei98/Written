-- Synthetic, transaction-local checks of the same RPC the phone calls.
begin;
set local lock_timeout = '3s';
set local written.card_selection = 'written-cards-10';
do $test$
declare
    who uuid := gen_random_uuid();
    reply uuid := gen_random_uuid();
    rev text;
    cards jsonb;
    ids text[];
    first_rank jsonb;
    answers jsonb;
    prior_artist jsonb;
begin
    if has_function_privilege('anon','api.personality_questions(uuid)','execute')
       or has_function_privilege('authenticated','private.personality_music_rank(jsonb)','execute')
       or not has_function_privilege('authenticated','api.personality_questions(uuid)','execute')
    then raise exception 'Unexpected reader privileges'; end if;
    insert into auth.users(id,email) values(who,who::text||'@example.invalid');
    perform set_config('request.jwt.claim.sub',who::text,true);
    insert into public.source_connections(user_id,source) values(who,'chatgpt'),(who,'apple_music');
    insert into public.distilled_records(user_id,source,data_type,item_id,detail,extra,collected_at)
    values(who,'chatgpt','personality_v4','current','Synthetic reply',jsonb_build_object('import_id',reply),now());
    insert into storage.objects(bucket_id,name,owner_id,version)
    values('library-photos',who::text||'/internal-import.json',who::text,'1');
    rev := private.personality_preview_revision(who);

    -- Thirty candidates plus one unrelated row. Prove another session's
    -- answer and a different implementation's answer never enter the deck.
    with terms as (
        select n,'Q'||lpad(to_hex(n),24,'0') as q,'C'||lpad(to_hex(n),32,'0') as k,
               'Do you like music '||n||'?' as wording,
               case when n=1 then '{"category":"genre","policy_version":"written-card-policy-v2"}'::jsonb
                    else jsonb_build_object('category','artist','policy_version','written-card-policy-v2',
                              'artist_type',case when n%2=0 then 'solo' else 'group' end) end as policy
          from generate_series(1,33) n
    )
    select jsonb_agg(policy||jsonb_build_object(
        'id',q,'question',wording,'concept_key',k,'sources',array['apple_music'],'skip_if_yes','[]'::jsonb,
        'provenance',private.bind_personality_preview(who,reply,rev,jsonb_build_object(
            'schema','written-swipe-v1','owner',who,'prediction_sha256',null,'stage','preview',
            'selection',policy->>'policy_version','policy',policy,'question_id',q,
            'intent',case when n=1 then 'concept_preference' else 'person_preference' end,
            'concept_key',k,'dependencies',array['apple_music'],'skip_if_yes','[]'::jsonb,
            'wording_sha256',encode(sha256(convert_to(wording,'UTF8')),'hex'),
            'model','synthetic','evidence_ids',array['E'||n],
            'implementation',case when n=32 then 'other' else 'current' end,
            'ontology',jsonb_build_object('selection_version',private.personality_card_selection(),
                      'selected',true,'decision','ready','proposition',repeat('1',64))
        )||case when n=33 then '{}'::jsonb else jsonb_build_object('music_rank',jsonb_build_object(
            'id',q,'session',case when n=31 then 'another' else 'this' end,
            'strategy','overlap','score',500000000,
            'role',case when n=1 then 'genre' else 'modern.performer' end,'action','Explicit like',
            'genres',array[k],'area',k,'releases',array['opaque'],
            'private_field','private','answered',array['stale'])) end))
        order by n) into cards from terms;
    -- An earlier unanswered artist required a genre Yes. The fresh, signed
    -- parent-free policy must replace that edge rather than inherit it.
    prior_artist := jsonb_set(cards->1,'{requires_yes}',cards#>'{0,id}');
    prior_artist := jsonb_set(prior_artist,'{provenance}',private.bind_personality_preview(who,reply,rev,
        jsonb_set(jsonb_set((prior_artist->'provenance')-array['receipt','import_id','revision','music_rank'],
                            '{policy,requires_yes}',cards#>'{0,id}'),'{ontology,decision}','"conditional"')));
    if private.replace_personality_questions(who,reply,rev,jsonb_build_array(cards->0,prior_artist),null)
       is distinct from true
    then raise exception 'Old conditional artist setup failed'; end if;
    if (select count(*) from api.personality_questions(reply))<>1
    then raise exception 'Old gate was not applied'; end if;
    if private.replace_personality_questions(who,reply,rev,cards,null) is distinct from true
    then raise exception 'Synthetic deck not published'; end if;
    set local role authenticated;
    select array_agg(id order by "position") into ids from api.personality_questions(reply);
    if cardinality(ids) is distinct from 33
       or not api.answer_personality_question(reply,ids[31],true)
       or not api.answer_personality_question(reply,ids[32],true)
    then raise exception 'Setup failed'; end if;
    select music_rank into strict first_rank from api.personality_questions(reply) where "position"=1;
    if first_rank->'answered' is distinct from '[]'::jsonb
       or first_rank->>'id' is distinct from cards#>>'{0,id}'
       or first_rank ?| array['private_field','receipt','evidence_ids','owner']
       or first_rank->'score' is distinct from '500000000'::jsonb
       or (select count(music_rank) from api.personality_questions(reply))<>30
       or (select count(*) from api.personality_questions(reply) where music_rank ? 'answered')<>1
       or exists(select from api.personality_questions(reply) where "position"=33 and music_rank is not null)
    then raise exception 'Unscoped rank or residual answers'; end if;
    if not api.answer_personality_question(reply,ids[1],true)
       or not api.answer_personality_question(reply,ids[1],true)
       or not api.answer_personality_question(reply,ids[2],false)
       or not api.neutral_personality_question(reply,ids[3])
    then raise exception 'Swipe refused'; end if;
    select music_rank->'answered' into strict answers from api.personality_questions(reply) where "position"=4;
    if jsonb_array_length(answers) is distinct from 3
       or answers->0 is distinct from ((first_rank-'answered')||'{"answer":"yes"}'::jsonb)
       or answers#>>'{1,answer}' is distinct from 'no' or answers#>>'{2,answer}' is distinct from 'neutral'
       or exists(select from api.personality_questions(reply) where "position"<=3)
    then raise exception 'Incorrect session restoration'; end if;
    reset role;
    insert into private.personality_claim_edits(user_id,edit_id,import_id,claim_id,operation,value,
        request_sha256,original_import_id,question_id,kind,label,evidence_ids)
    values(who,gen_random_uuid(),reply,'hidden','hide','',repeat('a',64),reply,
           first_rank->>'id','interest','Hidden style','{}');
    set local role authenticated;
    select music_rank->'answered' into strict answers from api.personality_questions(reply) where "position"=4;
    if jsonb_array_length(answers) is distinct from 2 or answers#>>'{0,answer}' is distinct from 'no'
       or exists(select from api.personality_questions(gen_random_uuid()))
    then raise exception 'Hidden or wrong-import response surfaced'; end if;
    perform set_config('request.jwt.claim.sub',gen_random_uuid()::text,true);
    if exists(select from api.personality_questions(reply))
    then raise exception 'Another owner could see this session'; end if;
end;
$test$;
rollback;
