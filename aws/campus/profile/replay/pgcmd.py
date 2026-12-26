"""Emit a one-shot synthetic profile rehearsal for written-replay. Never connect."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import sys
from uuid import UUID

PROFILE = Path(__file__).resolve().parent.parent
CAMPUS = PROFILE.parent
ROOT = CAMPUS.parents[1]
for directory in (ROOT, ROOT/"tools", ROOT/"semantic/src", PROFILE, CAMPUS,
                  CAMPUS/"inference", CAMPUS/"artflow", CAMPUS/"integration",
                  CAMPUS/"hosted", CAMPUS/"dispatch"):
    if str(directory) not in sys.path:
        sys.path.append(str(directory))

import test_fixture
from test_fixture import consent_bytes
from test_profile_contract import CATALOGUE

PROJECT = "cijwovvfnudkphjhlvxs"
PHOTO = "0"*32 + ".jpg"
SCHEMAS = dict(private="written_profile_replay", public="written_profile_replay_app",
               api="written_profile_replay_api", ontology="written_profile_replay_ontology",
               semantic_private="written_profile_replay_semantic")



def broker(*, project=PROJECT):
    """Render the isolated profile-archive Edge entry point with JWT checks left on."""
    if project != PROJECT:
        raise ValueError("replay-only")
    source = (PROFILE.parents[2] / "supabase/functions/profile-archive/index.ts").read_text()
    url, guard = "/rpc/profile_archive_path", '  if (req.method !== "POST")'
    if source.count(url) != 1 or source.count(guard) != 1:
        raise ValueError("check profile-archive entry point")
    return source.replace(url, "/rpc/written_test_profile_archive_path").replace(
        guard, f'  if (project !== "https://{project}.supabase.co") return deny(403);\n' + guard)


def storage_policies(owner, *, project=PROJECT):
    """Only the two pinned test uploads. No update or blanket folder privileges."""
    owner = UUID(str(owner))
    if project != PROJECT or not owner.int:
        raise ValueError("replay-only")
    scope = (f"bucket_id='library-photos' and auth.uid()='{owner}' and "
             f"name in ('{owner}/internal-import.json','{owner}/{PHOTO}')")
    policies = ["begin;", "set local lock_timeout='3s';",
                f"do $$ begin if not exists(select from written_profile_replay_app.users where id='{owner}') "
                "then raise exception 'test owner required'; end if; end $$;"]
    for action in ("insert", "select", "delete"):
        predicate = (f"with check ({scope})" if action == "insert"
                     else f"using ({scope} and owner_id='{owner}')")
        policies.append(f"create policy written_profile_rehearsal_{action} on storage.objects "
                        f"for {action} to authenticated {predicate};")
    return "\n".join(policies + ["commit;"])


def _isolate(sql):
    # Match schema qualifiers inside both SQL and quoted pg_get_functiondef patches.
    # Plain "public" in REVOKE and GRANT remains the role.
    sql = sql.replace("storage.objects", "private.replay_objects")
    sql = sql.replace("references auth.users(id)", "references private.admission(user_id)")
    sql = sql.replace("public.profile_archive_path", "REPLAY_BROKER")
    for source, target in SCHEMAS.items():
        sql = re.sub(rf"\b{source}\.", target+".", sql)
        sql = re.sub(rf"\bschema {source}\b", "schema "+target, sql)
    sql = re.sub(r"(?im)^[ \t]*(?:begin|commit|notify pgrst,[^\n;]+);[ \t]*$", "", sql)
    return (sql.replace("create or replace function REPLAY_BROKER", "create function REPLAY_BROKER")
               .replace("REPLAY_BROKER", "public.written_test_profile_archive_path"))


def _fixture():
    sql = test_fixture.bootstrap_sql()
    # Reuse the real profile path through 0547. Omit local mocked Auth/Storage
    # objects, the 0548 art-only migration and unrelated worker grants.
    art = next(test_fixture.MIGRATIONS.glob("0548_*.sql")).read_text()
    sql = sql[sql.index("create table private.collaborators"):sql.index(art)]
    sql, count = re.subn(r"(?m)^create table storage\.objects\(.*?;\s*$", "", sql)
    if count != 1:
        raise RuntimeError("unexpected local fixture")
    return _isolate("\n".join([sql, (PROFILE/"profile.sql").read_text(),
                               (PROFILE/"archive.sql").read_text(), CATALOGUE,
                               (PROFILE/"catalogue.sql").read_text()]))


def build(owner, import_id, photo=None, *, project=PROJECT):
    if project != PROJECT:
        raise ValueError("replay-only")
    owner, import_id = str(UUID(str(owner))), str(UUID(str(import_id)))
    if owner == import_id or not UUID(owner).int or not UUID(import_id).int:
        raise ValueError("distinct nonzero test ids required")
    photos = []
    sources = "array['amazon','chatgpt','chewy']"
    if photo is not None:
        if not isinstance(photo, bytes) or not photo.startswith(b"\xff\xd8") or len(photo)>5242880:
            raise ValueError("expected a single small synthetic JPEG")
        photos.append(dict(file=PHOTO, created="2025-01-08", kind="captured",
                           sha256=sha256(photo).hexdigest()))
        sources = "array['amazon','chatgpt','chewy','photos']"
    manifest = dict(selection="visible-library-v1", visibility="visible-only-v1",
                    count=len(photos), photos=photos, photos_still_to_upload=0)
    seed = test_fixture.seed_sql(owner, import_id)
    links = seed[seed.index("insert into public.source_connections"):seed.index("insert into storage.objects")]
    rows = seed[seed.index("insert into public.distilled_records"):seed.index("set constraints all immediate;")]
    # Extract only the signed-in user's synthetic records, never seed any
    # authentication/Storage rows or change request claims.
    inserts = _isolate(links.replace("array['amazon','chatgpt','chewy']", sources) + rows)
    schemas = ",".join(SCHEMAS.values())
    return f"""
begin;
set local lock_timeout='3s';
create schema written_profile_replay;
create schema written_profile_replay_app;
create schema written_profile_replay_api;
create table written_profile_replay.admission(
    user_id uuid primary key check(user_id='{owner}'),
    import_id uuid not null check(import_id='{import_id}'),
    deadline timestamptz not null, requested_at timestamptz
);
insert into written_profile_replay.admission values ('{owner}','{import_id}',now()+interval '2 hours',null);
create view written_profile_replay_app.users as
    select id from auth.users where id='{owner}' and email ilike '%@example.com'
       and raw_app_meta_data->>'written_test'='profile-v1' and email_confirmed_at is not null;
do $$ begin
    if not exists (select from written_profile_replay_app.users) then
        raise exception 'verified synthetic identity required';
    end if;
end $$;
create view written_profile_replay.replay_objects as
    select bucket_id, name, owner_id, version, created_at, updated_at, metadata
      from storage.objects where bucket_id='library-photos' and owner_id='{owner}'
       and name in ('{owner}/internal-import.json','{owner}/recall-consent.json','{owner}/{PHOTO}');
{_fixture()}
revoke all on schema {schemas} from public,anon,authenticated,service_role;
revoke all on all functions in schema {schemas} from public,anon,authenticated,service_role;
revoke all on all tables in schema {schemas} from public,anon,authenticated,service_role;

create function public.written_test_profile_request(p_import uuid)
returns boolean language plpgsql security definer set search_path='' as $$
declare
    pin written_profile_replay.admission;
begin
    select a.* into pin from written_profile_replay.admission a
     where a.user_id=auth.uid() and a.import_id=p_import and a.deadline>clock_timestamp()
       and written_profile_replay.profile_test_eligible(a.user_id) for update;
    if not found then return false; end if;
    if pin.requested_at is not null then return true; end if;
    if not exists (select from written_profile_replay.replay_objects
       where name='{owner}/internal-import.json' and nullif(version,'') is not null
         and metadata->>'size'='{len(consent_bytes(owner))}') then return false; end if;
    {inserts}
    if written_profile_replay_api.request_personality_analysis(
        p_import,'{json.dumps(manifest)}'::jsonb) is not true then
        raise exception 'invalid synthetic input';
    end if;
    update written_profile_replay.personality_jobs set ready_at=now()
     where user_id=pin.user_id and import_id=p_import;
    insert into written_profile_replay.campus_profile_runs
        (user_id,import_id,revision,sources,authorized_until,pipeline,call_limit)
    select user_id,import_id,revision,{sources},pin.deadline,'campus-us-sol61',{1+len(photos)}
      from written_profile_replay.personality_jobs where user_id=pin.user_id and import_id=p_import;
    if not found then raise exception 'missing synthetic job'; end if;
    update written_profile_replay.admission set requested_at=now() where user_id=pin.user_id;
    return true;
end $$;
create function public.written_test_profile_review(p_import uuid)
returns jsonb language sql security definer set search_path='' as $$
    select coalesce((select payload
      from written_profile_replay.admission a
      cross join lateral written_profile_replay_api.personality_claim_review(a.import_id)
     where a.user_id=auth.uid() and a.import_id=p_import and a.deadline>clock_timestamp()
       and written_profile_replay.profile_test_eligible(a.user_id)),
       '{{"ready":false,"items":[]}}'::jsonb)
$$;
revoke all on function public.written_test_profile_request(uuid),public.written_test_profile_review(uuid)
    from public,anon,authenticated,service_role;
grant execute on function public.written_test_profile_request(uuid),public.written_test_profile_review(uuid)
    to authenticated;
notify pgrst,'reload schema';
commit;
"""


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--import-id", required=True)
    parser.add_argument("--photo", type=Path)
    parser.add_argument("--project", default=PROJECT)
    args = parser.parse_args()
    print(build(args.owner, args.import_id, args.photo.read_bytes() if args.photo else None,
                project=args.project))
