"""Private lineage from a validated Sol question to a single accepted tap.

Receipts contain only references and model metadata. Memories separately
projects owner-facing excerpts through claim_review, without copying images.
"""
from __future__ import annotations

from datetime import date
from hashlib import sha256
import json
from pathlib import Path
import re

from written_ontology import sol_questions as sq
from written_ontology import sol_contract, sol_recall
from written_ontology.model_v0.release import WEIGHTS_FILE
from written_ontology.question_concepts import (card_key, concept_key, legacy_key,
                                                game_play_id, question_id)
from written_ontology.sol_pipeline import MODEL, _json

SCHEMA = "written-swipe-v1"


def digest(value):
    return sha256(_json(value).encode()).hexdigest()


def _require(ok):
    if not ok:
        raise ValueError("Unverified card provenance")


def _hash(value):
    return isinstance(value,str) and re.fullmatch("[a-f0-9]{64}", value) is not None


def _verify_ontology(info, records):
    """Only selected, reference-only predictions belong in a private swipe."""
    versions = {"ontology_version", "scoring_version", "selection_version"}
    hashes = {"weights_sha256", "proposition", "receipt_sha256", "score_sha256"}
    scores = {"support", "importance"}
    _require(isinstance(info, dict) and set(info) == versions | hashes | scores | {
        "as_of", "episodes", "direct_episodes", "selected", "decision"})
    # An earlier release must remain verifiable after a scorer upgrade.
    _require(all(isinstance(info[k], str) and re.fullmatch(r"[A-Za-z0-9_.-]+", info[k])
                 for k in versions) and all(_hash(info[k]) for k in hashes))
    as_of = info["as_of"]
    _require(isinstance(as_of, str) and date.fromisoformat(as_of).isoformat() == as_of
             and info["selected"] is True and info["decision"] in ("ready", "conditional"))
    _require(all(isinstance(info[k], str) and re.fullmatch(r"(?:[0-9]{1,2}\.[0-9]{4}|100\.0000)", info[k])
                 for k in scores))
    # Graph support may add episodes. Only directly cited decisions count in the swipe learner.
    _require(all(r.get("event_sha256") is None or _hash(r["event_sha256"]) for r in records))
    events = {r["event_sha256"] for r in records if r.get("event_sha256")}
    _require(type(info["episodes"]) is int and type(info["direct_episodes"]) is int
             and 0 <= info["direct_episodes"] <= min(len(events), info["episodes"]))


# Capture once, before the worker begins processing. A subsequent source edit
# on disk cannot silently relabel the running process.
def _implementation():
    tools = [Path(__file__).with_name(name + ".py") for name in
             ("run_sol_analysis","direct_claims","music_catalogue","music_works","music_dictionary","music_affiliations",
              "sol_wire","sol_workload","incremental_sol",
              "prepare_internal_recall","personality_reply","swipe_receipts","source_files",
              "personality_worker","publish_personality_result","internal_testers","refresh_personality_deck",
              "private_storage","incremental_ocr","standalone_photo_packets","source_verification","photo_verification","export_internal_recall",
              "claim_review","memory_lists","card_delivery","live_card_policy","ontology_deck","card_learning",
              "topic_taxonomy","topic_metadata","conditional_questions","concise_questions",
              "concise_profile","role_questions")]
    package = Path(sq.__file__).parent
    semantic = [Path(mod.__file__) for mod in (sq, sol_contract, sol_recall)]
    semantic += [package/name for name in (
        "question_concepts.py", "public_names.py", "sol_pipeline.py", "sol_evidence.py", "sol_screen.py",
        "term_policy.py", "term_policy.json", "observation_rows.py", "sol_standalone.py", "sol_local.py", "sol_personal.py", "sol_calendar_context.py", "sol_ical.py",
        "calendar_semantics.py", "export_adapter.py", "normalize.py", "source_policy.py",
        "model_v0/intake.py", "model_v0/scoring.py",
        "model_v0/release.py")]
    semantic.append(WEIGHTS_FILE)
    # Offline studies and evaluation reports cannot change a live card.
    semantic.extend(package/"v1"/(name+".py") for name in (
        "__init__", "cards", "catalogue", "claim_merging", "claims", "composition",
        "diagnosticity", "extraction", "links", "memory_terms", "pseudoalignment", "scoring", "store", "subjects"))
    # Both the graph and the underlying action weights use a scoring.py.
    # Preserve package-relative names so neither can mask changes in the other.
    files = {"tools/"+p.name: p for p in tools}
    for resource in ("personality-reply-boundary", "memory-sections"):
        name = f"Written/Resources/{resource}.json"
        files[name] = Path(__file__).resolve().parents[1] / name
    files["docs/WRITTEN-ONTOLOGY.md"] = Path(__file__).resolve().parents[1]/"docs"/"WRITTEN-ONTOLOGY.md"
    files.update({p.relative_to(package.parent).as_posix(): p for p in semantic})
    return digest({name:sha256(p.read_bytes()).hexdigest() for name,p in files.items()})


IMPLEMENTATION = _implementation()


def record(row):
    # Panel-local aliases such as P0001 can describe very different images
    # in other panels. Resolve by the entire verified record, including OCR
    # and image digest, rather than by ordinal or by source name alone.
    token = digest(row)
    _require(row["id"] and row["source"])
    return dict(id="E"+token, local_id=row["id"], source=row["source"],
                stable_id=row.get("stable_id"), sha256=token,
                event_sha256=digest(row["event"]) if row.get("event") else None)


def _binding(binding, index, ids):
    _require(ids and len(set(ids)) == len(ids) and set(ids) <= index.keys())
    records = [record(index[i]) for i in ids]
    _require([r["local_id"] for r in records] == ids)
    return dict(candidate=binding["candidate"], claim_id=binding["claim_id"],
                evidence_ids=[r["id"] for r in records], records=records)


def _trace(question, links, **metadata):
    records, bindings = {}, []
    for link in links:
        for row in link["records"]:
            records[row["id"]] = row
        bindings.append({k:v for k,v in link.items() if k != "records"})
    _require(records and question["id"] == question_id(question["question"]))
    return dict(question_id=question["id"], intent=question["intent"],
                wording_sha256=sha256(question["question"].encode()).hexdigest(),
                skip_if_yes=question.get("skip_if_yes", []), bindings=bindings,
                evidence_ids=list(records), records=list(records.values()), **metadata)


def final_traces(raw, prediction_sha256, deck, *, stage):
    """Use the exact selected subset, including mergers, rewrites and exclusions."""
    _require(stage in ("sealed","refresh") and sha256(raw).hexdigest() == prediction_sha256
             and deck["prediction_sha256"] == prediction_sha256)
    report = json.loads(raw)
    originals = {q["id"]:q for q in report["questions"]}
    index = {r["id"]:r for r in report["evidence"]}
    claims = {c["id"]:set(c["ids"]) for c in report["claims"]}
    _require(len(index)==len(report["evidence"]) and len(originals)==len(report["questions"])
             and len(claims)==len(report["claims"]) and report["model"])
    excluded = set(deck.get("excluded_evidence_ids", []))
    sources = sorted({r["source"] for r in index.values()})
    decision = digest(deck)
    results = {}
    for q in deck["questions"]:
        selected = set(q["evidence_ids"])
        _require(selected and len(selected)==len(q["evidence_ids"]) and
                 selected.isdisjoint(excluded) and q["id"] not in results)
        links = []
        for original in q["originals"]:
            source = originals[original]
            for link in source["bindings"]:
                ids = [i for i in link["evidence_ids"] if i in selected]
                if not ids:
                    continue
                _require(set(ids) <= set(source["evidence_ids"])
                         and set(ids) <= claims[link["claim_id"]])
                links.append(dict(_binding(link, index, ids), original=original))
        trace = _trace(q, links, stage=stage, model=report["model"],
                       inventory_sources=sources,
                       selection=deck.get("version") or "operator-review",
                       implementation=IMPLEMENTATION, deck_sha256=decision,
                       prediction_sha256=prediction_sha256)
        _require({r["local_id"] for r in trace["records"]} == selected)
        results[q["id"]] = trace
    return results


def bind(card, owner, import_id, revision, prediction_sha256):
    """The private database receives these fields, never the iPhone RPC."""
    trace = card["_trace"]
    _require(trace.get("prediction_sha256") == prediction_sha256)
    if "ontology_trace" in card:
        _require("ontology" in trace and trace["ontology"] == card["ontology_trace"])
    raw = dict(trace, schema=SCHEMA, owner=str(owner), import_id=str(import_id),
               revision=revision, prediction_sha256=prediction_sha256,
               dependencies=sorted(card.get("sources", [])),
               concept_key=card_key(card))
    receipt = dict(raw, receipt=digest(raw))
    verify(receipt, owner, import_id, card["id"], card["question"])
    _require(card.get("skip_if_yes", []) == receipt["skip_if_yes"])
    policy = receipt.get("policy", {})
    _require(policy.keys() <= {"policy_version","category","artist_type","requires_yes",
                               "requires_any_yes","inherit_ids","auto_verify_ids"})
    return dict(sq.delivery(card), **policy, **({"sources":card["sources"]} if "sources" in card else {}),
                concept_key=raw["concept_key"], provenance=receipt)


def _verify_game(trace, text):
    """A single receipt can verify the prerequisite's identity, never its answer."""
    rule = trace.get("policy", {})
    intent = trace.get("intent")
    if rule.get("category") != "game" and intent != "game_preference":
        _require(not rule or intent != "game_experience")
        return
    _require(rule.get("category") == "game")
    play = game_play_id(text, intent)
    if rule.get("policy_version") == "written-card-policy-v2":
        _require(not trace.get("skip_if_yes") and "requires_any_yes" not in rule
                 and (intent == "game_preference" or "requires_yes" not in rule))
    if intent == "game_preference":
        _require(rule.get("policy_version") == trace.get("selection") == "written-card-policy-v2"
                 and rule.get("requires_yes", play) == play)
        if "ontology" in trace:
            _require(trace["ontology"]["decision"] == (
                "conditional" if "requires_yes" in rule else "ready"))
        return play


def verify(proof, owner, import_id, qid, text):
    """Check identity and every cited row when reading a private history item."""
    raw = dict(proof)
    code = raw.pop("receipt")
    _require(code == digest(raw) and raw["schema"] == SCHEMA and raw["model"]
             and raw["owner"] == str(owner) and raw["import_id"] == str(import_id)
             and raw["question_id"] == qid == question_id(text)
             and raw["wording_sha256"] == sha256(text.encode()).hexdigest()
             and (raw["concept_key"] == card_key(dict(raw, question=text))
                  or "public_name" not in raw and raw["concept_key"] == legacy_key(text))
             and _hash(raw["implementation"]) and _hash(raw["revision"]))
    if raw["stage"] == "preview":
        _require(raw["prediction_sha256"] is None and all(
            b["model"] == raw["model"] and all(_hash(b[k]) for k in
                ("request_sha256","response_sha256","scope_sha256")) for b in raw["bindings"]))
    else:
        _require(raw["stage"] in ("sealed","refresh") and _hash(raw["prediction_sha256"])
                 and _hash(raw["deck_sha256"]))
    records = raw["records"]
    _require(records and all(_hash(r["sha256"]) and r["id"]=="E"+r["sha256"] for r in records)
             and [r["id"] for r in records] == raw["evidence_ids"]
             and len(set(raw["evidence_ids"])) == len(records)
             and all(b["evidence_ids"] for b in raw["bindings"])
             and {i for b in raw["bindings"] for i in b["evidence_ids"]} == set(raw["evidence_ids"]))
    if "ontology" in raw:
        _verify_ontology(raw["ontology"], records)
    _verify_game(raw, text)


def resolve(proof, rows):
    """Return only the exact cited versions, in frozen order. Missing data stays missing."""
    requested = {r["id"]:r for r in proof["records"]}
    result = {}
    for row in rows:
        ref = record(row)
        if requested.get(ref["id"]) == ref:
            result[ref["id"]] = row
    _require(set(result) == set(proof["evidence_ids"]))
    return [result[k] for k in proof["evidence_ids"]]


def _preview_dir(root, import_id, *, create=False):
    from uuid import UUID
    path = Path(root)
    for name in ("swipe-evidence", "staged" if import_id is None else str(UUID(str(import_id)))):
        path = path/name
        if create:
            path.mkdir(mode=0o700, exist_ok=True)
        _require(not path.is_symlink() and path.is_dir() and not path.stat().st_mode & 0o077)
    return path


def load_evidence(root, owner, import_id, qid, text, proof):
    """Resolve a verified private history item in the original owner's worker folder."""
    from prepare_internal_recall import _bytes
    from source_files import HISTORICAL_READERS, job_folder
    root = Path(root)
    _require(json.loads(_bytes(root/"scope.json"))["owner_id"] == str(owner))
    verify(proof, owner, import_id, qid, text)
    if proof["stage"] == "preview":
        # A server-activated template may have been swiped before the worker
        # ever saw this import. Staged rows are immutable and owner-local.
        # Never fall back on a corrupted, unreadable or replaced private row.
        private = root/"swipe-evidence"/str(import_id)
        folder = _preview_dir(root, import_id) if private.exists() or private.is_symlink() else None
        rows = []
        for k in proof["evidence_ids"]:
            path = folder/k if folder else None
            if path is None or not (path.exists() or path.is_symlink()):
                path = _preview_dir(root, None)/k
            data = _bytes(path)
            _require("E"+sha256(data).hexdigest() == k)
            rows.append(json.loads(data))
    else:
        job = dict(import_id=str(import_id), revision=proof["revision"])
        # Look up the exact immutable report identified by this swipe. A current
        # receipt may never use an earlier run, even if its folder is missing.
        from written_ontology.v1.cards import POLICY
        current = ((proof.get("ontology") or {}).get("selection_version") == POLICY
                   and proof.get("implementation") == IMPLEMENTATION)
        for generation in ((False,) if current else (False, *HISTORICAL_READERS, "v8", True)):
            path = job_folder(root,job,historical=generation)/"sealed"/"predictions.json"
            if path.exists() or path.is_symlink():
                raw = _bytes(path)
                if sha256(raw).hexdigest() == proof["prediction_sha256"]:
                    break
        else:
            raise ValueError("Missing or changed signed report")
        report = json.loads(raw)
        _require(report["model"] == proof["model"])
        rows = report["evidence"]
    return resolve(proof, rows)

