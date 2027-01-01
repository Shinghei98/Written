-- Local upgrade after nova_personality_anchors.sql and anchor_answer_scope.sql.
-- Keep the projected provider and action private. The text alone cannot tell
-- whether two identical questions refer to the same body of observations.
begin;
set local lock_timeout='3s';
set local statement_timeout='45s';

alter table private.campus_anchors
    add column contexts jsonb not null default '{}' check(jsonb_typeof(contexts)='object');
alter table private.campus_corrections
    add column context_binding jsonb check(context_binding is null or
        (source<>'global' and proposition is not null and jsonb_typeof(context_binding)='object')),
    drop constraint campus_corrections_user_id_source_question_id_key,
    add unique nulls not distinct (user_id,source,question_id,context_binding);

-- For ordinary claims use the existing cross-app question identity, including
-- skips and global denials. Context answers qualify only the exact source action.
create or replace function private.anchor_unseen(a private.campus_anchors) returns jsonb
language plpgsql stable set search_path='' as $$
declare node jsonb:=a.tree; binding jsonb;
begin
    while node is not null loop
        binding:=a.contexts->(node->>'id');
        exit when not (exists(
            select from private.campus_corrections c
             where c.user_id=a.user_id and c.source<>'global' and c.question_id=node->>'id'
               and c.context_binding is not distinct from binding)
          or (binding is null and exists(
            select from private.anchor_global_corrections(a.user_id) g where g.question_id=node->>'id'))
          or exists(
            select from private.campus_anchors x cross join lateral jsonb_array_elements(x.answers) v(tap)
             where x.user_id=a.user_id and x.event_id=a.event_id and x.source<>a.source
               and x.state in ('ready','complete') and tap->>'id'=node->>'id'
               and tap->'context' is not distinct from binding and private.anchor_current(x)));
        node:=nullif(node->'skip','null'::jsonb);
    end loop;
    return node;
end $$;

-- Amend only the inspected clauses so owner, grant, ticket, expiry, fee and
-- publication guards survive. The authenticated client still supplies only
-- the run, the server-issued question id and its answer.
do $upgrade$
declare target regprocedure; before_text text; after_text text; src text; changed text;
begin
    for target,before_text,after_text in select * from (values
        ('private.campus_profile_complete(uuid,jsonb)'::regprocedure,
         $a$props jsonb:='{}';$a$,
         $a$props jsonb:='{}'; bindings jsonb:='{}'; ctx jsonb;$a$),
        ('private.campus_profile_complete(uuid,jsonb)'::regprocedure,
         $a$if q ? 'proposition' then$a$,
         $a$if q ? 'context' then
            ctx:=q->'context';
            if jsonb_typeof(ctx) is distinct from 'object' or not q ? 'proposition'
               or p_result ? 'fallback' or not private.nova96_anchor_grant(a)
            then return false; end if;
            if ctx-array['source','action']<>'{}'::jsonb
               or jsonb_typeof(ctx->'source') is distinct from 'string'
               or jsonb_typeof(ctx->'action') is distinct from 'string'
               or length(ctx->>'action') not between 1 and 96
               or ctx->>'action' collate "C" !~ '^[A-Za-z][A-Za-z_, -]*$'
               or btrim(ctx->>'action')<>ctx->>'action'
            then return false; end if;
            if a.source='chatgpt' then
                if ctx->>'source' is distinct from
                    (private.personality_anchor_snapshot(a.user_id)->>'personality_provider')
                then return false; end if;
            elsif not (ctx->>'source'=any(private.anchor_scope(a.source,a.policy)))
            then return false; end if;
            bindings:=bindings||jsonb_build_object(q->>'id',ctx);
        end if;
        if q ? 'proposition' then$a$),
        ('private.campus_profile_complete(uuid,jsonb)'::regprocedure,
         $a$propositions=case when decision$a$,
         $a$contexts=case when decision='null'::jsonb then '{}'::jsonb else bindings end,
        propositions=case when decision$a$),
        ('api.answer_campus_anchor(uuid,text,text)'::regprocedure,
         $a$question_id,question,proposition,answered_at$a$,
         $a$question_id,question,proposition,context_binding,answered_at$a$),
        ('api.answer_campus_anchor(uuid,text,text)'::regprocedure,
         $a$a.propositions->>p_id,clock_timestamp()$a$,
         $a$a.propositions->>p_id,a.contexts->p_id,clock_timestamp()$a$),
        ('api.answer_campus_anchor(uuid,text,text)'::regprocedure,
         $a$and source=a.source and question_id=p_id;$a$,
         $a$and source=a.source and question_id=p_id
            and context_binding is not distinct from a.contexts->p_id;$a$),
        ('api.answer_campus_anchor(uuid,text,text)'::regprocedure,
         $a$'proposition',propositions->>p_id$a$,
         $a$'proposition',propositions->>p_id,'context',contexts->p_id$a$),
        ('private.anchor_source_corrections(uuid,text[])'::regprocedure,
         $a$'proposition',proposition,'sources'$a$,
         $a$'proposition',proposition,'context',context_binding,'sources'$a$),
        ('private.anchor_source_corrections(uuid,text[])'::regprocedure,
         $a$order by source,question_id$a$,
         $a$order by source,question_id,context_binding$a$),
        ('api.revoke_campus_anchors(text)'::regprocedure,
         $a$propositions='{}'$a$,
         $a$propositions='{}',contexts='{}'$a$),
        ('private.anchor_global_admit()'::regprocedure,
         $a$propositions='{}'$a$,
         $a$propositions='{}',contexts='{}'$a$)
    ) v(signature,old_clause,new_clause) loop
        src:=pg_get_functiondef(target);
        if cardinality(string_to_array(src,before_text))<>2 then raise exception 'Unexpected predecessor %',target; end if;
        changed:=replace(src,before_text,after_text);
        execute changed;
        if pg_get_functiondef(target) is distinct from changed then raise exception 'Drift in %',target; end if;
    end loop;
end $upgrade$;
commit;
