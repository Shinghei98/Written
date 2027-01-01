"""One private, pinned Personality import. No desktop state or command-line readers."""
from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
import json
from pathlib import Path
import secrets
from tempfile import TemporaryDirectory
from uuid import UUID

import anchor_review
import card_delivery
import claim_review
import direct_claims
import export_internal_recall as export
import incremental_sol
import origin_match
from personality_worker import verified_confirmations
from photo_verification import bind_files
import prepare_internal_recall as prep
from publish_personality_result import verified_proof, verified_receipt
import run_sol_analysis as sol
import swipe_receipts
from written_ontology import sol_recall as recall
from written_ontology.sol_pipeline import _json


def require(ok):
    if not ok:
        raise export.Refused("Unverified AWS profile input")


class Snapshot(export.Supabase):
    """Serve exactly the ticket's rows and versioned files to the standard exporter."""

    def __init__(self, data, storage, scratch):
        self.owner = UUID(data["owner"])
        self.current = UUID(data["import"])
        self.revision = data["revision"]
        require(self.owner.int and self.current.int and swipe_receipts._hash(self.revision))
        self.sources = set(data["sources"])
        require(len(self.sources) == len(data["sources"]))
        anchor_review.check_scope(data, self.sources)
        self.links = data["links"]
        self.pages = data["pages"]
        if "twitter" in self.sources and data.get("pipeline") in ("campus-us-nova-pro", anchor_review.SOL_PIPELINE):
            link, = [c for c in self.links if c["source"] == "twitter"]
            self.pages = anchor_review.x_archive(self.owner, link, self.pages)
        require(not self.pages or "twitter" in self.sources)
        self.rows = defaultdict(list)
        for row in data["records"]:
            self._owner(row["user_id"])
            require(row["source"] in self.sources and row["source"] != "twitter")
            self.rows[row["source"]].append(row)
        self.archive, self.scratch = storage, scratch
        self.photo_cutoff = any(link["source"] == "photos" for link in self.links)
        require(self.photo_cutoff == (data["manifest"] is not None))
        self.inventory = bind_files(storage, (data["root"], data["manifest"], data["versions"],
                                             not self.photo_cutoff), data["files"])
        require(export.IMPORT in self.inventory and export.DECISION not in self.inventory)
        require(all(type(n) is int and 0 < n <= 5 * 1024**2 and v
                    for name, (v, n) in self.inventory.items() if name != "manifest.json"))
        require(sum(n for v, n in self.inventory.values()) <= 4 * 1024**3)
        self.marker = self._download(export.IMPORT)
        raw, links, routes, _ = export._state(self, self.owner, None, private_sol=True)
        require(json.loads(raw)["schema"] == prep.IMPORT_SCHEMA and
                routes.get("chatgpt", {}).get("route") == "model" and
                self.sources == {c["source"] for c in links})
        require(all(c["source"] != "twitter" or self.pages or not c["record_count"] for c in links))
        require(not self.photo_cutoff or "photos" in self.sources)
        self.prior = data["prior"]
        self.anchors = data.get("anchors")
        self.corrections = data.get("corrections", [])
        self.global_corrections = data.get("global_corrections", [])
        if "anchors" in data:
            require(all(isinstance(rows, list) for rows in
                        (self.anchors, self.corrections, self.global_corrections))
                    and all(a["source"] in self.sources for a in self.anchors + self.corrections))
        else:
            require(not self.corrections and not self.global_corrections)

    def _owner(self, owner):
        require(UUID(str(owner)) == self.owner)

    def _download(self, name):
        version, size = self.inventory[name]
        raw = self.archive.read(name, version=version)
        require(len(raw) == size)
        return raw

    def fetch(self):
        if not self.photo_cutoff:
            return
        rows = json.loads(self.inventory.manifest)["photos"]
        require(len(rows) == self.inventory.photo_count and len(rows) <= 10000)

        def download(row):
            name = row["file"]
            require(export._photo_name(name))
            raw = self._download(name)
            digest = sha256(raw).hexdigest()
            require(row.get("sha256", digest) == digest)
            export._save(self.scratch / name, raw)

        with ThreadPoolExecutor(max_workers=4) as pool:
            # Submit in small groups so a withdrawal doesn't leave thousands of queued reads.
            for i in range(0, len(rows), 16):
                for _ in pool.map(download, rows[i:i+16]):
                    pass

    def storage(self, owner, name):
        self._owner(owner)
        if name == export.IMPORT:
            return self.marker
        if name == "manifest.json" and self.photo_cutoff:
            return self.inventory.manifest
        require(export._photo_name(name) and name in self.inventory)
        return prep._bytes(self.scratch / name)

    def collaborator(self, owner):
        self._owner(owner)
        return True  # required by the SQL ticket guard, including every handoff

    def has_choice(self, owner):
        self._owner(owner)
        return export.DECISION in self.inventory

    def connections(self, owner, selected):
        self._owner(owner)
        require(selected is None)
        return self.links

    def records(self, owner, source, kinds):
        self._owner(owner)
        require(source in self.sources)
        return [r for r in self.rows[source] if r["data_type"] in kinds]

    def current_x_pages(self, owner):
        self._owner(owner)
        return self.pages

    def image_names(self, owner):
        self._owner(owner)
        return {n for n in self.inventory if export._photo_name(n)}

    def query(self, *args):
        raise export.Refused("No direct database access")


class Readers(incremental_sol.Session):
    """Use the shared batch planner and citation binder, never the local CLI retry loop."""

    def __init__(self, root, secret, snapshot, provider, phase):
        def prior(sources):
            return verified_confirmations(snapshot.prior, snapshot.owner, sources)
        super().__init__(root, secret, confirmed_swipes=prior)
        self.provider = provider
        self.report_story_phase = phase
        self.owner = snapshot.owner
        self.anchors = snapshot.anchors
        self.corrections = snapshot.corrections
        self.history = snapshot.global_corrections
        self.review_context = None

    def read(self, job, cache, verify):
        if self.anchors is not None and job.task == "fusion":
            key, result, self.review_context = anchor_review.investigate(
                job, self.provider, verify, anchors=self.anchors, corrections=self.corrections,
                history=self.history, owner=self.owner)
            if not result["claims"]:
                raise sol.AnalysisError("incomplete-profile")
            self._record(job, key, result)
            return result
        key, prompt = sol._request_key(job)
        hashes = tuple(c["image_sha256"] for c in job.cards) if job.task == "vision" else ()
        verify()
        raw = self.provider(prompt, job.schema, job.images, model=job.model, image_hashes=hashes)
        result = sol._validate(job, raw)
        if result.get("missing") or (job.task == "fusion" and not result["claims"]):
            raise sol.AnalysisError("incomplete-profile")
        direct_claims.bind(job, result, dict(request=key, response_sha256=sha256(_json(raw).encode()).hexdigest()))
        self._record(job, key, result)
        return result


def generate(data, storage, provider, current, phase, *, directory=None):
    """Return the publication payload only to the ticket holder. Scratch is per attempt."""
    with TemporaryDirectory(prefix="written-profile-") as scratch:
        root = Path(scratch)
        view = Snapshot(data, storage, root)
        owner, batch = view.owner, view.current
        phase(incremental_sol.StoryPhase.READING)
        view.fetch()
        export_dir, run, sealed, key = (root / n for n in ("export", "run", "sealed", "key"))
        export.run(view, owner_id=owner, output=export_dir)
        export._save(key, secrets.token_bytes(32))
        proof = prep.prepare(owner_id=str(owner), snapshot=export_dir/"snapshot.json",
                             consent=export_dir/"consent.json", key=key, output=run,
                             ocr_cache=root/"ocr")
        sources = {proof["personality_provider"] if s == "chatgpt" else s for s in view.sources}
        require(verified_proof(run, owner, key) == proof and proof["chatgpt_import_id"] == str(batch)
                and proof["sources"] == sorted(sources) and not proof.get("image_review", {}).get("missing"))

        def guard():
            require(current() is not False)
            require(verified_proof(run, owner, key) == proof)
            # Re-evaluate time-sensitive exclusions (e.g. expiring YouTube rows).
            export.run(view, owner_id=owner, recheck=export_dir)

        guard()
        session = Readers(root/"cache", key.read_bytes(), view, provider, phase)
        sol.analyze(run, incremental=session, before_send=guard)
        actual, checked, digest = verified_receipt(run=run, output=sealed, owner_id=owner, key=key)
        require(actual == owner and checked == proof)
        raw = (sealed/"predictions.json").read_bytes()
        cards, review = card_delivery.sealed(raw, digest, root/"deck", guard, (), owner=owner,
                                             directory=directory)
        report = json.loads(raw)
        claims, index, withheld = claim_review.inventory(report, digest, (), review=review)
        if view.anchors is not None:
            require(session.review_context is not None)
            claims = anchor_review.apply_corrections(claims, cards, session.review_context)
            cards = anchor_review.shortlist(cards, report["claims"], review, session.review_context)
        origin = origin_match.agreed_city(index.values(), guard, reader=provider)
        card_delivery.validate(cards)
        delivery = [swipe_receipts.bind(c, owner, batch, view.revision, digest) for c in cards]
        evidence = claim_review.question_evidence(cards, delivery, index)
        guard()
        return dict(digest=digest, owner=str(owner), import_id=str(batch), revision=view.revision,
                    selection=card_delivery.SELECTION, provider=proof["personality_provider"],
                    detail_sha256=proof["chatgpt_detail_sha256"], questions=delivery,
                    aliases=card_delivery.public_name_changes(delivery), evidence=evidence, claims=claims,
                    withheld=withheld, origin=origin._asdict() if origin else None)
