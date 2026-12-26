"""A disposable Fargate client and three workers using the campus admission RPC.

No provider permissions. No Edge deployment. A third synthetic login can read
only the pinned pair of objects during a valid lease. In production the
profile-archive Edge broker supplies this check instead.
"""
import inspect
from uuid import UUID

from aws.campus.joint import client, database, infrastructure
from aws.campus.joint.phone import PhoneWindow, _replace_once
from aws.campus.profile.replay import pgcmd


def _broker_source(window):
    # Reuse the test client's capped HTTPS transport, without its CLI.
    prelude = inspect.getsource(client.profile).split("def run(action, report):")[0]
    return prelude + f"""
if HOST != os.environ['WRITTEN_PROFILE_REF'] + '.supabase.co':
    raise RuntimeError('target')
config = json.loads(os.environ.pop('WRITTEN_PROFILE_PASSWORD'))
os.environ['WRITTEN_PROFILE_PASSWORD'] = config.pop('pw')
if config['broker']['email'] != 'joint-{window.tag}-broker@example.com':
    raise RuntimeError('binding')

class SampleArchive(profile_worker.ProfileStorage):
    def __init__(self, ref, owner, ticket, anon):
        super().__init__(ref, owner, ticket, anon)
        self.lease = str(ticket)
        self.login = Session(config['key']).login(config['broker'])
        self.reader = self.login.__enter__()

    def read(self, name, version=None):
        require(name in FILES and self.root)
        def grant():
            return self.reader.call('POST', '/rest/v1/rpc/{window.schema}_profile_archive_path',
                                    dict(p_ticket=self.lease, p_file=name))
        meta = grant()
        require(meta and meta['path'] == self.root + '/' + name)
        require(version is None or version == meta['version'])
        raw = self.reader.call('GET', '/storage/v1/object/authenticated/' + BUCKET + '/' + meta['path'],
                               binary=True)
        require(len(raw) == meta['bytes'] and grant() == meta)
        return raw

    def release(self):
        try:
            self.login.__exit__(None, None, None)
        finally:
            super().release()

profile_worker.ProfileStorage = SampleArchive
"""


def task(window, account, vpc, lane, secrets):
    if lane == "client":
        return infrastructure.task(account, window.tag, vpc, lane, secrets)
    doc = window.task(account, vpc, lane, secrets)
    if lane == "profile":
        c, = doc["Resources"]["Task"]["Properties"]["ContainerDefinitions"]
        start = "raise SystemExit(profile_worker.main())"
        source = _replace_once(c["Command"][0], start, _broker_source(window) + start)
        compile(source, "<routed-replay>", "exec")
        c["Command"] = [source]
    return doc


def setup(window: PhoneWindow, owner, batch, broker):
    owner, batch, broker = (str(UUID(str(x))) for x in (owner, batch, broker))
    if len(set((owner, batch, broker))) != 3:
        raise ValueError("use distinct fixture IDs")
    ns = window.schema
    sql = window.build(owner, batch)
    # Keep the pinned owner, marker, connections and manifest. Replace ONLY the
    # manual job insert with the same grant and replay behavior as a real app.
    begin = sql.index(f"    if {ns}_api.request_personality_analysis(")
    end = sql.index(f"    update {ns}.admission set requested_at", begin)
    manifest = sql[sql.index("p_import,'", begin):sql.index("::jsonb)", begin)]
    request = f"""{ns}_api.request_campus_profile({manifest}::jsonb,
            array['amazon','chatgpt','chewy','photos'],'campus-profile-us-v1')"""
    sql = sql[:begin] + f"""
    if (select state from {request}) is distinct from 'queued' then
        raise exception 'ordinary admission rejected';
    end if;
""" + sql[end:]
    sql = _replace_once(sql, "if pin.requested_at is not null then return true; end if;",
        f"if pin.requested_at is not null then return (select state in ('queued','running','complete') from {request}); end if;")

    admission = (pgcmd.PROFILE / "admission.sql").read_text()
    admission = admission.replace("public.written_profile_heartbeat", "REPLAY_HEARTBEAT")
    admission = window._bind(database._bind(pgcmd._isolate(admission)))
    admission = admission.replace("REPLAY_HEARTBEAT", f"public.{ns}_profile_heartbeat")
    # The original path resolver already checks the lease and exact file. Its
    # result contains no credential. Check the same lease again in Storage RLS.
    old = f"grant execute on function public.{ns}_profile_archive_path(uuid,text) to service_role;"
    sql = _replace_once(sql, old, f"grant execute on function public.{ns}_profile_archive_path(uuid,text) to authenticated;")
    start = sql.index(f"create function public.{ns}_profile_archive_path")
    pos = sql.index("where r.ticket = p_ticket", start)
    sql = sql[:pos] + f"where auth.uid()='{broker}' and r.ticket = p_ticket" + sql[pos+len("where r.ticket = p_ticket"):]
    policies = window.storage_policies(owner).strip().removeprefix("begin;").removesuffix("commit;")
    extra = f"""
{admission}
revoke all on all functions in schema {ns}_api from public,anon,authenticated,service_role;
insert into {ns}.campus_profile_budget(closes_at,jobs_left,calls_left,max_photos,max_bytes)
    select deadline,1,3,1,5242880 from {ns}.admission;
insert into {ns}.campus_profile_routes(user_id,expires_at,jobs_left,allowed_sources)
    select user_id,deadline,1,array['amazon','chatgpt','chewy','photos'] from {ns}.admission;
{policies}
create function public.{ns}_reading(p_name text) returns boolean
language sql security definer stable set search_path='' as $$
    select auth.uid()='{broker}' and exists(select from {ns}.campus_profile_runs r
        where r.user_id='{owner}' and r.import_id='{batch}' and r.state='running'
          and public.{ns}_profile_archive_path(r.ticket,split_part(p_name,'/',2))->>'path'=p_name)
$$;
revoke all on function public.{ns}_reading(text) from public,anon,authenticated,service_role;
grant execute on function public.{ns}_reading(text) to authenticated;
create policy {ns}_broker on storage.objects for select to authenticated using(
    auth.uid()='{broker}' and bucket_id='library-photos' and owner_id='{owner}'
    and name in ('{owner}/internal-import.json','{owner}/{pgcmd.PHOTO}') and public.{ns}_reading(name));
"""
    tail = "notify pgrst,'reload schema';\ncommit;"
    return _replace_once(sql, tail, extra + tail)


def retire(window: PhoneWindow, broker):
    ns, broker = window.schema, str(UUID(str(broker)))
    sql = _replace_once(window.retire(), f"drop function {ns}.personality_latest_claim_edits(uuid),",
        f"drop function {ns}.campus_profile_input_current({ns}.campus_profile_runs), {ns}.personality_latest_claim_edits(uuid),")
    return f"""
do $$ begin
    if exists(select from auth.sessions where user_id='{broker}')
       or not exists(select from auth.users where id='{broker}'
          and email='joint-{window.tag}-broker@example.com' and raw_app_meta_data->>'written_test'='profile-v1')
    then raise exception 'unexpected broker'; end if;
end $$;
drop policy {ns}_broker on storage.objects;
drop function public.{ns}_reading(text),public.{ns}_profile_heartbeat(text) restrict;
delete from auth.users where id='{broker}' and email='joint-{window.tag}-broker@example.com';
""" + sql
