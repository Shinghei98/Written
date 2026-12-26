"""Offline rehearsal of Written's signed-in artwork APIs and two production workers."""
import base64
from contextlib import contextmanager
from copy import deepcopy
from io import BytesIO
import json
import os
from pathlib import Path
from unittest.mock import patch
from uuid import uuid4

from PIL import Image
import psycopg
from psycopg.conninfo import conninfo_to_dict
from psycopg.types.json import Jsonb

from finish_origin_art import PRINT
from origin_art import Editions, Place
from origin_art_worker import Illustrator, process_one
from pet_artist import PetArtist
from staging_art import _validate
from sticker_worker import pet_once
from test_pet_reference import capture

HERE = Path(__file__).resolve().parent
MIGRATIONS = HERE.parents[2] / "supabase/migrations"


def require(value, reason):
    if not value:
        raise AssertionError(reason)


def reading(fields, research=False):
    message = dict(type="message", content=[dict(type="output_text", text=json.dumps(fields))])
    output = [message]
    if research:
        output.append(dict(type="web_search_call", status="completed",
                           action=dict(sources=[dict(url="https://fixture.invalid/")])))
    return dict(status="completed", output=output)


def painting(image):
    buf = BytesIO()
    image.save(buf, "PNG")
    return dict(data=[dict(b64_json=base64.b64encode(buf.getvalue()).decode())])


class PetFixture(PetArtist):
    """Replace only the provider boundary. Keep the lease probes in PetArtist._post."""
    def _post(self, path, payload, verify):
        verify()
        if path == "/v1/responses":
            spec = payload["text"]["format"]
            require(spec["name"] in ("pet_source", "pet_review"), "pet-review")
            return reading({key: True for key in spec["schema"]["required"]})
        require(path in ("/v1/images/generations", "/v1/images/edits") and "Corgi" in payload["prompt"]
                and "PrivateName" not in payload["prompt"], "pet-projection")
        image = Image.new("RGBA", (1024, 1024))
        image.paste((101, 83, 58, 255), (256, 128, 768, 896))
        return painting(image)


class CityFixture(Illustrator):
    def _post(self, path, payload, timeout):
        if path == "/v1/images/edits":
            require("St. Louis" in payload["prompt"], "hometown-prompt")
            # A known-good panel tests the PNG pipeline. This is not a visual evaluation.
            _, stamp = Editions().lookup(Place("Tokyo", "JP"))
            with Image.open(BytesIO(stamp)) as original:
                return painting(original.crop(PRINT))
        require(path == "/v1/responses", "unexpected-origin-request")
        name = payload["text"]["format"]["name"]
        if name == "city_landmark":
            return reading(dict(verified=True, landmark="Gateway Arch",
                                scene="A steel arch rises over the riverfront."), research=True)
        require(name == "city_print_review", "unexpected-origin-review")
        return reading(dict(title="St. Louis", reference_title="Hong Kong", issues=[],
                            landmark_matches=True, same_series=True, clean_print=True))


def no_archive(*_):
    raise AssertionError("unexpected-archive-request")


def bootstrap():
    """Replay the same dependencies as the synthetic hometown migration tests."""
    def part(number, start=None, end=None):
        path, = MIGRATIONS.glob(f"{number:04}_*.sql")
        body = path.read_text()
        return body[body.index(start):body.index(end, body.index(start))] if start else body

    yield (HERE / "setup.sql").read_text()
    yield part(495, "create function private.profile_test_eligible", "-- Older clients")
    yield part(500)
    yield part(542, "create table private.import_storage_generations", "create function api.import_storage_root")
    yield part(542, "create view private.current_import_objects", "-- Shared locks")
    yield part(542, "create or replace function private.personality_revision",
               "create or replace function private.draft_processor_options")
    yield part(524, "create or replace function private.enqueue_personality_analysis",
               "create or replace function private.clear_personality_questions")
    yield part(524, "create or replace function private.personality_question_scope", "-- Preserve the claim review RPC")
    yield part(535)
    yield part(544)
    yield "drop table private.personality_claim_reports;"
    yield part(509, "create table if not exists private.personality_claim_reports",
               "create or replace function private.publish_personality_claims")
    yield part(521, "create or replace function private.current_personality_writer", "-- The deferred")
    yield part(521, "alter table private.personality_claim_reports", "-- Keep the original")
    yield part(524, "create or replace function private.personality_review_scope", "-- The worker owns")
    yield """
        create table private.personality_questions(user_id uuid,import_id uuid,answer text,
                                                  neutral_at timestamptz,provenance jsonb);
        create table private.personality_response_history(
            user_id uuid,import_id uuid,question_id text,question text,concept_key text,response text,
            answered_at timestamptz,origin text,provenance jsonb,favourite boolean);
        create table private.personality_concept_aliases(user_id uuid,question_id text,concept_key text);
        alter table private.personality_claims add column memory_lists jsonb,add column evidence_score smallint;
    """
    yield part(509, "create or replace function private.personality_latest_claim_edits", "-- Retain the historical tie")
    yield part(509, "create or replace function private.personality_review_items", "-- As in 0505")
    # 0510 preserves the original projection under this name for the newer read model.
    yield """alter function private.personality_review_items(uuid,uuid,text,text,text)
                 rename to personality_review_items_0509;"""
    yield part(530)
    yield part(532, "alter table private.personality_claims", "create or replace function api.personality_claim_review")
    yield part(536)
    for number in (545, 546, 547, 548):
        yield part(number)
    yield """
        grant usage on schema private to pet_worker, origin_worker;
        grant execute on function private.lease_pet_art(),private.pet_ticket_current(uuid),
            private.finish_pet_art(uuid,text,bytea) to pet_worker;
        grant execute on function private.lease_origin_art(),private.origin_ticket_current(uuid),
            private.finish_origin_art(uuid,text,bytea),private.fail_origin_art(uuid) to origin_worker;
    """


def scalar(db, statement, *args):
    row = db.execute(statement, args).fetchone()
    return row[0] if row else None


def seed(dsn, owner, reply, profile, records):
    with psycopg.connect(dsn) as db:
        scalar(db, "select set_config('request.jwt.claim.sub',%s,true)", str(owner))
        db.execute("insert into auth.users(id,email) values(%s,'fixture@example.invalid')", (owner,))
        db.execute("insert into public.source_connections(user_id,source) values(%s,'chatgpt'),(%s,'chewy')",
                   (owner, owner))
        db.execute("""insert into storage.objects(bucket_id,name,owner_id,version)
            values('library-photos',private.import_storage_root(%s)||'/internal-import.json',%s,'1')""",
                   (owner, str(owner)))
        db.execute("""insert into public.distilled_records
            (user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
            values(%s,'chewy','pet','pet-1','PrivateName','Dog','Dog · Corgi','{"color":"Red"}',now())""",
                   (owner,))
        rows = records(str(owner), str(reply)) if records else [dict(
            source='chatgpt', data_type='personality_v4', item_id='current', detail='Synthetic reply',
            extra={'import_id': str(reply)})]
        for source in ('photos', 'amazon'):
            db.execute('insert into public.source_connections(user_id,source) values(%s,%s)', (owner, source))
        db.execute("update public.source_connections set last_distilled_at=now() where user_id=%s", (owner,))
        for row in rows:
            db.execute('''insert into public.distilled_records(user_id,source,data_type,item_id,name,creator,detail,extra,collected_at)
                values(%s,%s,%s,%s,%s,%s,%s,%s,now())''', (owner, row['source'], row['data_type'], row['item_id'],
                row.get('name'), row.get('creator'), row.get('detail'), Jsonb(row.get('extra', {}))))
        db.execute("set constraints all immediate")
        require(scalar(db, "select api.request_personality_analysis(%s)", reply), "missing-job")
        db.execute("update private.personality_jobs set ready_at=now() where user_id=%s", (owner,))
        rev = scalar(db, "select revision from private.personality_jobs where user_id=%s", owner)

    result = profile(owner, reply, rev) if profile else {"digest": "a" * 64, "claims": []}
    with psycopg.connect(dsn) as db:
        if result.get("before_publish"):
            result["before_publish"](db)
        db.execute("select set_config('written.card_selection',private.personality_card_selection(),true)")
        db.execute("""insert into public.distilled_records(user_id,source,data_type,item_id,extra,collected_at)
            values(%s,'chatgpt','personality_result','current',%s,now())""",
                   (owner, Jsonb({"import_id": str(reply), "prediction_sha256": result["digest"]})))
        db.execute("update private.personality_jobs set completed_at=clock_timestamp() where user_id=%s", (owner,))
        require(scalar(db, "select private.publish_personality_claims(%s,%s,%s,%s,%s,%s::text[])",
                       owner, reply, rev, result["digest"], Jsonb(result["claims"]), result.get("withheld", [])),
                "claim-publication")
        count = scalar(db, "select count(*) from private.personality_claims where user_id=%s", owner)
        require(count == len(result["claims"]), "missing-claims")
    return result["claims"]


@contextmanager
def session(dsn, role, owner=None):
    with psycopg.connect(dsn) as db:
        if owner:
            scalar(db, "select set_config('request.jwt.claim.sub',%s,true)", str(owner))
        db.execute(psycopg.sql.SQL("set local role {}").format(psycopg.sql.Identifier(role)))
        yield db


def run(dsn, profile=None, records=None, remote=None):
    """Only a disposable cluster on a local socket, without any deployment credentials."""
    params = conninfo_to_dict(dsn)
    host = params.get("host", "")
    require(host.startswith("/") and "," not in host and params.get("dbname") == "written_rehearsal"
            and not os.getenv("PGHOSTADDR")
            and not os.getenv("PGSERVICE") and not set(params) - {"host", "dbname", "port", "user"},
            "expected-local-postgres")
    with psycopg.connect(dsn, autocommit=True) as db:
        require(scalar(db, """select inet_server_addr() is null and current_setting('listen_addresses')=''
            and current_database()='written_rehearsal'
            and not exists(select from pg_namespace where nspname in ('private','api','auth','storage'))"""),
                "expected-disposable-cluster")
        for sql in bootstrap():
            db.execute(sql)

    owner, reply = (remote.owner, remote.reply) if remote is not None else (uuid4(), uuid4())
    other = uuid4()
    claims = seed(dsn, owner, reply, profile, records)
    with psycopg.connect(dsn) as db:
        db.execute("insert into auth.users(id,email) values(%s,'other@example.invalid')", (other,))

    def call(sql, *args, who=owner):
        with session(dsn, "authenticated", who) as db:
            return scalar(db, sql, *args)

    def pet(action="status", scope=None, who=owner):
        return call("select payload from api.pet_sticker(%s,%s,%s)", reply, action, scope, who=who)

    def city(who=owner):
        return call("select payload from api.personality_origin_art(%s)", reply, who=who)

    def origin_work():
        with patch.dict(os.environ, WRITTEN_ORIGIN_FINISHER="portable"):
            return process_one(lambda: session(dsn, "origin_worker"), Editions(), CityFixture("fixture"))

    def pet_work(read=no_archive):
        return pet_once(lambda: session(dsn, "pet_worker"), "fixture", PetFixture("fixture"), read=read)

    require(city() is None and pet() is None, "unrequested-art")
    save = "select payload from api.save_memory_hometown(%s,%s)"
    call(save, "St. Louis", "US")
    require(city()["originArt"] is None and origin_work(), "origin-job")
    home = city()
    require(home["originSource"] == "user" and home["originLandmark"] == "Gateway Arch", "origin-result")
    review_sql = "select payload from api.personality_claim_review(%s)"
    review = call(review_sql, reply)
    require(review["ready"] and not review["unavailable"] and review["originArt"] == home["originArt"],
            "review-readback")
    require(call(review_sql, reply, who=other) is None, "review-cross-account")
    require(len(review["items"]) == len(claims), "review-count")
    for item, submitted in zip(review["items"], claims):
        require(all(item[k] == submitted[k] for k in ("id", "kind", "label", "reason", "confidence"))
                and item["evidence_count"] == len(submitted["evidence"]), "changed-review-claim")
        require(item["receipt"] and item["receipt"] != submitted["receipt"]
                and not {"model", "evidence", "revision"}.intersection(item), "private-review-fields")
    city_png = base64.b64decode(home["originArt"], validate=True)
    _validate("origin", city_png)
    call(save, "St. Louis", "US")
    require(not origin_work() and city() == home and city(other) is None, "origin-replay-or-leak")

    require(not pet_work() and pet()["state"] == "available" and not pet_work(), "implicit-opt-in")
    previous = None
    for basis in ("description", "portrait"):
        read = no_archive
        if basis == "portrait":
            photo = BytesIO()
            Image.new("RGB", (96, 96), "brown").save(photo, "PNG")
            _, files = capture("chewy", [("pet-1", "PrivateName", "Dog", "Corgi", "Red", photo.getvalue())])
            with psycopg.connect(dsn) as db:
                root = scalar(db, "select private.import_storage_root(%s)", owner)
                for file in files:
                    db.execute("""insert into storage.objects(bucket_id,name,owner_id,version)
                                values('raw-source-archives',%s,%s,'1')""", (root + "/" + file, str(owner)))

            def read(project, ticket, file):
                with session(dsn, "service_role") as db:
                    path = scalar(db, "select public.pet_archive_path(%s,%s)", ticket, file)
                    require(path == root + "/" + file, "archive-grant")
                return files[file]

        state = pet()
        scope = state["scope"]
        require(state["state"] == "available" and scope != previous and pet("request_v1", previous) is None,
                "stale-consent")
        previous = scope
        for _ in range(2):
            require(pet("request_v1", scope)["state"] == "pending", "pet-opt-in")
        require(pet_work(read), "pet-worker")
        ready = pet()
        require(ready["state"] == "ready" and ready["basis"] == basis, "pet-result")
        pet_png = base64.b64decode(ready["png"], validate=True)
        _validate("pet", pet_png)
        require(pet(who=other) is None and pet("request_v1", scope, other) is None
                and pet("remove", scope, other) is None, "pet-cross-account")
        require(pet("request_v1", scope) == ready and not pet_work(), "pet-replay")
        if remote is not None and basis == "portrait":
            remote.capture(deepcopy(review), city_png, pet_png)

    require(pet("remove", scope)["state"] == "removed" and pet("request_v1", scope)["png"] is None
            and not pet_work(), "withdrawn-pet")

    # A new archive version requires fresh consent. A further change during
    # painting invalidates both archive access and publication of the valid PNG.
    def change_manifest(version):
        with psycopg.connect(dsn) as db:
            db.execute("""update storage.objects set version=%s where owner_id=%s
                and bucket_id='raw-source-archives' and name like '%%manifest.json.gz'""", (version, str(owner)))

    change_manifest("2")
    require(pet("request_v1", pet()["scope"])["state"] == "pending", "updated-consent")
    with session(dsn, "pet_worker") as db:
        ticket = scalar(db, "select ticket from private.lease_pet_art()")
        require(scalar(db, "select private.pet_ticket_current(%s)", ticket), "new-pet-lease")
    change_manifest("3")
    with session(dsn, "service_role") as db:
        require(scalar(db, "select public.pet_archive_path(%s,%s)", ticket, next(iter(files))) is None,
                "stale-archive-access")
    with session(dsn, "pet_worker") as db:
        require(not scalar(db, "select private.finish_pet_art(%s,'portrait',%s)", ticket, pet_png),
                "stale-pet-published")
    require(pet()["state"] == "available" and not pet_work(), "stale-pet-visible")

    call(save, "Chicago", "US")
    with session(dsn, "origin_worker") as db:
        ticket = scalar(db, "select ticket from private.lease_origin_art()")
        require(scalar(db, "select private.origin_ticket_current(%s)", ticket), "new-city-lease")
    call(save, None, None)
    with session(dsn, "origin_worker") as db:
        require(not scalar(db, "select private.finish_origin_art(%s,'Fixture',%s)", ticket, city_png),
                "stale-city-published")
    require(city() is None and not origin_work(), "cleared-origin")
    return dict(claims=len(claims), review_items=len(review["items"]), pet_description=1, pet_portrait=1, home_city=1,
                replay="passed", cross_account="passed", withdrawal="passed", stale_art_rejected=2)
