"""Offline, traceable Sol replay. No reference or baseline claims are read before sealing."""
from __future__ import annotations

from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import shutil

from .sol_contract import DISCOVERY_POLICY, validate_claims
from .observation_rows import has_photo_facts
from .sol_pipeline import MODEL, NOVA_MODEL, _json, _sha
from .sol_standalone import document, load, ranking

# Only earlier standalone exports have text partitions. They cannot issue cards.
TEXT = {
    "music": ("tracks", "albums"),
    "video": ("video",),
    "older": ("archive_video",),
    "schedule": ("calendar", "archive_activity"),
    "other": ("purchases", "other", "motion", "photoindex"),
}
SHEET_SIZE = 25
KEYS = ("kind","confidence","label","reason","ids")
DIRECT = DISCOVERY_POLICY
INTERNAL_SCHEMA = "written-internal-recall-v1"
OBSERVATION_MODELS = (NOVA_MODEL,) if MODEL == NOVA_MODEL else ("gpt-6-luna", "gpt-5.6-luna")


def photo_number(key):
    """Photo and sheet numbers have a minimum width, never a maximum width."""
    number = int(key[1:])
    if number < 1 or key != f"P{number:04d}":
        raise ValueError("Invalid photo identifier")
    return number


def sheet_number(path):
    stem = Path(path).stem
    number = int(stem.removeprefix("sheet-"))
    if number < 1 or stem != f"sheet-{number:02d}":
        raise ValueError("Invalid photo sheet")
    return number


def _check_inventory(cards, proof):
    """Only the new, single-participant export has a variable photo inventory."""
    if "cards_by_source" in proof:
        counts = Counter(c["source"] for c in cards)
        sources = set(proof["sources"])
        if set(counts) - sources or proof["cards_by_source"] != {s: counts[s] for s in sources}:
            raise ValueError("Source coverage does not match the evidence inventory")
    images = {c["id"]: c for c in cards if c.get("photo")}
    n = len(images)
    if "image_review" in proof:
        review = proof["image_review"]
        if review["uploaded"] != n or any(type(c.get("ocr_scanned")) is not bool for c in images.values()) or (
                review["ocr_scanned"] != sum(c["ocr_scanned"] for c in images.values())):
            raise ValueError("Image coverage does not match the evidence inventory")
    if (any(f"P{i:04d}" not in images for i in range(1, n + 1))
            or any(c["source"] != "photos" for c in images.values())
            or any(not c["id"].startswith("T") for c in cards if not c.get("photo"))):
        raise ValueError("Invalid participant photo inventory")
    inputs = proof["inputs"]
    current = proof.get("review_mode") == DIRECT
    if current and any("event" not in card for card in cards):
        raise ValueError("Missing observation grouping")
    expected = set() if current else {f"text/{part}.txt" for parts in TEXT.values() for part in parts}
    expected.update(f"vision/sheet-{i:02d}.{ext}"
                    for i in range(1, (n + SHEET_SIZE - 1) // SHEET_SIZE + 1) for ext in (("json",) if current else ("jpg", "json")))
    for k, card in images.items():
        path = f"vision/images/{k}.jpg"
        if inputs.get(path) != card["image_sha256"]:
            raise ValueError("Image does not match its evidence card")
        expected.add(path)
    if set(inputs) != expected:
        raise ValueError("Unexpected or missing participant packet")

def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()

def family(source):
    if source.endswith("_calendar"):
        return "calendar"
    if source in {"photos","profile_photos"}:
        return "photos"
    if source in {"music_library","apple_music"}:
        return "music"
    return source

def assess(raw,pack):
    return validate_claims(raw, list(pack.values()))


def screening(root, index):
    """Bind dispositions to the unfiltered evidence and each photo's metadata."""
    from .sol_screen import screen, music_mirrors
    details = scans(root, index, allow_aliases=False)
    plan = screen(index, details)
    mirrors = music_mirrors(index, set(plan.aliases) | set(plan.skipped))
    return dict(version=1, aliases=plan.aliases, skipped=plan.skipped, mirrors=mirrors,
                received=len(index), retained=len(index)-len(plan.aliases)-len(plan.skipped)-len(mirrors))

def _omitted(proof):
    plan = proof.get("screening", {})
    return set(plan.get("aliases", {})) | set(plan.get("skipped", {})) | set(plan.get("mirrors", {}))

def raw_context(card):
    return card.get("original_context", card["context"])

def source_index(root):
    return _source_index(root, load(root/"proof.json"))


def _source_index(root, proof):
    if sha(root/"evidence.json")!=proof["cards"]:
        raise ValueError("Changed evidence")
    cards=load(root/"evidence.json")
    validate_claims([],cards)
    if proof.get("schema") == INTERNAL_SCHEMA:
        _check_inventory(cards,proof)
    for p,digest in proof["inputs"].items():
        if sha(root/p)!=digest:
            raise ValueError("Changed packet "+p)
    if any(c["source"]=="user" or (c.get("photo") and c["context"]) for c in cards):
        raise ValueError("Prior answer or previous caption present")
    index = {c["id"]:c for c in cards}
    if "screening" in proof:
        if proof.get("schema") != INTERNAL_SCHEMA or proof["screening"] != screening(root,index):
            raise ValueError("Changed evidence screening")
        for copy, retained in proof["screening"]["mirrors"].items():
            # One Apple library membership. Preserve each original and the
            # provider-specific fields, including play counts and composers.
            card, other = index[retained], index[copy]
            card["mirror"] = other
            card["original_context"] = card["context"]
            present = set(card["context"].split(" · "))
            extras = [piece for piece in other["context"].split(" · ") if piece not in present]
            if other["date"] and other["date"] != card["date"]:
                extras.append("Apple Music date=" + other["date"])
            card["context"] += " · Also listed in Apple Music (same library entry)"
            if extras:
                card["context"] += " · " + " · ".join(extras)
        for ignored in _omitted(proof):
            del index[ignored]
    return index

def put_dir(folder):
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)


def scans(root, index, *, allow_aliases=True):
    """Include the authorized OCR and metadata for every retained image."""
    found = {}
    for path in sorted((root/"vision").glob("sheet-*.json"), key=sheet_number):
        sheet = sheet_number(path)
        for key, details in load(path):
            if key not in index:
                if allow_aliases:
                    continue
                raise ValueError("Unlisted photo metadata")
            if (key in found or not index[key].get("photo")
                    or 1 + (photo_number(key)-1)//SHEET_SIZE != sheet
                    or details.get("image") != f"images/{key}.jpg"):
                raise ValueError("Mismatched photo metadata")
            found[key] = details
    if found.keys() != {key for key, card in index.items() if card.get("photo")}:
        raise ValueError("Missing individual image metadata")
    return found


def quoted_observation(card, note):
    """Verify stored excerpts when displaying an older receipt."""
    if note == "unresolved":
        return note
    quotes = [part.strip() for part in note.splitlines() if part.strip()]
    if not quotes or any(q not in card["context"] for q in quotes):
        raise ValueError("unsupported-quotation")
    return "\n".join(dict.fromkeys(quotes))


def observe(index, notes, scans):
    """Rebind the observation ledger to verified originals. No model-derived action or date."""
    required = {k for k, c in index.items() if c.get("photo")}
    if not isinstance(notes, dict) or notes.keys() != required:
        raise ValueError("Incomplete or unexpected observations")
    if scans.keys() != required:
        raise ValueError("Mismatched photo metadata")
    observed = index.copy()
    for key, note in notes.items():
        if "failures" in note:
            if (set(note) != {"observation", "request", "model", "failures"}
                    or note["observation"] != "unresolved" or note["model"] not in OBSERVATION_MODELS
                    or not isinstance(note["request"], str) or not re.fullmatch("[0-9a-f]{64}", note["request"])
                    or not isinstance(note["failures"], list) or len(note["failures"]) != 2
                    or not all(isinstance(x, str) and x for x in note["failures"])):
                raise ValueError("Invalid failed photo receipt")
        else:
            _check_investigation(note)
        if (("failures" not in note and set(note) != {"observation", "request", "response", "model"})
                or note["model"] not in OBSERVATION_MODELS
                or not isinstance(note["observation"], str) or not note["observation"].strip()):
            raise ValueError("Invalid observation")
        card = index[key]
        receipt = {k: v for k, v in note.items() if k != "observation"}
        value = note["observation"]
        observed[key] = dict(card, context=value, scan=scans[key], extraction=receipt)
    return observed


def save_observations(root, index, notes, scans):
    observed = observe(index, notes, scans)
    put_dir(root/"fusion")
    document(root/"fusion"/"observations.json", notes)
    return observed


def investigable(observed):
    """A visual abstention does not erase independently recorded OCR or places."""
    return {k: c for k, c in observed.items()
            if not c.get("photo") or c["context"] != "unresolved" or has_photo_facts(c)}


def _check_investigation(receipt):
    if not isinstance(receipt, dict) or any(
        not isinstance(receipt.get(k), str) or not re.fullmatch("[0-9a-f]{64}", receipt[k])
        for k in ("request", "response")
    ):
        raise ValueError("Missing global investigation")


def _investigated(receipt, idx):
    """Only the one global response can issue findings. No source-lead import."""
    _check_investigation(receipt)
    if set(receipt) != {"request", "response", "claims"}:
        raise ValueError("Invalid global investigation")
    claims = assess(receipt["claims"], investigable(idx))
    return {f"fusion-{n:03}": c for n, c in enumerate(claims, 1)}


def _citations(pool, idx):
    return {k:idx[k] for c in pool.values() for k in c["ids"]}


def stage_review(root, observed, result):
    receipt = dict(result["investigation"], claims=result["claims"])
    pool = _investigated(receipt, observed)
    document(root/"fusion"/"extra.json", receipt)
    path = root/"screen"
    put_dir(path)
    citations = _citations(pool, observed)
    document(path/"candidates.json", pool)
    document(path/"citations.json", citations)
    return pool, citations


def _trail(pool):
    return {k:dict(candidate=k, original=c, verified=c, review="kept", why="", target=k)
            for k,c in pool.items()}


def stats(idx,pool):
    used=set(k for c in pool.values()for k in c["ids"])
    return dict(claims=len(pool),supported=sum(c["confidence"]=="supported" for c in pool.values()),
                tentative=sum(c["confidence"]=="tentative" for c in pool.values()),cited=len(used),
                groups=len({idx[k]["event"]for k in used if idx[k]["event"]}),
                sources=dict(Counter(idx[k]["source"]for k in used)))


_SCREEN_FILES = ("candidates.json", "citations.json",
                 "ontology-v1.json", "eligibility.json")


def require_direct_proof(proof):
    """Old snapshots remain readable but cannot create a new verified result."""
    if (not isinstance(proof,dict) or proof.get("schema") != INTERNAL_SCHEMA or proof.get("model") != MODEL
            or proof.get("prewarm") or proof.get("review_mode") != DIRECT
            or not isinstance(proof.get("screening"), dict)
            or "image_review" not in proof):
        raise ValueError("A current direct evidence run is required")


def _verification_marker(root):
    return dict(mode=DIRECT, inputs=sha(root/"proof.json"), observations=sha(root/"fusion"/"observations.json"),
                investigation=sha(root/"fusion"/"extra.json"),
                files={name:sha(root/"screen"/name) for name in _SCREEN_FILES})


def _direct_screen(root, proof):
    require_direct_proof(proof)
    if (any((root/"text").glob("*")) or any((root/"vision").glob("v[0-9]*.json"))
            or any((root/name).exists() for name in (
            "editor","rescan","coverage","vision/revisit.json","screen/questions.json","screen/edits.json", "fusion/evidence.json"))):
        raise ValueError("A direct run cannot contain legacy edits or questions")


def check_verification(root):
    """A file name alone never authorizes resuming a completed run."""
    proof = load(root/"proof.json")
    _direct_screen(root, proof)
    marker = root/"screen"/"verified.json"
    if not marker.is_file() or load(marker) != _verification_marker(root):
        raise ValueError("Missing or changed card verification")
    return proof, _screen_findings(root)


def _screen_findings(root):
    path = root/"screen"
    pool, cited = load(path/"candidates.json"), load(path/"citations.json")
    return pool, cited, _eligibility(load(path/"eligibility.json"), pool, cited, load(root/"fusion"/"extra.json"))


def _eligibility(entries, canonical, index, investigation):
    """Every claim must have one direct decision tied to its own exact evidence."""
    _check_investigation(investigation)
    if (not isinstance(entries, dict) or not isinstance(canonical,dict)
            or not isinstance(index,dict) or entries.keys() != canonical.keys()):
        raise ValueError("Mismatched eligibility inventory")
    for key, claim in canonical.items():
        entry = entries[key]
        if (not isinstance(entry, dict) or entry.get("origin") != DIRECT
                or not claim.get("ids") or not index.keys() >= set(claim["ids"])
                or entry.get("request_sha256") != investigation["request"]
                or entry.get("response_sha256") != investigation["response"]
                or not isinstance(entry.get("decisions"), list) or len(entry["decisions"]) != 1
                or not isinstance(entry["decisions"][0], dict)
                or not isinstance(entry["decisions"][0].get("readings"),list)
                or not entry["decisions"][0]["readings"]
                or entry.get("decision_sha256") != _sha(_json(entry["decisions"][0]))
                or entry.get("claim_sha256") != _sha(_json({k: claim[k] for k in KEYS}))
                or entry.get("evidence_sha256") != _sha(_json([index[i] for i in claim["ids"]]))
                or any(not isinstance(entry.get(field), str) or not re.fullmatch("[0-9a-f]{64}", entry[field])
                       for field in ("panel", "request_sha256", "response_sha256"))):
            raise ValueError("Invalid claim eligibility binding")
    return entries


def require_direct_report(report):
    """Recheck the exact published claim inventory when consuming a frozen report."""
    if (not isinstance(report,dict) or report.get("review_mode") != DIRECT or report.get("model") != MODEL
            or report.get("questions") != [] or not isinstance(report.get("claims"), list) or not report.get("evidence")):
        raise ValueError("A current direct evidence report is required")
    _check_investigation(report.get("investigation"))
    claims = {c["draft_key"]:c for c in report["claims"]}
    index = {e["id"]:e for e in report["evidence"]}
    if len(claims) != len(report["claims"]) or len(index) != len(report["evidence"]):
        raise ValueError("Ambiguous claim or evidence identity")
    _eligibility(report.get("eligibility"), claims, investigable(index), report["investigation"])
    if "terms" in report:
        from .v1 import memory_terms
        if report["terms"] != memory_terms.report_index(report["claims"], report["eligibility"]):
            raise ValueError("Term index does not match the reviewed claims")


def _ontology_hints(root, index, candidates, trail):
    snapshot = root/"screen"/"ontology-v1.json"
    from .v1 import extraction
    return extraction.replay_bundle(load(snapshot), proof_sha256=sha(root/"proof.json"), model=MODEL,
                                    candidates=candidates, verified=candidates, trail=trail,
                                    permitted_rows=index)


def finish_verification(root):
    """Local completion marker. Recheck the full inventory again when sealing."""
    proof=load(root/"proof.json")
    _direct_screen(root, proof)
    path=root/"screen"
    candidates, index, _ = _screen_findings(root)
    _ontology_hints(root,index,candidates,_trail(candidates))
    document(path/"verified.json",_verification_marker(root))
    return len(candidates)


def seal(root,out):
    """Freeze only verified direct findings. Wording is selected later from this inventory."""
    proof, (saved_pool, saved_citations, eligibility) = check_verification(root)
    marker = root/"screen"/"verified.json"
    original = source_index(root)
    notes = load(root/"fusion"/"observations.json")
    idx = observe(original, notes, scans(root, original))
    receipt = load(root/"fusion"/"extra.json")
    pool = _investigated(receipt, idx)
    if pool != saved_pool or _citations(pool,idx) != saved_citations:
        raise ValueError("Changed direct findings or evidence")
    ranked = ranking(idx,pool,proof["snapshot"])
    trail = _trail(pool)
    hints = _ontology_hints(root,idx,pool,trail)
    for n,row in enumerate(ranked,1):
        key = row["draft_key"]
        if key in hints:
            row["ontology"] = hints[key]
        trail[key].update(stage="fusion",
                          final_id=row["id"], rank=n)
    counts = dict(final=stats(idx,pool),
                  first25=stats(idx,{c["id"]:c for c in ranked[:25]}))
    images = sum(bool(c.get("photo")) for c in idx.values())
    included = len(investigable(idx))
    logs = dict(observations=dict(received=len(idx), deterministic=len(idx)-len(notes),
                                  photos=images, extracted=sum("response" in n for n in notes.values()), unresolved=len(idx)-included),
                fusion=dict(received=included, proposed=len(pool), request_sha256=receipt["request"],
                            response_sha256=receipt["response"], cited=counts["final"]["cited"]))
    info = proof["image_review"]
    plan = proof["screening"]
    repeats = len(plan["aliases"]) + proof["projected_duplicate_count"]
    coverage={
        "Scope":"One participant’s authorized snapshot. Missing source coverage is unknown.",
        "Observations":"One global investigation used source records, visual observations and any submitted AI interpretation.",
        "Support":"Evidence groups count distinct items or events where possible. A claim remains a hypothesis.",
        "Images":(f"{images} distinct image records. Text recognition covered {info['ocr_scanned']} "
                  f"of {info['uploaded']} uploaded records. Nearby places are estimates."
                  if images else "No image files were supplied for review."),
        "Screening":(f"{repeats} duplicate copies set aside. "
                     f"{len(plan['mirrors'])} mirrored Apple library entries combined. "
                     f"{len(plan['skipped'])} empty or administrative records set aside. "
                     f"{plan['retained']} distinct evidence items retained."),
        "Limits":"Subscriptions and likes do not establish viewing frequency. An itinerary alone cannot establish attendance.",
        "Ranking":"Scores describe evidence strength. They do not measure personal importance.",
    }
    if info.get("missing"):
        coverage["Images"] += f" {info['missing']} listed files were unavailable."
    if skipped := len(idx) - logs["fusion"]["received"]:
        coverage["Observations"] += f" {skipped} unresolved records were left uncited."
    report=dict(claims=ranked, coverage=coverage, evidence=list(idx.values()), model=MODEL,
                snapshot=proof["snapshot"], review_mode=DIRECT, questions=[], eligibility=eligibility)
    from .v1 import memory_terms
    report["terms"] = memory_terms.report_index(ranked, eligibility)
    report["investigation"] = dict(request=logs["fusion"]["request_sha256"], response=logs["fusion"]["response_sha256"])
    report["fingerprint"]=_sha(_json(report))
    out.mkdir(mode=0o700,parents=True)
    (out/"photos").mkdir(mode=0o700)
    for key,c in idx.items():
        if not c.get("photo"): continue
        src=root/"vision"/("images" if key.startswith("P") else "")/(key+".jpg")
        if sha(src)!=c["image_sha256"]:
            raise ValueError("Changed frame")
        dst=out/"photos"/src.name
        shutil.copyfile(src,dst)
        dst.chmod(0o400)
    from .sol_report import render
    document(out/"predictions.json",report)
    document(out/"profile.html",render(report))
    document(out/"questions.json",[])
    audit = dict(counts=counts,trace=trail,jobs=logs,
                 verification=dict(mode=DIRECT,proposed=0,queued=0),
                 screening=dict(plan,projected_duplicates=proof["projected_duplicate_count"]))
    document(out/"audit.json",audit)
    document(out/"claim-list.json",[{k:r[k]for k in ("id","label","kind","confidence","reason","sources")} for r in ranked])
    hashes={str(f.relative_to(root)):sha(f) for path in ["screen","fusion"]
            for f in (root/path).glob("*") if f.is_file()}
    # Keep original, byte-identical decisions for deterministic replay. Raw records
    # and images are already included in the sealed evidence inventory.
    responses = [root/"fusion"/"observations.json", root/"fusion"/"extra.json", marker,
                 *(root/"screen"/name for name in _SCREEN_FILES)]
    for response in responses:
        path = out/"responses"/response.relative_to(root)
        put_dir(path.parent)
        shutil.copyfile(response, path)
        path.chmod(0o400)
    panels={"screen":["fusion"] if pool else []}
    freeze=dict(prediction_sha256=sha(out/"predictions.json"),
        claim_list_sha256=sha(out/"claim-list.json"),
        panels=panels,responses={str(p.relative_to(root)):sha(p) for p in responses},
        audit_sha256=sha(out/"audit.json"),model=MODEL,claim_count=len(pool),evidence_count=len(idx),
        inputs=proof,intermediate_hashes=hashes)
    freeze.update(questions_sha256=sha(out/"questions.json"), question_count=0)
    document(out/"freeze.json",freeze)
    return counts
