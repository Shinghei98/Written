-- 0487 — a trip is forgotten with its flights.
--
-- **Disconnect all deleted the flights and kept the trips.** Seen
-- 2026-11-21 while preparing Google's verification video: the owner's
-- account had run Disconnect all on 2026-11-07, every calendar
-- observation was `deleted`, and yet one recompute later Memories said
-- "Trip to Hong Kong", "Trip to St. Louis" and "Trip to Cancún" again —
-- Cancún from a calendar that is no longer connected at all.
--
-- `api.forget_distillation` (0238) names the vault's evidence tables and
-- none of the calendar lane's derived ones, all of which arrived later
-- (0416-0435). The scorer's `TRAVEL_PLACES` reads
-- `scheduled_travel_candidates` in ('candidate', 'eligible') and
-- `booked_activity_candidates` not 'cancelled'; nothing moved either, so
-- every recompute re-asserted the trips from records whose sources had
-- been erased. The same gap left `source_location_evidence` — event
-- locations in the clear under `ris_lab_plaintext_v1` — unredacted, the
-- exact defect 0238 closed for `source_text_evidence`.
--
-- **A second, quieter effect**: `build_travel_journeys_deterministic`
-- refuses a flight as a `duplicate_read` when a non-cancelled segment
-- already holds the same destination and departure. A stale segment
-- left by an erasure therefore blocks the person's own fresh reading of
-- the same flight after they reconnect. Cancelling the segment is what
-- lets the reconnected flight through; the builder needs no change.
--
-- **Retired, not deleted**, by the rule this project keeps for derived
-- state: candidates `expired`, journeys / segments / bookings
-- `cancelled`. Location text is *redacted* (text nulled, state
-- `deleted`) in the same shape as 0238's step 3d.
--
-- **Order is forced by `guard_scheduled_travel_journey_terminal`**: an
-- update to a candidate looks up its journey's terminal segment and
-- requires both to be not-cancelled, so candidates expire *before* the
-- journeys and segments under them are cancelled. The current-
-- classification checks on these tables are written to be skipped under
-- `written.calendar_v03_sanitizing`, which is what an erasure is: the
-- classifications stop being current precisely because the observations
-- were just deleted.
--
-- **Each candidate expires in its own exception block**, so one row a
-- guard refuses cannot roll back a person's whole Disconnect all — the
-- failure the owner already met once (0486). Refusals are counted and
-- returned, never swallowed.
--
-- Every UPDATE carries a WHERE (0486's rule: pg-safeupdate is loaded for
-- PostgREST sessions).

begin;

-- ---------------------------------------------------------------------------
-- 1. The calendar lane's derived state, retired for one person.
-- ---------------------------------------------------------------------------

create or replace function semantic_private.forget_calendar_derivations(p_user uuid)
returns jsonb
language plpgsql
security definer
set search_path = ''
as $$
declare
  candidate record;
  expired integer := 0;
  refused integer := 0;
  journeys integer := 0;
  segments integer := 0;
  bookings integer := 0;
  locations integer := 0;
begin
  perform set_config('written.calendar_v03_sanitizing', '1', true);

  for candidate in
    select id from semantic_private.scheduled_travel_candidates
     where user_id = p_user and candidate_state in ('candidate', 'eligible')
  loop
    begin
      update semantic_private.scheduled_travel_candidates
         set candidate_state = 'expired'
       where id = candidate.id and user_id = p_user;
      expired := expired + 1;
    exception when others then
      refused := refused + 1;
    end;
  end loop;

  update semantic_private.travel_journeys
     set journey_state = 'cancelled'
   where user_id = p_user and journey_state <> 'cancelled';
  get diagnostics journeys = row_count;

  update semantic_private.travel_segments
     set segment_state = 'cancelled'
   where user_id = p_user and segment_state <> 'cancelled';
  get diagnostics segments = row_count;

  update semantic_private.booked_activity_candidates
     set booking_state = 'cancelled'
   where user_id = p_user and booking_state <> 'cancelled';
  get diagnostics bookings = row_count;

  update semantic_private.source_location_evidence
     set refresh_status = 'deleted',
         deleted_at     = now(),
         encrypted_text = null
   where user_id = p_user and refresh_status <> 'deleted';
  get diagnostics locations = row_count;

  perform set_config('written.calendar_v03_sanitizing', '0', true);

  return jsonb_build_object(
    'travel_candidates_expired', expired,
    'travel_candidates_refused', refused,
    'journeys_cancelled', journeys,
    'segments_cancelled', segments,
    'bookings_cancelled', bookings,
    'location_text_redacted', locations
  );
end;
$$;

revoke all on function semantic_private.forget_calendar_derivations(uuid)
  from public, anon, authenticated;

-- ---------------------------------------------------------------------------
-- 2. Disconnect all names them. 0238's body verbatim, plus step 3e.
-- ---------------------------------------------------------------------------

create or replace function api.forget_distillation()
returns jsonb
language plpgsql
security definer
set search_path = ''
set statement_timeout to '60s'
as $$
declare
  me uuid := auth.uid();
  retired integer := 0;
  excluded_rows integer := 0;
  redacted integer := 0;
  withdrawn integer := 0;
  quarantined integer := 0;
  text_redacted integer := 0;
  calendar jsonb;
begin
  if me is null then
    raise exception 'not signed in' using errcode = '28000';
  end if;

  perform set_config('written.forget_distillation_v031', '1', true);

  update semantic_private.user_assertions
     set machine_state = 'inactive', updated_at = now()
   where user_id = me
     and assertion_origin = 'inferred'
     and machine_state <> 'inactive';
  get diagnostics retired = row_count;

  update semantic_private.observations
     set lifecycle_state = 'deleted',
         exclusion_code  = 'user_deleted',
         excluded_at     = now()
   where user_id = me
     and lifecycle_state <> 'deleted';
  get diagnostics excluded_rows = row_count;

  update semantic_private.raw_source_records
     set lifecycle_state   = 'deleted',
         deleted_at        = now(),
         encrypted_payload = null,
         raw_blob_ref      = null
   where user_id = me
     and lifecycle_state <> 'deleted';
  get diagnostics redacted = row_count;

  -- 3d (0238): the retained provider text.
  update semantic_private.source_text_evidence
     set refresh_status = 'deleted',
         deleted_at     = now(),
         encrypted_text = null
   where user_id = me
     and refresh_status <> 'deleted';
  get diagnostics text_redacted = row_count;

  -- **3e (0487): what the calendar lane built from those observations.**
  -- Trips, their legs, bookings and the location text. Without it the
  -- next recompute re-asserts every trip from records whose sources were
  -- just erased.
  calendar := semantic_private.forget_calendar_derivations(me);

  update semantic_private.user_term_candidates
     set lifecycle_state = 'withdrawn', updated_at = now()
   where user_id = me
     and lifecycle_state <> 'withdrawn';
  get diagnostics withdrawn = row_count;

  update semantic_private.provisional_entities
     set identity_state = 'quarantined', updated_at = now()
   where user_id = me
     and scope = 'user'
     and identity_state <> 'quarantined';
  get diagnostics quarantined = row_count;

  delete from semantic_private.source_connections
   where user_id = me;

  if excluded_rows > 0 or redacted > 0 or retired > 0
     or withdrawn > 0 or quarantined > 0 or text_redacted > 0
     or (calendar ->> 'travel_candidates_expired')::integer > 0
     or (calendar ->> 'bookings_cancelled')::integer > 0
     or (calendar ->> 'location_text_redacted')::integer > 0 then
    insert into semantic_private.user_state_versions (user_id, revision)
    values (me, 1)
    on conflict (user_id) do update
    set revision = semantic_private.user_state_versions.revision + 1,
        updated_at = now();
  end if;

  return jsonb_build_object(
    'assertions_retired', retired,
    'observations_excluded', excluded_rows,
    'records_redacted', redacted,
    'source_text_redacted', text_redacted,
    'candidates_withdrawn', withdrawn,
    'provisionals_quarantined', quarantined,
    'calendar', calendar
  );
end;
$$;

-- ---------------------------------------------------------------------------
-- 3. The people already owed it: derived state whose sources are deleted.
-- ---------------------------------------------------------------------------
--
-- Not "everyone who ever disconnected" — a row is retired only where the
-- observation it was built from is `deleted`, so a person who reconnected
-- and was re-read keeps whatever their current observations support.

do $$
declare
  row_id uuid;
  expired integer := 0;
  refused integer := 0;
  n integer;
begin
  perform set_config('written.calendar_v03_sanitizing', '1', true);

  -- Candidates first (the terminal guard needs their journey intact).
  -- A candidate is stale when its journey has no leg left on a live
  -- observation.
  for row_id in
    select c.id
      from semantic_private.scheduled_travel_candidates c
     where c.candidate_state in ('candidate', 'eligible')
       and not exists (
         select 1
           from semantic_private.travel_journey_segments js
           join semantic_private.travel_segments s
             on s.id = js.segment_id and s.user_id = js.user_id
           join semantic_private.observations o
             on o.id = s.source_observation_id and o.user_id = s.user_id
          where js.journey_id = c.travel_journey_id
            and o.lifecycle_state <> 'deleted')
  loop
    begin
      update semantic_private.scheduled_travel_candidates
         set candidate_state = 'expired'
       where id = row_id;
      expired := expired + 1;
    exception when others then
      refused := refused + 1;
      raise notice '0487: candidate % refused: %', row_id, sqlerrm;
    end;
  end loop;

  update semantic_private.travel_journeys j
     set journey_state = 'cancelled'
   where j.journey_state <> 'cancelled'
     and not exists (
       select 1
         from semantic_private.travel_journey_segments js
         join semantic_private.travel_segments s
           on s.id = js.segment_id and s.user_id = js.user_id
         join semantic_private.observations o
           on o.id = s.source_observation_id and o.user_id = s.user_id
        where js.journey_id = j.id
          and o.lifecycle_state <> 'deleted');

  update semantic_private.travel_segments s
     set segment_state = 'cancelled'
    from semantic_private.observations o
   where o.id = s.source_observation_id and o.user_id = s.user_id
     and o.lifecycle_state = 'deleted'
     and s.segment_state <> 'cancelled';

  update semantic_private.booked_activity_candidates b
     set booking_state = 'cancelled'
    from semantic_private.observations o
   where o.id = b.source_observation_id and o.user_id = b.user_id
     and o.lifecycle_state = 'deleted'
     and b.booking_state <> 'cancelled';

  update semantic_private.source_location_evidence l
     set refresh_status = 'deleted', deleted_at = now(), encrypted_text = null
    from semantic_private.observations o
   where o.id = l.observation_id and o.user_id = l.user_id
     and o.lifecycle_state = 'deleted'
     and l.refresh_status <> 'deleted';

  perform set_config('written.calendar_v03_sanitizing', '0', true);
  raise notice '0487: % stale trip candidates expired, % refused', expired, refused;

  -- -------------------------------------------------------------------------
  -- 4. What must stay true — the transformation, not the precondition, so
  --    it answers the same on an empty replay and on production.
  -- -------------------------------------------------------------------------

  select count(*) into n
    from semantic_private.travel_segments s
    join semantic_private.observations o
      on o.id = s.source_observation_id and o.user_id = s.user_id
   where o.lifecycle_state = 'deleted' and s.segment_state <> 'cancelled';
  if n > 0 then
    raise exception '0487: % segments still stand on deleted observations', n;
  end if;

  select count(*) into n
    from semantic_private.booked_activity_candidates b
    join semantic_private.observations o
      on o.id = b.source_observation_id and o.user_id = b.user_id
   where o.lifecycle_state = 'deleted' and b.booking_state <> 'cancelled';
  if n > 0 then
    raise exception '0487: % bookings still stand on deleted observations', n;
  end if;

  select count(*) into n
    from semantic_private.source_location_evidence l
    join semantic_private.observations o
      on o.id = l.observation_id and o.user_id = l.user_id
   where o.lifecycle_state = 'deleted' and l.encrypted_text is not null;
  if n > 0 then
    raise exception '0487: % location texts survive their deleted observations', n;
  end if;

  if refused > 0 then
    raise exception '0487: % stale trip candidates could not be expired', refused;
  end if;

  -- And the erasure names the new step, so its removal fails a replay.
  if position('forget_calendar_derivations' in
              pg_get_functiondef('api.forget_distillation()'::regprocedure)) = 0 then
    raise exception '0487: forget_distillation no longer forgets the calendar lane';
  end if;
end;
$$;

-- The trips asserted off those records retire on the next scoring run,
-- because TRAVEL_PLACES no longer finds them. Enqueue it rather than wait.
select semantic_private.enqueue_recompute_on_analysis_change('0487_trip_forgotten_with_its_flights');

commit;
