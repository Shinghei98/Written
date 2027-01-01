"""Render student-only access controls. No DB, AWS, or Apple transport.

python3.12 -IB aws/campus/profile/student_session.py --target target.json \
    --archive /path/to/Written.xcarchive [--apply]

Use the same WRITTEN_STUDENT_PROJECT and WRITTEN_STUDENT_PUBLISHABLE_KEY as
archive verification. Default output rolls back. --apply emits a commit only
after checking the exact signed student product and Apple upload receipt.
Upload acknowledgement alone does not establish TestFlight availability.

Use --continuous with --archive to upgrade a retired, funded student event
once, without changing the original approval or creating a new spending period.
The legacy timed mode below is only for a paired, unused installation after the inference
guard. The first live dispatch and a real worker poll are both mandatory. The
final 15 minutes drain existing work. DB deadlines and password expiration do
not depend on a scheduler. After expiration, --retire --apply also clears the
login flag and switches off the counters, without making the event reusable.
"""
import argparse
import json
from math import ceil
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "tools"))
import private_sol_archive as apple
import student_install_archive as installer
import profile_dispatch as dispatcher

# Global database bounds also cover the separate on-device tally RPC.
PHOTO_LIMIT = 10_000
BYTE_LIMIT = 4 * 1024**3
PER_ROUTE_CALLS = 22 + 1 + ceil(PHOTO_LIMIT / 25)


def verify_upload(archive):
    archive = Path(archive).resolve(strict=True)
    if (archive.name != "Written.xcarchive" or (archive.parent / "DO-NOT-UPLOAD.txt").exists()
            or not apple.accepted(archive, installer.student.SOL_VERSION)):
        raise ValueError("No matching Apple upload acknowledgement for the student archive")
    if apple.metadata(archive / "Info.plist")["ApplicationProperties"] != installer.verify_product(archive):
        raise ValueError("Uploaded student product differs from the archive")


def _target(target):
    if not isinstance(target, dict) or target.get("project") != dispatcher.PILOT_PROJECT:
        raise ValueError("Expected the shared Written project")
    event = target.get("pool_id")
    if event is None:
        raise ValueError("Missing student event")
    active, minutes = dispatcher.limits(target.get("max_active"), target.get("max_minutes"), event)
    return event, active, minutes


def _transaction(body, apply):
    if type(apply) is not bool:
        raise ValueError("Expected explicit commit flag")
    return """begin;
set local lock_timeout='3s';
set local statement_timeout='30s';
set local search_path=pg_catalog;
set local timezone='UTC';
lock table student_private.campus_profile_dispatch, student_private.campus_profile_pool,
    student_private.campus_nova_rehearsal, student_private.campus_profile_budget,
    student_private.campus_spend_month, student_private.campus_spend_lane,
    student_private.inference_window in share row exclusive mode;
""" + body + ("commit;" if apply else "rollback;")


def _closed_checks():
    checks = (HERE / "student_overlay_postflight.sql").read_text().strip().removesuffix(";")
    return f"""do $closed$
declare checks jsonb;
begin
    select to_jsonb(g) into strict checks from (
{checks}
    ) g;
    if exists(select from jsonb_each(checks)
        where value is distinct from case
          when key in ('worker_login_enabled','dispatcher_live','pool_live') then 'false'::jsonb
          when key in ('missing_rpcs','unsafe_rpcs','unexpected_rpcs') then '[]'::jsonb
          else 'true'::jsonb end)
       or pg_has_role('written_student_job','written_profile_worker','member')
    then raise exception 'Student release grants or closed status changed'; end if;

    if (select count(*) from pg_trigger
         where tgrelid in ('student_private.campus_profile_runs'::regclass,
                           'student_private.campus_anchors'::regclass)
           and tgname='reserve_student_inference' and tgenabled in ('O','A')
           and tgfoid='student_private.reserve_inference()'::regprocedure
           and tgtype=19)<>2 or current_setting('session_replication_role')<>'origin'
    then raise exception 'Missing student inference guards'; end if;

end $closed$;
"""


def render(target, archive, *, apply=False):
    event, active, minutes = _target(target)
    verify_upload(archive)
    # Every worker stops taking new turns 15 minutes before its task deadline.
    # Permit one replacement start per slot beyond scheduled turnover.
    launches = active * (ceil(105 / (minutes - 15)) + 1)
    # The lease counter is not an owner list. Allow one complete 22+1 route
    # per 15-minute interval per slot, and two additional pre-send attempts
    # for a failed global lease, respecting dispatch's 1000-credit SQL limit.
    routes = min(1000 // 25, active * 7)
    jobs, attempts = routes * 23, routes * 25
    calls = routes * PER_ROUTE_CALLS
    return _transaction(_closed_checks() + f"""do $open$
declare
    opened timestamptz;
    expires timestamptz;
    period date;
    event constant uuid := '{event}';
begin
    if not exists(select from student_private.campus_profile_dispatch where singleton
          and pipeline='campus-us-sol-breadth' and remaining=0 and enabled_until<=clock_timestamp()
          and last_tick is null and last_signal is null)
       or exists(select from student_private.campus_profile_pool)
       or exists(select from student_private.campus_profile_budget)
       or exists(select from student_private.campus_nova_rehearsal)
       or exists(select from student_private.inference_window)
       or exists(select from student_private.campus_spend_month)
       or exists(select from student_private.campus_spend_ledger)
       or exists(select from student_private.campus_profile_routes)
       or exists(select from student_private.campus_profile_runs)
       or exists(select from student_private.campus_anchors)
       or exists(select from student_private.personality_jobs)
    then raise exception 'Expected paired, unused student event'; end if;

    opened:=clock_timestamp();
    expires:=opened+interval '2 hours';
    period:=student_private.spend_month();
    if date_trunc('month',opened)::date<>period
       or expires>period+interval '1 month'
    then raise exception 'Student window crosses a UTC spending period'; end if;

    insert into student_private.campus_profile_pool(event_id,prewarm_at,opens_at,closes_at,
            max_active,launches_left,paused,starts_per_minute)
        values(event,opened,opened,expires,{active},{launches},false,{min(60, active * 8)});
    insert into student_private.inference_window(event_id,opens_at,closes_at)
        select event_id,opens_at,closes_at from student_private.campus_profile_pool;
    if not exists(select from student_private.inference_window where event_id=event
                 and opens_at=opened and closes_at=expires and ceiling=20000000 and committed=0)
    then raise exception 'Student inference ceiling mismatch'; end if;

    -- This older reservation ledger bounds call counts. The separate
    -- inference_window enforces the monetary ceiling before either model.
    insert into student_private.campus_spend_month(month_start,enabled,ceiling,per_student,approval)
        values(period,true,{calls},{PER_ROUTE_CALLS},event);
    insert into student_private.campus_spend_lane(month_start,lane,enabled,ceiling,
            unit_max,max_units,student_units,review)
        values(period,'profile',true,{calls},1,{calls},{PER_ROUTE_CALLS},gen_random_uuid());
    insert into student_private.campus_profile_budget(opens_at,closes_at,jobs_left,calls_left,
            max_photos,max_bytes)
        values(opened,expires,{jobs},{calls},{PHOTO_LIMIT},{BYTE_LIMIT});
    update student_private.campus_profile_dispatch
       set enabled_until=expires,remaining={attempts}
     where singleton and pipeline='campus-us-sol-breadth' and remaining=0;
    if not found then raise exception 'Missing student pairing'; end if;
    insert into student_private.campus_nova_rehearsal(event_id,starts,ends,enabled)
        values(event,opened,expires,true);
    execute format('alter role written_student_job login valid until %L',expires);
    if not exists(select from pg_roles where rolname='written_student_job' and rolcanlogin
                  and rolvaliduntil=expires)
    then raise exception 'Worker password expiry mismatch'; end if;
end $open$;
select opens_at, closes_at-interval '15 minutes' as last_admission_before, closes_at,
       max_active, launches_left, last_ready is not null as worker_ready
  from student_private.campus_profile_pool;
""", apply)


def continuous(target, archive, *, apply=False):
    """Upgrade the existing finite event once. Never refill a live or paused one."""
    event, active, _ = _target(target)
    verify_upload(archive)
    upgrade = (HERE / "student_continuous.sql").read_text()
    return _transaction(_closed_checks() + f"""
{upgrade}
do $continuous$
declare
    routes integer;
    available_calls integer;
    booked integer;
    attempts integer;
begin
    if not exists(select from student_private.campus_profile_pool p
                   where p.event_id='{event}' and p.max_active={active})
       or not exists(select from student_private.campus_spend_month m
            join student_private.campus_spend_lane l using(month_start)
            where m.approval='{event}' and l.unit_max=1
            and l.max_units=m.ceiling and l.ceiling=m.ceiling
            and l.student_units=m.per_student and m.per_student={PER_ROUTE_CALLS})
       or exists(select from student_private.campus_profile_runs where state in ('queued','running'))
       or exists(select from student_private.campus_anchors where state in ('queued','running'))
    then raise exception 'Student approval or task mismatch'; end if;
    -- Retain the original nonmonetary safety limits, less prior reservations.
    -- One launch per remaining attempt is sufficient even after a cold start.
    select max_units/student_units, max_units into strict routes, available_calls
        from student_private.campus_spend_lane where lane='profile';
    select count(*), available_calls-coalesce(sum(j.units),0) into booked, available_calls
        from student_private.campus_spend_ledger j where j.lane='profile';
    attempts:=routes*25-booked;
    if routes not between 1 and 40 or routes*23<=booked or available_calls<=0
    then raise exception 'Student approval exhausted'; end if;
    update student_private.campus_profile_pool set closes_at='infinity',paused=false,
           launches_left=attempts,last_launch=null,last_ready=null,next_start=null;
    update student_private.inference_window set closes_at='infinity';
    update student_private.campus_profile_dispatch set enabled_until='infinity',
           remaining=attempts,last_tick=null,last_signal=null;
    update student_private.campus_profile_budget set closes_at='infinity',
           jobs_left=routes*23-booked,calls_left=available_calls;
    update student_private.campus_spend_month set enabled=true where approval='{event}';
    update student_private.campus_spend_lane set enabled=true where lane='profile';
    update student_private.campus_nova_rehearsal set ends='infinity',enabled=true;
    alter role written_student_job login valid until 'infinity';
    if not exists(select from pg_roles where rolname='written_student_job' and rolcanlogin
                   and rolvaliduntil='infinity')
       or student_private.spend_month() is distinct from
                     (select month_start from student_private.campus_spend_month where approval='{event}')
    then raise exception 'Student login or approval mismatch'; end if;
end $continuous$;
select w.closes_at::text as closes_at,w.ceiling,w.committed,w.ceiling-w.committed as available,
       p.max_active,p.launches_left,b.jobs_left,b.calls_left
  from student_private.inference_window w join student_private.campus_profile_pool p using(event_id)
  cross join student_private.campus_profile_budget b;
""", apply)


def retire(target, *, apply=False):
    """Disarm this event after expiry without removing accounts or history."""
    event, _, _ = _target(target)
    return _transaction(f"""do $retire$
begin
    if not exists(select from student_private.campus_profile_pool p
          join student_private.campus_nova_rehearsal r using(event_id)
          join student_private.inference_window w using(event_id)
         where p.event_id='{event}' and p.closes_at<=clock_timestamp()
           and r.ends=p.closes_at and w.closes_at=p.closes_at)
    then raise exception 'Expected expired student event'; end if;
    alter role written_student_job nologin;
    update student_private.campus_nova_rehearsal set enabled=false where singleton;
    update student_private.campus_profile_pool set paused=true,launches_left=0 where singleton;
    update student_private.campus_profile_dispatch set remaining=0 where singleton;
    update student_private.campus_profile_budget set jobs_left=0,calls_left=0 where singleton;
    update student_private.campus_spend_month set enabled=false where approval='{event}';
    update student_private.campus_spend_lane set enabled=false where lane='profile'
       and month_start in (select month_start from student_private.campus_spend_month where approval='{event}');
end $retire$;
""", apply)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    cli.add_argument("--target", required=True, type=Path)
    mode = cli.add_mutually_exclusive_group(required=True)
    mode.add_argument("--archive", type=Path)
    mode.add_argument("--retire", action="store_true")
    cli.add_argument("--continuous", action="store_true", help="Upgrade one retired approval in place")
    cli.add_argument("--apply", action="store_true", help="Emit COMMIT. Does not execute SQL.")
    args = cli.parse_args()
    cfg = json.loads(args.target.read_text())
    if args.continuous and not args.archive:
        cli.error("--continuous requires --archive")
    open_event = continuous if args.continuous else render
    print(retire(cfg, apply=args.apply) if args.retire else open_event(cfg, args.archive, apply=args.apply))
