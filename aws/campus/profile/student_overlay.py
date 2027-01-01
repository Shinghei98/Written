"""Render an isolated, closed student schema against the existing Written contract.

No connection or credential. Avoid legacy DDL and data migrations. Private
student copies use LIKE and reviewed routine definitions, never table rows.
"""
from pathlib import Path
import re

from student_bootstrap import OVERLAYS, transaction_body

HERE = Path(__file__).resolve().parent


def scoped(text):
    text = re.sub(r"\bprivate\.(?!profile_test_eligible\b|import_storage_root\b|current_import_objects\b|x_replay_config\b)",
                  "student_private.", text)
    text = re.sub(r"\bapi\.", "student_api.", text)
    text = re.sub(r"\bpublic\.(?=written_profile_|profile_archive_path)", "student_gateway.", text)
    text = text.replace("public.summary_distilled_records", "student_private.summary_distilled_records")
    text = text.replace("into public.distilled_records", "into student_private.results")
    text = text.replace("references public.source_connections", "references student_private.source_scope")
    text = text.replace("after delete on public.source_connections", "after delete on student_private.source_scope")
    text = text.replace("written_profile_worker", "written_student_worker")
    text = text.replace("written_profile_job", "written_student_job")
    text = text.replace("set schema private;", "set schema student_private;")
    text = text.replace("grant usage on schema private ", "grant usage on schema student_private ")
    text = text.replace("'written_campus'", "'written_student'")
    for source, target in (("private", "student_private"), ("api", "student_api"), ("public", "student_gateway")):
        text = text.replace(f"'{source}'::regnamespace", f"'{target}'::regnamespace")
    return text


def cut(sql, first, last):
    i = sql.index(first)
    return sql[:i] + sql[sql.index(last, i):]


def profile_overlay():
    for name in ("profile", "catalogue", "archive", "dispatch", "admission", *OVERLAYS):
        body = (HERE / (name + ".sql")).read_text()
        if name != "anchor_answer_scope":
            body = transaction_body(body)
        # Artwork remains on the original path. No writer, credits, triggers or
        # dispatch configuration are shared with student inference.
        if name == "../budget/spending":
            body = body[body.index("create table private.campus_spend_month"):]
            body = cut(body, "create function private.spend_sponsor", "create function private.spend_settle")
            body = cut(body, "private.spend_sponsor(text,text,text),", "private.spend_settle(uuid,bigint,uuid)")
        if name == "nova_rehearsal":
            body = cut(body, "do $view$", "create table private.campus_nova_rehearsal")
        if name == "sol_student":
            body = cut(body, " body:=pg_get_viewdef(", "end $migrate$;")
        if name == "anchors":
            body = body.replace("select a.state<>'revoked' and a.valid_until",
                                "select student_private.inputs_current(a.user_id) and a.state<>'revoked' and a.valid_until")
        if name == "profile":
            body = body.replace("select r.authorized_until>clock_timestamp()",
                                "select student_private.inputs_current(r.user_id) and r.authorized_until>clock_timestamp()")
        yield "-- " + name
        yield scoped(body)
    yield "create role written_student_job nologin inherit password null;"
    yield "grant written_student_worker to written_student_job;"


def render():
    checks = (HERE / "student_overlay_postflight.sql").read_text().strip().removesuffix(";")
    verify = """
do $closed$
declare verification jsonb;
begin
    select to_jsonb(s) into strict verification from (
""" + checks + """
    ) s;
    if exists(
        select from jsonb_each(verification)
        where case
            when key in ('worker_login_enabled','dispatcher_live','pool_live') then value <> 'false'::jsonb
            when key in ('missing_rpcs','unsafe_rpcs','unexpected_rpcs') then value <> '[]'::jsonb
            else value <> 'true'::jsonb
        end
    ) or exists(select from student_private.campus_profile_routes)
      or exists(select from student_private.campus_profile_budget)
      or exists(select from student_private.campus_profile_pool)
      or exists(select from student_private.campus_profile_dispatch)
      or exists(select from student_private.campus_spend_month)
      or exists(select from student_private.personality_jobs)
      or exists(select from student_private.results)
    then raise exception 'Student installation not closed or isolated: %',verification; end if;
end $closed$;
"""
    pieces = ["begin;", "set local lock_timeout='3s';", "set local statement_timeout='60s';",
              "set local search_path = pg_catalog;",
              (HERE / "student_namespace.sql").read_text(), *profile_overlay(),
              (HERE / "student_surface.sql").read_text(), verify,
              "notify pgrst,'reload schema';", "commit;"]
    return "\n".join(pieces)


if __name__ == "__main__":
    print(render())
