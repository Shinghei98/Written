-- A saved Personality reply needs a durable handoff to the private worker.
-- One owner has one current reply. Retrying its request must neither postpone
-- analysis nor replace a finished result. Only the worker publishes a receipt.
begin;
set local lock_timeout = '3s';

create table private.personality_jobs (
    user_id uuid primary key,
    source text not null default 'chatgpt' check (source = 'chatgpt'),
    import_id uuid not null,
    revision text not null check (revision ~ '^[0-9a-f]{64}$'),
    ready_at timestamptz not null,
    completed_at timestamptz,
    foreign key (user_id, source)
        references public.source_connections(user_id, source) on delete cascade
);
alter table private.personality_jobs enable row level security;
revoke all on private.personality_jobs from public, anon, authenticated;
create index personality_jobs_pending on private.personality_jobs (ready_at)
    where completed_at is null;

-- No raw text or object names are persisted in the queue. X cleanup can alter
-- a page without changing its count. A photo can be replaced under the same
-- name. The import marker and manifest are rewritten even on unchanged syncs,
-- so the worker separately verifies those files before each handoff.
create function private.personality_revision(p_owner uuid) returns text
language sql stable strict security invoker set search_path = '' set timezone = 'UTC' as $$
    select encode(sha256(convert_to(jsonb_build_array(
        (select jsonb_agg(to_jsonb(c) - 'user_id' order by c.source collate "C")
           from public.source_connections c
          where c.user_id = p_owner and c.source <> 'user'),
        (select jsonb_agg(jsonb_build_array(p.run_id, p.endpoint, p.page_number, p.item_count,
                    encode(sha256(convert_to(p.raw_body, 'UTF8')), 'hex'))
                    order by p.endpoint collate "C", p.page_number)
           from public.x_replay_archive_pages p
           join public.x_replay_archives a using (user_id, run_id)
           join public.source_connections c on c.user_id = a.user_id and c.source = 'twitter'
          where a.user_id = p_owner and a.report is not null and a.captured_at = c.last_distilled_at),
        (select jsonb_agg(jsonb_build_array(o.name, o.version) order by o.name collate "C")
           from storage.objects o
          where o.bucket_id = 'library-photos' and o.name like p_owner::text || '/%'
            and (o.name = p_owner::text || '/recall-consent.json'
                 or (o.name ~ ('^' || p_owner::text || '/[0-9a-f]{32}[.]jpg$')
                     and exists (select from public.source_connections c
                                  where c.user_id = p_owner and c.source = 'photos'))))
    )::text, 'UTF8')), 'hex')
$$;
revoke all on function private.personality_revision(uuid) from public, anon, authenticated;

-- The operator may backfill a current import using the same checks as the app.
-- A marker establishes import origin only. The exporter still checks the
-- actual contents, source decisions, and available evidence before processing.
create function private.enqueue_personality_analysis(p_owner uuid, p_import_id uuid)
returns boolean language plpgsql security invoker set search_path = '' as $$
declare
    current_revision text;
    due timestamptz;
begin
    if p_owner is null or p_import_id is null or p_import_id = '00000000-0000-0000-0000-000000000000'
       or not private.profile_test_eligible(p_owner) then return false; end if;

    -- Serialize with reconnects, publication and concurrent retries. Read the
    -- latest reply only after taking the connection lock.
    perform from public.source_connections
     where user_id = p_owner and source = 'chatgpt' for update;
    if not found or not exists (
        select from storage.objects where bucket_id = 'library-photos'
          and name = p_owner::text || '/internal-import.json'
    ) or not exists (
        select from public.summary_distilled_records d
         where d.user_id = p_owner and d.source = 'chatgpt' and d.data_type = 'personality_v4'
           and d.item_id = 'current' and d.removed_at is null
           and d.extra->>'import_id' = p_import_id::text
           and coalesce(d.extra->>'provider', 'chatgpt') in ('chatgpt', 'claude', 'gemini')
           and coalesce(d.extra->>'lifecycle_state', 'active') = 'active'
           and not exists (select from jsonb_each_text(d.extra) as f(k,v)
               where f.k in ('synthetic','is_synthetic','excluded','is_excluded','removed','revoked',
                             'deleted','removed_at','removed_by_user','revoked_at','excluded_at','deleted_at')
                 and lower(trim(f.v)) not in ('0','','false','none'))
    ) then return false; end if;

    select private.personality_revision(p_owner),
           greatest(now(), max(greatest(c.connected_at, c.last_distilled_at)) + interval '30 seconds')
      into current_revision, due
      from public.source_connections c where c.user_id = p_owner and c.source <> 'user';
    insert into private.personality_jobs as j (user_id, import_id, revision, ready_at)
    values (p_owner, p_import_id, current_revision, due)
    on conflict (user_id) do update
       set import_id = excluded.import_id, revision = excluded.revision,
           ready_at = excluded.ready_at, completed_at = null
     where (j.import_id, j.revision) is distinct from (excluded.import_id, excluded.revision);
    if not found then return true; end if;

    -- The prior receipt no longer proves the current evidence was read.
    -- Append a tombstone directly, preserving the connection's sync timestamp.
    insert into public.distilled_records
        (user_id, source, data_type, item_id, name, creator, detail, extra,
         collected_at, removed_at, removed_reason, distilled_at)
    select d.user_id, d.source, d.data_type, d.item_id, d.name, d.creator, d.detail, d.extra,
           d.collected_at, clock_timestamp(), 'superseded',
           greatest(clock_timestamp(), d.distilled_at + interval '1 microsecond')
      from public.summary_distilled_records d
     where d.user_id = p_owner and d.source = 'chatgpt' and d.data_type = 'personality_result'
       and d.item_id = 'current' and d.removed_at is null;
    return true;
end;
$$;
revoke all on function private.enqueue_personality_analysis(uuid,uuid) from public, anon, authenticated;

create function api.request_personality_analysis(p_import_id uuid) returns boolean
language sql volatile security definer set search_path = '' as $$
    select private.enqueue_personality_analysis(auth.uid(), p_import_id)
$$;
revoke all on function api.request_personality_analysis(uuid) from public, anon;
grant execute on function api.request_personality_analysis(uuid) to authenticated;
notify pgrst, 'reload schema';
commit;
