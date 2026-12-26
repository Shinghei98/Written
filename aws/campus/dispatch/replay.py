"""Assemble the real RPCs in a separate namespace on the empty replay project only."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
MIGRATIONS = HERE.parents[2] / "supabase/migrations"
PROJECT = "cijwovvfnudkphjhlvxs"


def fragment(version, start, stop):
    src, = MIGRATIONS.glob(f"{version:04}_*.sql")
    text = src.read_text()
    left = text.index(start)
    text = text[left:text.index(stop, left)]
    return (text.replace("private.", "written_phone.")
            .replace("public.summary_distilled_records", "written_phone.summary_distilled_records")
            .replace("public.source_connections", "written_phone.source_connections")
            .replace("api.", "public.written_test_"))


def migration(project):
    if project != PROJECT:
        raise ValueError("replay-only")
    return "\n".join([
        (HERE / "replay.sql").read_text(),
        fragment(546, "create or replace function private.origin_art_style()", "-- No public gallery"),
        fragment(547, "create or replace function private.hometown_countries()", "create or replace function api.personality_claim_review"),
        fragment(547, "create or replace function api.personality_origin_art", "notify pgrst"),
        fragment(548, "create table if not exists private.pet_art", "notify pgrst"),
        fragment(549, "create table private.sticker_dispatch_config", "notify pgrst"),
        """
        grant usage on schema written_phone to written_phone_pet,written_phone_origin;
        grant execute on function written_phone.lease_pet_art(),written_phone.pet_ticket_current(uuid),
            written_phone.finish_pet_art(uuid,text,bytea) to written_phone_pet;
        grant execute on function written_phone.lease_origin_art(),written_phone.origin_ticket_current(uuid),
            written_phone.finish_origin_art(uuid,text,bytea),written_phone.fail_origin_art(uuid) to written_phone_origin;
        -- Enforce the single-paint budget even if a provider times out or the test is interrupted.
        alter table written_phone.pet_art add constraint one_paint check (attempts<=1);
        create trigger record_paid_paint before update on written_phone.pet_art
            for each row execute function written_phone.receipt_only();
        alter table written_phone.memory_hometowns add constraint replay_places
            check(city is null or (city='Hong Kong' and country='HK'));
        alter table written_phone.memory_hometowns add constraint only_test_accounts
            foreign key(user_id) references written_phone.participants(user_id) on delete cascade;
        create function written_phone.cap_budget() returns trigger language plpgsql set search_path='' as $$
        begin
            if new.attempts>=1 and new.outcome is null then new.due_at:='infinity'; end if;
            return new;
        end;
        $$;
        revoke all on function written_phone.cap_budget() from public,anon,authenticated,service_role;
        create trigger cap_budget before update on written_phone.pet_art
          for each row execute function written_phone.cap_budget();
        notify pgrst,'reload schema';
        """])


if __name__ == "__main__":
    import sys
    print(migration(sys.argv[1]))
