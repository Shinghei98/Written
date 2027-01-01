"""Assemble an unlinked Supabase CLI workdir for a new student installation.

Nothing here connects to Supabase, copies a linked project's credentials,
opens a rehearsal, enables logins or authorizes a model request. Run from
the repo root with Python 3.12. Keep generated directories outside source
control. Only --check-linked expects a separately established project link.
"""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import tomllib
from urllib.parse import urlsplit

import closed_install
from profile_dispatch import PILOT_PROJECT, REPLAY_PROJECT

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
DB = ROOT / "supabase"
# This is the review boundary for historical SQL including data-only repairs.
# Never package a new or changed migration before screening it for old records.
HISTORY_SHA256 = "4e8fd9ffc626db2af35ee7fdf648b16b0590eb3405feecaa39872f2468e5f72a"

# In addition to closed_install, the exact prerequisites of the student
# bridge need to be installed while all worker logins and budgets are closed.
OVERLAYS = (
    "../budget/spending", "warm_pool", "warm_dispatch", "anchors",
    "nova_rehearsal", "nova_rehearsal_scope", "nova_anchor_batches",
    "anchor_answer_scope", "nova_personality_anchors", "anchor_context_scope",
    "sol_student", "sol_memory",
)

EMPTY = """-- No existing Written, account, upload or rescue-project target.
do $fresh$
begin
    if exists(select from auth.users) or exists(select from storage.objects)
       or exists(select from storage.buckets)
       or exists(select from pg_namespace where nspname in
           ('private','ontology','semantic_private','api','written_profile_replay'))
       or exists(select from pg_class where relnamespace='public'::regnamespace
                 and relkind in ('r','p','m','v','f'))
       or exists(select from pg_roles where rolname in
           ('written_profile_worker','written_profile_job','written_origin','written_pet'))
    then raise exception 'Student bootstrap requires a new empty database'; end if;
end $fresh$;
"""

CLOSED = """do $closed$
declare f regprocedure; who name;
begin
    if exists(select from private.campus_profile_routes)
       or exists(select from private.campus_profile_dispatch)
       or exists(select from private.campus_profile_budget)
       or exists(select from private.campus_profile_pool)
       or exists(select from private.campus_profile_runs)
       or exists(select from private.campus_profile_consent)
       or exists(select from private.campus_anchors)
       or exists(select from private.campus_nova_rehearsal)
       or exists(select from private.campus_spend_month)
       or exists(select from private.campus_spend_lane)
       or exists(select from pg_roles where rolcanlogin and rolname in
           ('written_profile_worker','written_profile_job','written_origin','written_pet'))
    then raise exception 'Student installation is not closed'; end if;
    if position('campus-sol-breadth-us-v1' in pg_get_functiondef(
         'api.join_campus_rehearsal(text,integer)'::regprocedure))=0
       or position('campus-us-sol-breadth' in pg_get_functiondef(
         'private.campus_profile_complete_global(uuid,jsonb)'::regprocedure))=0
       or position('sol_answer' in pg_get_functiondef(
         'api.personality_claim_review(uuid)'::regprocedure))=0
    then raise exception 'Missing student policy or Memories route'; end if;
    foreach who in array array['anon','authenticated','service_role','written_profile_job','written_profile_worker']
    loop
        foreach f in array array[
            'api.campus_sol_pending()'::regprocedure,
            'api.campus_sol_joint(uuid)'::regprocedure,
            'api.commit_campus_sol_deck(uuid,text,text[])'::regprocedure,
            'api.campus_anchors_status(text)'::regprocedure,
            'api.request_campus_anchor_profile(uuid,jsonb,text[],text)'::regprocedure]
        loop
            if has_function_privilege(who,f,'execute')<>(who='authenticated')
            then raise exception 'Unexpected student API permissions on %',f; end if;
        end loop;
        foreach f in array array[
            'private.campus_profile_pool_take(uuid)'::regprocedure,
            'private.campus_profile_guard(uuid,text,integer)'::regprocedure,
            'private.campus_sol_reserve(uuid,integer)'::regprocedure,
            'private.campus_sol_joint(uuid,jsonb)'::regprocedure,
            'private.campus_profile_complete(uuid,jsonb)'::regprocedure]
        loop
            if has_function_privilege(who,f,'execute')<>(who in ('written_profile_job','written_profile_worker'))
            then raise exception 'Unexpected student worker permissions on %',f; end if;
        end loop;
    end loop;
end $closed$;
notify pgrst,'reload schema';"""


def validate(project):
    if not re.fullmatch("[a-z0-9]{20}", project) or project in (PILOT_PROJECT, REPLAY_PROJECT):
        raise ValueError("Expected a separate student project")


def transaction_body(sql):
    lines = sql.strip().splitlines()
    controls = [i for i, line in enumerate(lines) if line.strip().lower() in ("begin;", "commit;", "rollback;")]
    if (len(controls) != 2 or lines[controls[0]] != "begin;" or lines[-1] != "commit;"
            or any(line and not line.startswith("--") for line in lines[:controls[0]])):
        raise ValueError("Unexpected transaction boundary")
    return "\n".join(lines[controls[0] + 1:-1])


def student_upgrade():
    parts = []
    for name in OVERLAYS:
        raw = (HERE / (name + ".sql")).read_text()
        if name == "anchor_answer_scope":
            if not raw.strip().endswith("end $upgrade$;") or re.search("(?mi)^(begin|commit|rollback);", raw):
                raise ValueError("Unexpected answer scope")
            body = raw
        else:
            body = transaction_body(raw)
        parts.extend(["-- " + name, body])
    return "\n".join([*parts, CLOSED])


def installation():
    # The fresh 0551 chain includes active_personality_reply with Muse support.
    # anchors.sql already contains the equivalent optional anchor update.
    return "\n".join(["begin;", transaction_body((HERE / "student_grants.sql").read_text()),
                      transaction_body(closed_install.render()),
                      student_upgrade(), "commit;", ""])


def fresh_sql(version, body):
    """Keep the authored schema and public vocabulary without historical imports.

    Inert SQL is still copied to the remote migration ledger. These historical
    data files contain account backfills, raw item text, or old enrollment IDs.
    The IDs, payloads and account-specific probes must stay out of the bundle.
    Keep version numbers so later migrations can resolve prerequisites.
    """
    # Lab corpus imports, per-record backfills and the derivative placement
    # and classification updates were data-only in the reviewed migration set.
    if version in (307, 311, 312, 313, 314, 315, 317, 319,
                   336, 339, 343, 344, 345, 351, 352, 354, 358,
                   381, 382, 383, 384, 448, 474, 475, 478):
        return b"-- Account backfill excluded in a fresh installation.\nselect 1;\n"
    if version == 302:
        # The renderer uses ORDER BY native. Its built-in two-language test
        # must use the same database collation, including for local C locales.
        body, changes = re.subn(
            rb"if rendered <> '([^'\n]+) \(([^/'\n]+)/([^/'\n]+)\)' then",
            rb"if rendered <> ('\1 (' || least('\2','\3') || '/' || greatest('\2','\3') || ')') then",
            body)
        if changes != 1:
            raise ValueError("Review the label collation test")
    if version == 323:
        # Keep the exclusion DDL and column documentation. The private diary
        # entries that were retroactively redacted should never be installed.
        body = body[:body.index(b"\ndo $$")]
    if version in (126, 165, 185, 192):
        # Only the last anonymous block operated on a historical account.
        body = body[body.index(b"\nbegin;") + 1:body.rindex(b"\ndo $$")]
        body = b"\n".join(line for line in body.splitlines() if not line.lstrip().startswith(b"--"))
        return body.rstrip() + b"\ncommit;\n"
    if version in (362, 368):
        # Preserve the global flag and queue changes, without the additional
        # account overrides or tests that require the original user IDs.
        stmt = (b"update semantic_private.feature_flags\n" if version == 362
                else b"update semantic_private.worker_jobs\n")
        start = body.index(stmt)
        return body[start:body.index(b";", start) + 1] + b"\n"
    if version == 360:
        # The authored cutoff is global. The name in its note is not.
        i = body.index(b"'The bootstrap release:")
        j = body.index(b"')", i)
        body = body[:i] + b"'Bootstrap cutoff release." + body[j:]
    if version == 402:
        # All historic child edges were sourced from the absent lab corpus.
        # Verify every original active relationship actually resolves to the
        # winner. A pre-existing child count of zero is valid on fresh schema.
        start = body.index(b"  if children_moved = 0 then")
        end = body.index(b"  end if;", start)
        body = body[:start]+b"""  if exists(
    select from ontology.concept_edges old_edge
     where old_edge.ontology_version_id = old_version_id
       and old_edge.object_concept_id = loser_id and old_edge.status = 'active'
       and not exists (
         select from ontology.concept_edges new_edge
          where new_edge.ontology_version_id = new_version_id
            and new_edge.object_concept_id = winner_id and new_edge.status = 'active'
            and new_edge.subject_concept_id = old_edge.subject_concept_id
            and new_edge.predicate_key = old_edge.predicate_key))
  then raise exception '0402: a child failed to migrate';
""" + body[end:]
    if version == 44:
        # Some Supabase projects have no implicit client grants. These minimal
        # rights are applied before the later narrowing migrations, as in CI.
        body += b"\n" + (ROOT / "tools/ci/disconnect_privileges.sql").read_bytes()
    return b"\n".join(row for row in body.split(b"\n") if not row.lstrip().startswith(b"--"))


def package_sources():
    migrations = sorted((DB / "migrations").glob("*.sql"))
    history = sha256()
    staged = []
    for path in migrations:
        if path.resolve() != path or not path.is_file():
            raise ValueError("Unexpected migration source")
        raw = path.read_bytes()
        history.update(path.name.encode() + b"\0" + raw + b"\0")
        body = fresh_sql(int(path.name[:4]), raw)
        if (PILOT_PROJECT.encode() in body or REPLAY_PROJECT.encode() in body
                or re.search(rb"[\w.-]+@(?!example\.invalid\b)[\w.-]+\.[a-z]{2,}", body, re.I)):
            raise ValueError("Review historical migration payload")
        staged.append((f"migrations/{path.name[:4]}_student_schema.sql", body))
    if history.hexdigest() != HISTORY_SHA256:
        raise ValueError("Review the application migration chain")
    yield "migrations/0000_student_empty.sql", EMPTY.encode()
    yield from staged
    for p in sorted((DB / "functions").glob("*/*.ts")):
        if p.resolve() != p or not p.is_file():
            raise ValueError("Unexpected migration or edge source")
        yield p.relative_to(DB).as_posix(), p.read_bytes()
    yield "migrations/0552_student_sol.sql", installation().encode()


def config(project):
    # No OAuth credentials, development defaults, .temp association or seed.
    meta = tomllib.loads((DB / "config.toml").read_text())
    lines = [f'project_id = "student-{project}"', '[api]', 'schemas = ["public", "api"]',
             '[db]', 'major_version = ' + str(meta['db']['major_version']),
             '[db.seed]', 'enabled = false']
    for name, props in meta["functions"].items():
        if props != {"verify_jwt": False} or not (DB / "functions" / name / "index.ts").is_file():
            raise ValueError("Review the Edge Function gateway settings")
        lines.extend([f"[functions.{name}]", "verify_jwt = false"])
    return ("\n".join(lines) + "\n").encode()


def verify_link(project, local):
    temp = local / ".temp"

    def metadata(name):
        path = temp / name
        if path.resolve() != path:
            raise ValueError("Unexpected link metadata")
        return path.read_text().strip()

    if (metadata("project-ref") != project
            or json.loads(metadata("linked-project.json")).get("ref") != project):
        raise ValueError("Refusing a different Supabase link")
    pooler = urlsplit(metadata("pooler-url"))
    if (pooler.scheme != "postgresql" or pooler.username != "postgres." + project
            or not re.fullmatch(r"aws-\d+-us-east-1\.pooler\.supabase\.com", pooler.hostname or "")
            or pooler.port != 5432 or pooler.path != "/postgres" or pooler.password
            or pooler.query or pooler.fragment):
        raise ValueError("Expected the isolated US student pooler")


def bundle(project, out, *, check_linked=False):
    validate(project)
    out = out.absolute()
    if out != out.resolve() or out.is_relative_to(DB):
        raise ValueError("Use a separate local work directory")
    if not check_linked:
        out.mkdir(mode=0o700)
    else:
        verify_link(project, out / "supabase")
    files = {}

    def add(name, body):
        p = out / name
        if check_linked:
            if p.resolve() != p or p.read_bytes() != body:
                raise ValueError("Staged schema changed")
        else:
            p.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with p.open("xb") as f:
                f.write(body)
        files[name] = sha256(body).hexdigest()

    add("supabase/config.toml", config(project))
    postflight = (HERE / "student_postflight.sql").read_text()
    add("student-postflight.sql", postflight.replace("<project>", project).encode())
    for name, body in package_sources():
        add("supabase/" + name, body)
    if check_linked:
        for folder in ("migrations", "functions"):
            if any(p.is_symlink() or (p.is_file() and str(p.relative_to(out)) not in files)
                   for p in (out / "supabase" / folder).rglob("*")):
                raise ValueError("Unreviewed file in staged workdir")
    manifest = json.dumps(dict(project=project, files=files), sort_keys=True, indent=2) + "\n"
    add("student-manifest.json", manifest.encode())
    return files["student-manifest.json"]


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--project", required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--check-linked", action="store_true")
    args = parser.parse_args()
    os.umask(0o077)
    print("Student manifest SHA-256", bundle(args.project, args.out, check_linked=args.check_linked))
