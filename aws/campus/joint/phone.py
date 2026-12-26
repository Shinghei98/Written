"""Render one isolated, two-hour Written Staging iPhone window. No network I/O.

The phone replaces the joint ECS client. The job credentials, signed-in user
and dispatch tokens are provisioned separately and never enter this renderer.
Keep generated per-run SQL private and outside automatic app migrations.
"""
import ast
from base64 import b64decode, b64encode
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import zlib

from aws.campus.joint import database, infrastructure
from aws.campus.profile.replay import client, pgcmd

PHOTO_SHA256 = "7bb77ad144656e3029a2b4123cf99c19d06562c6112b25cd8b02076a766a6b58"
HERE = Path(__file__).resolve().parent

APP_SIGNATURES = (
    "personality_story_status(uuid)", "memory_hometown()",
    "personality_claim_evidence(uuid,text,text)",
    "edit_personality_claim(uuid,text,text,text,text,uuid)",
)


def _review_functions():
    """Use the release evidence reader and the sealed-deck editor, without API grants."""
    part = pgcmd.test_fixture._part
    source = "\n".join((
        part(509, "create or replace function api.personality_claim_evidence",
             "revoke all on function api.personality_claim_evidence"),
        part(524, "create or replace function api.edit_personality_claim(",
             "-- Deliver a current claim report"),
    ))
    return database._bind(pgcmd._isolate(source))


APP_ROUTES = """
-- Progress is visible once the phone has submitted the pinned import. Requiring
-- active_import() here would hide every milestone before publication.
create function public.written_joint_personality_story_status(p_import_id uuid)
returns table(import_id uuid,provider text,revision text,phase smallint,completed boolean)
language sql volatile security definer set search_path='' as $$
    select s.* from written_unified_api.personality_story_status(p_import_id) s
     where exists(select from written_unified.admission a
        where a.user_id=auth.uid() and a.import_id=p_import_id and a.requested_at is not null
          and a.deadline>clock_timestamp() and written_unified.profile_test_eligible(a.user_id))
$$;

-- The joint worker only handles St. Louis. Do not advertise other countries.
create function public.written_joint_memory_hometown()
returns table(payload jsonb) language sql volatile security definer set search_path='' as $$
    select h.payload || jsonb_build_object('countries',jsonb_build_array('US'))
    from written_unified_api.memory_hometown() h where written_unified.active_import() is not null
$$;

create function written_unified.phone_claim(p_import_id uuid,p_id text)
returns boolean language sql stable security invoker set search_path='' as $$
    select exists(select from written_unified.personality_claims c
        where c.user_id=auth.uid() and written_unified.active_import()=p_import_id
          and c.claim_id=p_id and c.label='playing chess' and c.kind='experience')
$$;
revoke all on function written_unified.phone_claim(uuid,text),
    written_unified_api.personality_claim_evidence(uuid,text,text),
    written_unified_api.edit_personality_claim(uuid,text,text,text,text,uuid)
    from public,anon,authenticated,service_role;

create function public.written_joint_personality_claim_evidence(p_import_id uuid,p_id text,p_receipt text)
returns table(payload jsonb) language sql volatile security definer set search_path='' as $$
    select e.* from written_unified_api.personality_claim_evidence(p_import_id,p_id,p_receipt) e
    where written_unified.phone_claim(p_import_id,p_id)
$$;

-- No user text, added memories or swipes. The release editor still verifies
-- the current receipt and gives an exact retry the same acknowledgement.
create function public.written_joint_edit_personality_claim(
    p_import_id uuid,p_id text,p_receipt text,p_operation text,p_value text,p_edit_id uuid
) returns boolean language plpgsql volatile security definer set search_path='' as $$
begin
    if p_value is distinct from '' or p_operation is null
       or p_operation not in ('yes','no','neutral','hide','restore','reset')
       or not written_unified.phone_claim(p_import_id,p_id) then return false; end if;
    return written_unified_api.edit_personality_claim(
        p_import_id,p_id,p_receipt,p_operation,p_value,p_edit_id);
end $$;
"""


def _replace_once(text, old, new):
    if text.count(old) != 1:
        raise ValueError("review changed joint template")
    return text.replace(old, new)


@dataclass(frozen=True)
class PhoneWindow:
    tag: str
    project: str = database.PROJECT

    def __post_init__(self):
        if (self.project != database.PROJECT or self.project != infrastructure.PROJECT
                or not isinstance(self.tag, str) or not re.fullmatch("[0-9a-f]{8}", self.tag)):
            raise ValueError("expected written-replay and eight lowercase hexadecimal characters")

    @property
    def schema(self):
        return "written_phone_" + self.tag

    @property
    def broker_name(self):
        return "phone-" + self.tag + "-profile-archive"

    @property
    def app_routes(self):
        return ", ".join(f"public.{self.schema}_{fn}" for fn in APP_SIGNATURES)

    def _bind(self, text):
        return (text.replace("written_unified", self.schema)
                .replace("written_joint_", self.schema + "_")
                .replace("joint-profile-archive", self.broker_name)
                .replace("written-joint-", "written-phone-" + self.tag + "-"))

    def build(self, owner, import_id, *, photo=None, art_live=False, hometown_enabled=True):
        """Pin the JPEG shipped with the app and restrict every route to the fixture."""
        if type(art_live) is not bool:
            raise ValueError("expected an explicit artwork mode")
        if type(hometown_enabled) is not bool:
            raise ValueError("expected an explicit hometown mode")
        if photo is None:
            photo = client.photo()
        if sha256(photo).hexdigest() != PHOTO_SHA256:
            raise ValueError("expected the pinned staging checkerboard")
        sql = database.build(owner, import_id, photo, project=self.project)
        sql = _replace_once(sql, "email ilike '%@example.com'",
                            "email ~ '^joint-[A-Za-z0-9._+-]+@example[.]com$'")
        # Auth.uid() is necessary even when two test users have the same metadata.
        # The admission function also gates each Storage policy, so a valid JWT
        # cannot outlive the database window. Its return value contains no token.
        tail = "notify pgrst,'reload schema';\ncommit;"
        admission = f"""
create function public.written_joint_admission() returns jsonb
language sql volatile security definer set search_path='' set timezone='UTC' as $$
    select jsonb_build_object('owner',a.user_id,'import_id',a.import_id,'deadline',a.deadline,
                              'requested',a.requested_at is not null,'art_live',{str(art_live).lower()},
                              'hometown_enabled',has_function_privilege('authenticated',
                                  'public.written_joint_save_memory_hometown(text,text)','execute'))
    from written_unified.admission a
    where a.user_id=auth.uid() and a.deadline>clock_timestamp()
      and written_unified.profile_test_eligible(a.user_id)
$$;
revoke all on function public.written_joint_admission() from public,anon,authenticated,service_role;
grant execute on function public.written_joint_admission() to authenticated;
"""
        routes = _review_functions() + APP_ROUTES + f"""
revoke all on function {self.app_routes} from public,anon,authenticated,service_role;
grant execute on function {self.app_routes} to authenticated;
"""
        if not hometown_enabled:
            routes += "revoke execute on function public.written_joint_save_memory_hometown(text,text) from authenticated;\n"
        return self._bind(_replace_once(sql, tail, admission + routes + tail))

    def storage_policies(self, owner):
        sql = database.storage_policies(owner, project=self.project)
        scope = "bucket_id='library-photos'"
        if sql.count(scope) != 3:
            raise ValueError("review changed Storage policies")
        return self._bind(sql.replace(scope, scope + " and public.written_joint_admission() is not null"))

    def broker(self):
        return self._bind(database.broker(project=self.project))

    def samples(self):
        """Only needed for explicitly armed live artwork. No app read grant."""
        return self._bind((HERE / "samples.sql").read_text())

    def close(self):
        """Run inside the same guarded transaction as joint close.sql.

        Disable both schedules and remove uploads and sign out before expiry.
        Set the local test_owner and test_other settings as documented there.
        """
        sql = (HERE / "close.sql").read_text()
        return self._bind(_replace_once(sql, "revoke execute on function public.written_joint_profile_request",
            f"revoke execute on function public.written_joint_admission(), {self.app_routes},\n"
            "    public.written_joint_profile_request"))

    def retire(self):
        """Run instead of close() inside the same transaction with both identities.

        Restrict every drop. An unexpected outside dependency must roll back
        the closure as well as the cleanup, preserving all other fixtures.
        """
        ns = self.schema
        schemas = [ns + suffix for suffix in ("", "_app", "_api", "_ontology", "_semantic")]
        return self.close() + f"""
drop function public.{ns}_admission(), {self.app_routes},
    public.{ns}_profile_request(uuid), public.{ns}_profile_review(uuid),
    public.{ns}_save_memory_hometown(text,text), public.{ns}_pet_sticker(uuid,text,text),
    public.{ns}_personality_origin_art(uuid), public.{ns}_profile_archive_path(uuid,text),
    public.{ns}_profile_dispatch(text), public.{ns}_sticker_dispatch(text) restrict;

-- Three functions use table row types. Drop these before their tables.
drop function {ns}.personality_latest_claim_edits(uuid),
    {ns}.campus_profile_eligible({ns}.campus_profile_runs),
    {ns}.campus_profile_payload({ns}.campus_profile_runs) restrict;
do $$ declare
    owned text[] := array[{",".join(repr(name) for name in schemas)}];
    targets text;
begin
    select string_agg(format('%I.%I',n.nspname,c.relname),',') into strict targets
      from pg_catalog.pg_class c join pg_catalog.pg_namespace n on c.relnamespace=n.oid
     where n.nspname=any(owned) and c.relkind='v';
    execute 'drop view ' || targets || ' restrict';
    select string_agg(format('%I.%I',n.nspname,c.relname),',') into strict targets
      from pg_catalog.pg_class c join pg_catalog.pg_namespace n on c.relnamespace=n.oid
     where n.nspname=any(owned) and c.relkind='r';
    execute 'drop table ' || targets || ' restrict';
    select string_agg(format('%I.%I(%s)',n.nspname,p.proname,
                      pg_catalog.pg_get_function_identity_arguments(p.oid)),',') into strict targets
      from pg_catalog.pg_proc p join pg_catalog.pg_namespace n on p.pronamespace=n.oid
     where n.nspname=any(owned) and p.prokind='f';
    execute 'drop function ' || targets || ' restrict';
end $$;
drop schema {",".join(schemas)} restrict;
drop role {ns}_profile_job, {ns}_pet_job, {ns}_origin_job,
    {ns}_worker, {ns}_pet, {ns}_origin;
"""

    def _art_command(self, command, lane):
        # The artwork worker also embeds compressed source with schema-qualified
        # SQL. Rebind and rehash it as well as the outer grants and login checks.
        head, sep, args = command.rpartition("\n_launch(")
        payload, marker, rest = args.partition(", _worker, ")
        if not sep or not marker:
            raise ValueError("review changed worker command")
        modules = ast.literal_eval(payload)
        expected = {"pet_reference", "pet_artist"} if lane == "pet" else {"origin_art_worker"}
        if set(modules) != expected | {"sticker_worker"}:
            raise ValueError("unexpected art modules")
        for name, (digest, encoded) in modules.items():
            raw = zlib.decompress(b64decode(encoded, validate=True))
            if sha256(raw).hexdigest() != digest:
                raise ValueError("changed joint artwork source")
            raw = raw.replace(b"written_unified.", self.schema.encode() + b".")
            compile(raw, name, "exec")
            modules[name] = (sha256(raw).hexdigest(), b64encode(zlib.compress(raw, 9)).decode())
        return self._bind(head) + sep + repr(modules) + marker + rest

    def task(self, account, vpc, lane, secrets, *, live=False):
        """Use joint staging secret ARNs for this tag. No client task or live Bedrock."""
        if lane not in ("profile", "pet", "origin"):
            raise ValueError("the iPhone is the client")
        doc = infrastructure.task(account, self.tag, vpc, lane, secrets, live=live)
        task = doc["Resources"]["Task" if lane == "profile" else "Job"]
        container, = task["Properties"]["ContainerDefinitions"]
        source, = container["Command"]
        command = self._bind(source) if lane == "profile" else self._art_command(source, lane)
        if self.schema not in command or len(command.encode()) > 40000:
            raise ValueError("unexpected task command")
        compile(command, "<phone-worker>", "exec")
        container["Command"] = [command]
        return doc

    def launcher(self, account, cluster, group, subnets, tasks, lane, secrets):
        """Render a disabled dispatcher with distinct RPC and startedBy names."""
        doc = infrastructure.launcher(account, self.tag, cluster, group, subnets, tasks, lane, secrets)
        code = doc["Resources"]["Tick"]["Properties"]["Code"]
        code["ZipFile"] = self._bind(code["ZipFile"])
        route = "profile" if lane == "profile" else "sticker"
        if (f"/rpc/{self.schema}_{route}_dispatch" not in code["ZipFile"]
                or f"written-phone-{self.tag}-" not in code["ZipFile"]
                or doc["Resources"]["Heartbeat"]["Properties"]["State"] != "DISABLED"):
            raise ValueError("unexpected phone dispatcher")
        compile(code["ZipFile"], "index.py", "exec")
        return doc
