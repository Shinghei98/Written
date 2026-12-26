"""Production Written import, direct analysis, sealed review and private publication payload.

Only generated source records are accepted. Never log the result other than its summary.
"""
import base64
from contextlib import redirect_stdout
from functools import partial
from hashlib import sha256
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from uuid import UUID

from PIL import Image

import card_delivery
import claim_review
import direct_claims
import incremental_sol
import prepare_internal_recall as prep
from publish_personality_result import verified_proof, verified_receipt
import run_sol_analysis as sol
import smoke
import sol_wire
import swipe_receipts
from written_ontology import sol_recall as recall
from written_ontology.sol_pipeline import _json


TIME = "2025-02-01T00:00:00Z"
SOURCES = ("amazon", "chatgpt", "chewy", "photos")


def records(owner_id, import_id):
    """The exact synthetic Personality and purchase inputs to seed before leasing the job."""
    owner, import_id = str(UUID(str(owner_id))), str(UUID(str(import_id)))
    visits = [
        ["e01", "s01", "g01", "2025-01-08", "did", "I played three chess games with friends after class."],
        ["e02", "s02", "g02", "2025-01-15", "did", "I played in our weekly chess club match."],
        ["e03", "s03", None, "2025-01-19", "said", "Playing chess is my favorite hobby."],
    ]
    return [
        dict(user_id=owner, source="chatgpt", item_id="current", data_type="personality_v4",
             name="Personality", creator="", detail="\n".join(map(json.dumps, visits)),
             extra=dict(import_id=import_id, provider="chatgpt")),
        dict(user_id=owner, source="amazon", item_id="order-1", data_type="purchased_product",
             name="Folding chess set", creator="", detail="", extra=dict(ordered="2025-01-06")),
    ]


def _snapshot(owner, import_id, db):
    expected = records(owner, import_id) + [
        dict(user_id=owner, source="chewy", data_type="pet", item_id="pet-1", name="PrivateName",
             creator="Dog", detail="Dog · Corgi", extra={"color": "Red"})]
    if db is None:
        links = [dict(source=s, user_id=owner, connected_at="2025-01-01T00:00:00Z") for s in SOURCES]
        return expected, links
    # Refuse unrelated owners, mixed snapshots, edited records and additional data. Never
    # send an unrecognized value, even when connected to an unexpected staging database.
    rows = db.execute("""
        select jsonb_build_object('source', source, 'user_id', user_id, 'item_id', item_id,
               'data_type', data_type, 'name', name, 'creator', creator, 'detail', detail, 'extra', extra)
        from public.summary_distilled_records
        where user_id = %s and removed_at is null
        order by source, data_type, item_id limit 4
    """, (UUID(owner),)).fetchall()
    actual = [row for row, in rows]
    if actual != sorted(expected, key=lambda r: r["source"]):
        raise ValueError("Unexpected staging records")
    links = db.execute("""
        select source, to_jsonb(c)->>'connected_at',
               case when source='photos' and exists (
                   select from private.personality_photo_cutoffs where user_id = %s and import_id = %s
               ) then to_jsonb(c)->>'connected_at' else to_jsonb(c)->>'last_distilled_at' end
        from public.source_connections c where user_id = %s order by source limit 5
    """, (UUID(owner), UUID(import_id), UUID(owner))).fetchall()
    if tuple(row[0] for row in links) != SOURCES:
        raise ValueError("Unexpected staging connections")
    return actual, [dict(source=s, user_id=owner, connected_at=at, last_distilled_at=stamp)
                    for s, at, stamp in links]


def _import(root, owner, import_id, snapshot_records, links):
    snapshot, consent, key = root/"snapshot.json", root/"consent.json", root/"key"
    key.write_bytes(secrets.token_bytes(32))
    recall.document(snapshot, dict(owner_id=owner, at=TIME, records=snapshot_records, connections=links))
    recall.document(consent, dict(owner_id=owner, build="77", schema=prep.IMPORT_SCHEMA,
                                  purpose="private_profile_evaluation"))
    photos = root/"photos"
    photos.mkdir()
    path = photos/("a"*32 + ".jpg")
    with Image.open(BytesIO(base64.b64decode(smoke.board().split(",")[1]))) as pattern:
        pattern.convert("RGB").save(path, "JPEG", quality=95)
    photo = dict(file=path.name, kind="captured", created="2025-01-08", sha256=recall.sha(path))
    recall.document(photos/"manifest.json", dict(visibility="visible-only-v1", owner_id=owner, photos=[photo]))
    recall.document(root/"photo-receipt.json", dict(owner_id=owner, missing=[], files={path.name: photo["sha256"]},
                                                  manifest_sha256=recall.sha(photos/"manifest.json")))
    run = root/"run"
    # The fixed image contains no lettering. Disable both Swift and Tesseract for this one-shot task.
    previous = os.environ.get("PATH")
    try:
        os.environ["PATH"] = os.devnull
        proof = prep.prepare(owner_id=owner, snapshot=snapshot, consent=consent, key=key, output=run)
    finally:
        if previous is None:
            os.environ.pop("PATH", None)
        else:
            os.environ["PATH"] = previous
    if proof["cards_by_source"] != {"amazon": 1, "chatgpt": 3, "chewy": 1, "photos": 1}:
        raise ValueError("Unexpected source inventory")
    return run, key, proof


def _fixture(body):
    request = json.loads(body)
    if request["model"] == smoke.LUNA:
        return smoke.offline(body)
    prompt = request["input"][0]["content"][0]["text"]
    rows = json.loads(prompt.partition(sol_wire.MARKER)[2])["evidence"]
    events = [r[0] for r in rows if r[1:3] == ["chatgpt", "did"]]
    context = [r[0] for r in rows if r[1] in {"photos", "amazon"}]
    wire = dict(terms=[dict(n=["playing chess"], c=[dict(t="activity",
        s=["Played chess on two different dates."], r=[["diagnostic", *events], ["context", *context]])])])
    return dict(status="completed", output=[dict(type="message", role="assistant",
                content=[dict(type="output_text", text=json.dumps(wire))])])


class _Session(incremental_sol.Session):
    """Use the worker's job plan and binder with one direct Responses call per job."""
    def __init__(self, root, key, send):
        super().__init__(root, key)
        self.send = send
        self.calls = []

    def read(self, job, cache, verify):
        if self.calls + [job.task] not in (["vision"], ["vision", "fusion"]):
            raise ValueError("Unexpected reader sequence")
        vision = job.task == "vision"
        model = smoke.LUNA if vision else smoke.SOL
        if "openai." + job.model != model or len(job.images) != int(vision):
            raise ValueError("Unexpected reader")
        request, prompt = sol._request_key(job)
        packet = sol_wire.prepare(prompt, job.schema)
        content = [dict(type="input_text", text=packet.prompt)]
        for path, card in zip(job.images, job.cards):
            data = path.read_bytes()
            if sha256(data).hexdigest() != card["image_sha256"]:
                raise ValueError("Changed image")
            url = "data:image/jpeg;base64," + base64.b64encode(data).decode("ascii")
            content.append(dict(type="input_image", image_url=url))
        body = _json(dict(model=model, store=False, stream=False, max_output_tokens=1024 if vision else 4096,
                          reasoning=dict(effort=sol._effort(job.model)),
                          input=[dict(role="user", content=content)],
                          text=dict(format=dict(type="json_schema", strict=True, name=job.task,
                                                schema=packet.schema)))).encode()
        if len(body) > 128 * 1024 or b"PrivateName" in body:
            raise ValueError("Invalid packet")
        verify()
        self.calls.append(job.task)
        raw = smoke.read_response(self.send(body), packet)
        result = sol._validate(job, raw)
        if result.get("missing") or not result.get("observations", result.get("claims")):
            raise ValueError("No grounded findings")
        if vision:
            note, = result["observations"].values()
            if not any(word in note.casefold() for word in ("check", "chess", "squares", "alternating")):
                raise ValueError("Expected a checkerboard observation")
        saved = dict(request=request, response_sha256=sha256(_json(raw).encode()).hexdigest())
        direct_claims.bind(job, result, saved)
        self._record(job, request, result)
        return result


def run(*, owner_id=UUID(int=1), import_id=UUID(int=2), revision=sha256(b"staging").hexdigest(),
        live=False, db=None, before_send=None):
    """Return arguments for the worker's private publication transaction.

    db is an optional staging-only autocommit psycopg connection. The harness rechecks
    its lease with before_send, then validates the revision again in the write transaction.
    """
    owner, current = UUID(str(owner_id)), UUID(str(import_id))
    if not owner.int or not current.int or type(live) is not bool or not swipe_receipts._hash(revision):
        raise ValueError("Invalid synthetic import identity or mode")
    with TemporaryDirectory(prefix="campus-") as tmp, redirect_stdout(StringIO()):
        root = Path(tmp)
        snapshot = _snapshot(str(owner), str(current), db)
        run, key, proof = _import(root, str(owner), str(current), *snapshot)

        def verify():
            if verified_proof(run, owner, key) != proof or proof["chatgpt_import_id"] != str(current):
                raise ValueError("Changed import")
            recall.source_index(run)
            if db is not None and snapshot != _snapshot(str(owner), str(current), db):
                raise ValueError("Changed snapshot")

        def guard():
            verify()
            if before_send is not None and before_send() is False:
                raise ValueError("Superseded lease")

        verify()
        send = partial(smoke.post, smoke.task_credentials()) if live else _fixture
        session = _Session(root/"cache", key.read_bytes(), send)
        count = sol.analyze(run, incremental=session, before_send=guard)
        sealed = root/"sealed"
        actual, checked, digest = verified_receipt(run=run, output=sealed, owner_id=owner, key=key)
        if actual != owner or checked != proof or session.calls != ["vision", "fusion"]:
            raise ValueError("Incomplete signed import")
        raw = (sealed/"predictions.json").read_bytes()
        cards, view = card_delivery.sealed(raw, digest, root/"deck", verify, (), owner=owner)
        claims, index, withheld = claim_review.inventory(json.loads(raw), digest, (), review=view)
        questions = [swipe_receipts.bind(card, owner, current, revision, digest) for card in cards]
        evidence = claim_review.question_evidence(cards, questions, index)
        if not claims or not any("chess" in claim["label"].lower() for claim in claims):
            raise ValueError("Missing expected synthetic claim")
        summary = dict(sources=len(proof["sources"]), observations=len(index), findings=count,
                       claims=len(claims), questions=len(questions), live=live)
        return dict(digest=digest, proof=proof, claims=claims, withheld=withheld,
                    questions=questions, question_evidence=evidence, summary=summary)
