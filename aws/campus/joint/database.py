"""Render one isolated profile → sticker rehearsal. Does not open a connection."""
import re

from aws.campus.profile.replay import pgcmd

PROJECT = pgcmd.PROJECT
SCHEMA = "written_unified"


def _bind(text):
    return (text.replace("written_profile_replay", SCHEMA)
            .replace("written_test_profile_", "written_joint_profile_")
            .replace("written_profile_worker", "written_joint_worker")
            .replace("written_profile_rehearsal_", "written_joint_rehearsal_"))


def broker(*, project=PROJECT):
    return _bind(pgcmd.broker(project=project))


def storage_policies(owner, *, project=PROJECT):
    return _bind(pgcmd.storage_policies(owner, project=project))


def _dispatch(path, lane):
    text = path.read_text().replace("private.", SCHEMA+".")
    text = text.replace(f"public.written_{lane}_dispatch", f"public.written_joint_{lane}_dispatch")
    return re.sub(r"(?im)^(?:begin|commit|notify pgrst,[^\n;]+);[ \t]*$", "", text)


def build(owner, import_id, photo, *, project=PROJECT):
    """One pinned owner and import, one synthetic profile, at most one lease per art lane."""
    if project != PROJECT or not photo:
        raise ValueError("joint replay requires written-replay and a synthetic JPEG")
    profile = pgcmd.build(owner, import_id, photo, project=project)
    profile, tail = profile.rsplit("notify pgrst,", 1)
    if tail.strip() != "'reload schema';\ncommit;":
        raise ValueError("review profile transaction boundary")
    art, = pgcmd.test_fixture.MIGRATIONS.glob("0548_*.sql")
    scheduler, = pgcmd.test_fixture.MIGRATIONS.glob("0549_*.sql")
    # The two uploaded objects are a profile manifest and checkerboard JPEG.
    # The same input snapshot includes Chewy breed and color without a retailer photo.
    text = _bind("\n".join([profile, pgcmd._isolate(art.read_text()),
                             _dispatch(scheduler, "sticker"),
                             _dispatch(pgcmd.PROFILE/"dispatch.sql", "profile")]))
    # Tighten only the artwork retry ceilings in the isolated worker and demand RPCs.
    text = re.sub(r"\battempts<3\b", "attempts<1", text)
    text = re.sub(r"\battempts>=3\b", "attempts>=1", text)
    return text + "\n" + BOUNDARY


BOUNDARY = """
create role written_joint_pet nologin;
create role written_joint_origin nologin;
grant usage on schema written_unified to written_joint_pet,written_joint_origin;
grant execute on function written_unified.lease_pet_art(),written_unified.pet_ticket_current(uuid),
    written_unified.finish_pet_art(uuid,text,bytea) to written_joint_pet;
grant execute on function written_unified.lease_origin_art(),written_unified.origin_ticket_current(uuid),
    written_unified.finish_origin_art(uuid,text,bytea),written_unified.fail_origin_art(uuid)
    to written_joint_origin;
revoke all on function written_unified_api.pet_sticker(uuid,text,text) from authenticated;

alter table written_unified.memory_hometowns add constraint only_sample_city
    check(city is null or (city='St. Louis' and country='US'));
alter table written_unified.origin_art add constraint only_sample_edition
    check(city='St. Louis' and country='US' and attempts=1);
alter table written_unified.pet_art add constraint only_sample_pet check(attempts<=1);

-- Leave this spend ledger intact even when consent is withdrawn or the input changes.
create table written_unified.art_attempts (
    lane text primary key check(lane in ('origin_art','pet_art')),
    leased_at timestamptz not null default clock_timestamp()
);
alter table written_unified.art_attempts enable row level security;
revoke all on written_unified.art_attempts from public,anon,authenticated,service_role;
create function written_unified.one_lease() returns trigger
language plpgsql security definer set search_path='' as $$
begin
    if new.ticket is not null and (tg_op='INSERT' or new.ticket is distinct from old.ticket) then
        if not exists(select from written_unified.admission a
              join written_unified.campus_profile_runs r using(user_id,import_id)
              join written_unified.personality_claim_reports p using(user_id,import_id)
              where a.deadline>clock_timestamp() and written_unified.profile_test_eligible(a.user_id)
                and r.state='complete' and (p.revision,p.prediction_sha256)=(r.revision,r.receipt))
        then raise exception 'missing current sample report'; end if;
        insert into written_unified.art_attempts(lane) values(tg_table_name);
    end if;
    return new;
end $$;
revoke all on function written_unified.one_lease() from public,anon,authenticated,service_role;
create trigger one_lease after insert or update on written_unified.origin_art
    for each row execute function written_unified.one_lease();
create trigger one_lease after insert or update on written_unified.pet_art
    for each row execute function written_unified.one_lease();

-- Public test entry points delegate to the actual application functions.
-- A second account, expired admission, stale report or wrong import has no scope.
create function written_unified.active_import() returns uuid
language sql stable security invoker set search_path='' as $$
    select a.import_id from written_unified.admission a
      join written_unified.campus_profile_runs r using(user_id,import_id)
      join written_unified.personality_claim_reports p using(user_id,import_id)
     where a.user_id=auth.uid() and a.deadline>clock_timestamp()
       and written_unified.profile_test_eligible(a.user_id) and r.state='complete'
       and (p.revision,p.prediction_sha256)=(r.revision,r.receipt)
$$;
revoke all on function written_unified.active_import() from public,anon,authenticated,service_role;
create function public.written_joint_save_memory_hometown(p_city text,p_country text)
returns table(payload jsonb) language plpgsql volatile security definer set search_path='' as $$
begin
    if written_unified.active_import() is null then return; end if;
    return query select * from written_unified_api.save_memory_hometown(p_city,p_country);
end $$;
create function public.written_joint_personality_origin_art(p_import_id uuid)
returns table(payload jsonb) language plpgsql stable security definer set search_path='' as $$
begin
    if p_import_id is null or written_unified.active_import() is distinct from p_import_id then return; end if;
    return query select * from written_unified_api.personality_origin_art(p_import_id);
end $$;
create function public.written_joint_pet_sticker(p_import_id uuid,p_action text default 'status',p_scope text default null)
returns table(payload jsonb) language plpgsql volatile security definer set search_path='' as $$
begin
    if p_import_id is null or written_unified.active_import() is distinct from p_import_id then return; end if;
    return query select * from written_unified_api.pet_sticker(p_import_id,p_action,p_scope);
end $$;
revoke all on function public.written_joint_save_memory_hometown(text,text),
    public.written_joint_personality_origin_art(uuid),public.written_joint_pet_sticker(uuid,text,text)
    from public,anon,authenticated,service_role;
grant execute on function public.written_joint_save_memory_hometown(text,text),
    public.written_joint_personality_origin_art(uuid),public.written_joint_pet_sticker(uuid,text,text)
    to authenticated;
notify pgrst,'reload schema';
commit;
"""
