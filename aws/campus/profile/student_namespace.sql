-- Initialize a distinct student publication and interview space. No schema
-- owner or worker gets a new privilege on existing application objects.
create schema student_private;
create schema student_api;
create schema student_gateway;
revoke all on schema student_private,student_api,student_gateway
    from public,anon,authenticated,service_role;
set local check_function_bodies = off;

-- Scope rows live only in the student space. Deleting an Auth account cascades
-- here. No triggers or foreign keys are installed on the shared source tables.
create table student_private.source_scope (
    user_id uuid not null references auth.users(id) on delete cascade,
    source text not null,
    connected_at timestamptz not null,
    primary key(user_id,source)
);
alter table student_private.source_scope enable row level security;
create table student_private.results (like public.distilled_records including all);
alter table student_private.results add constraint result_scope
   foreign key (user_id,source) references student_private.source_scope on delete cascade,
   add check(source='chatgpt' and data_type='personality_result' and item_id='current');
alter table student_private.results enable row level security;

-- Build private copies of the existing stable contract. Never copy a row,
-- sequence, policy, owner grant, trigger on shared storage, or service secret.
create function pg_temp.student_body(original text) returns text
language plpgsql as $student$
declare body text;
begin
    body:=regexp_replace(original,'\mprivate\.','student_private.','g');
    body:=regexp_replace(body,'\mapi\.','student_api.','g');
    body:=regexp_replace(body,
        'student_private\.(import_storage_root|current_import_objects|profile_test_eligible|x_replay_config|origin_art)(\M)',
        'private.\1\2','g');
    body:=replace(body,'public.summary_distilled_records','student_private.summary_distilled_records');
    body:=replace(body,'into public.distilled_records','into student_private.results');
    if body like 'CREATE OR REPLACE FUNCTION student_private.protect_personality_claim_edit(%' then
        -- Review receipts are append-only until their *student* scope ends.
        body:=replace(body,'public.source_connections','student_private.source_scope');
    end if;
    body:=replace(body,'REFERENCES public.source_connections','REFERENCES student_private.source_scope');
    body:=replace(body,'REFERENCES public.users','REFERENCES auth.users');
    return body;
end $student$;

do $tables$
declare r record; tc regclass; body text;
begin
    for r in select c.oid, c.relname from pg_class c
       where c.relkind='r' and
         c.relnamespace='private'::regnamespace and (c.relname like 'personality\_%' or c.relname='memory_hometowns')
    loop
        execute format('create table student_private.%I (like %s including all)', r.relname, r.oid::regclass);
        execute format('alter table student_private.%I enable row level security', r.relname);
    end loop;
    for r in select c.relname,k.conname,pg_get_constraintdef(k.oid) as ddl
       from pg_constraint k join pg_class c on c.oid=k.conrelid
       where k.contype='f' and c.relnamespace='private'::regnamespace
            and (c.relname like 'personality\_%' or c.relname='memory_hometowns')
    loop
        body:=pg_temp.student_body(r.ddl);
        if body !~ 'REFERENCES (auth\.users|student_private\.)' then
            raise exception 'Unexpected link on %',r.relname;
        end if;
        execute format('alter table student_private.%I add constraint %I %s',r.relname,r.conname,body);
    end loop;
    if exists(select from pg_attrdef a join pg_class c on c.oid=a.adrelid
              where c.relnamespace='student_private'::regnamespace
                and pg_get_expr(a.adbin,a.adrelid) ~ '(nextval\(|\mprivate\.)')
    then raise exception 'A default binds a non-student object'; end if;
end $tables$;

-- A stale link invalidates all dependent receipts immediately, before the
-- first explicit purge or reconnect. Keep only raw imports from shared storage.
create function student_private.inputs_current(who uuid) returns boolean
language sql stable strict set search_path='' as $$
    select not exists (
        select from student_private.source_scope s
        where s.user_id=who and not exists (
            select from public.source_connections c
            where (c.user_id,c.source,c.connected_at)=(s.user_id,s.source,s.connected_at)))
$$;
create view student_private.summary_distilled_records with (security_invoker=true) as
    select d.* from public.summary_distilled_records d where d.data_type<>'personality_result'
    union all
    (select distinct on (d.user_id,d.source,d.data_type,d.item_id)
        d.user_id,d.source,d.data_type,d.item_id,d.name,d.creator,d.detail,
        d.extra,d.collected_at,d.removed_at,d.removed_reason,d.distilled_at
    from student_private.results d where student_private.inputs_current(d.user_id)
    order by 1,2,3,4,12 desc);
do $clone$
declare r record; body text; item text;
begin
    for r in select p.oid from pg_proc p
      where p.prokind='f' and (
          (p.pronamespace='private'::regnamespace and
            (p.proname like '%personality%' or p.proname in
                ('hometown_countries','valid_hometown','fill_memory_hometown','origin_art_style')))
          or (p.pronamespace='api'::regnamespace and
              (p.proname like '%personality%' or p.proname in ('memory_hometown','save_memory_hometown'))))
    loop
        body:=pg_temp.student_body(pg_get_functiondef(r.oid));
        if body !~ '^CREATE OR REPLACE FUNCTION student_(private|api)\.'
            or body ~* '\m(insert into|delete from|update) (public|private|api)\.'
        then raise exception 'Unexpected student dependency on %',r.oid::regprocedure; end if;
        execute body;
    end loop;
    foreach item in array array['current_personality_photos','personality_photo_cutoffs',
                                'agreed_hometowns','report_hometowns']
    loop
        body:=pg_temp.student_body(pg_get_viewdef(('private.'||item)::regclass,false));
        execute format('create view student_private.%I with (security_invoker=true) as %s',item,body);
    end loop;
    for r in select t.oid from pg_trigger t join pg_class c on c.oid=t.tgrelid
       where not t.tgisinternal and c.relnamespace='private'::regnamespace
         and (c.relname like 'personality\_%' or c.relname='memory_hometowns')
         and t.tgname not in ('campus_profile_reset','notify_grow_report','anchor_global_response','forget_replaced_pet_art')
    loop
        body:=pg_temp.student_body(pg_get_triggerdef(r.oid));
        if body !~ ' ON student_private\.' or body !~ 'EXECUTE FUNCTION student_private\.'
        then raise exception 'Unexpected trigger target'; end if;
        execute body;
    end loop;
end $clone$;
drop function pg_temp.student_body(text);
set local check_function_bodies = on;
