-- The existing job owns the last milestone reached by this evidence revision.
begin;
set local lock_timeout = '3s';

alter table private.personality_jobs add column story_phase smallint not null default 1
    check (story_phase between 1 and 4);

create function private.reset_personality_story_phase() returns trigger
language plpgsql set search_path = '' as $$
begin
    new.story_phase := 1;
    return new;
end;
$$;
revoke all on function private.reset_personality_story_phase() from public, anon, authenticated;
create trigger reset_personality_story_phase
before update on private.personality_jobs for each row
when ((old.import_id, old.revision) is distinct from (new.import_id, new.revision)
      or (old.completed_at is not null and new.completed_at is null))
execute function private.reset_personality_story_phase();

-- The phone reads the milestone and completion together. Only completed jobs
-- need the full, existing evidence-and-receipt check used to open the deck.
create function api.personality_story_status(p_import_id uuid)
returns table(import_id uuid, provider text, revision text, phase smallint, completed boolean)
language sql stable security definer set search_path = '' as $$
    select j.import_id, coalesce(d.extra->>'provider','chatgpt'), j.revision, j.story_phase,
           case when j.completed_at is null then false else exists (
               select from private.personality_question_scope(j.user_id,j.import_id) s
                where s.input_revision = j.revision
           ) end
      from private.personality_jobs j
      join public.summary_distilled_records d
        on d.user_id=j.user_id and d.source=j.source and d.data_type='personality_v4'
       and d.item_id='current' and d.removed_at is null and d.extra->>'import_id'=j.import_id::text
     where j.user_id=(select auth.uid()) and j.import_id=p_import_id;
$$;
revoke all on function api.personality_story_status(uuid) from public, anon;
grant execute on function api.personality_story_status(uuid) to authenticated;
notify pgrst, 'reload schema';
commit;
