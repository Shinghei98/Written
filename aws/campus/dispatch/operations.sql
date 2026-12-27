-- After pilot_art.sql, operator access only. No worker heartbeat, grants or leases.
-- Due counts follow the live release gate, including consent and source changes.
-- Inventory counts include expired or ineligible work even with the gate closed.
with pets as (
    select count(*) filter (where expires_at>now()) as pet_leased,
           count(*) filter (where expires_at<=now()) as pet_expired,
           count(*) filter (where outcome='failed' or
               (outcome is null and attempts>=3 and expires_at<=now())) as pet_failed,
           min(consent_at) filter (where outcome is null) as oldest_unresolved_pet_request
      from private.pet_art
), cities as (
    select count(*) filter (where leased_until>now()) as city_leased,
           count(*) filter (where leased_until<=now()) as city_expired,
           count(*) filter (where png is null and attempts>=3 and
               (leased_until is null or leased_until<=now())) as city_failed
      from private.origin_art where style=private.origin_art_style()
)
select now() as checked_at, d.last_tick, d.enabled_until,
       private.campus_sticker_open('pet') as pet_gate_open,
       private.campus_sticker_open('origin') as city_gate_open,
       coalesce(d.pet_leases_left,0) as pet_leases_left,
       coalesce(d.origin_leases_left,0) as city_leases_left,
       (select count(*) from private.campus_pet_due) as pet_due,
       (select count(distinct (country,city_key)) from private.campus_origin_due) as city_due,
       p.*, c.*
  from pets p cross join cities c
  left join private.sticker_dispatch_config d on d.singleton;
