"""Read sealed topic and role decks without running a reader or loading answers."""
from __future__ import annotations

from collections import Counter
from pathlib import Path
import re

import concise_profile as cp
import concise_questions as cq
import conditional_questions as delivery
import role_questions as rq
import topic_taxonomy as tx
from card_learning import check_game_parents, valid_intent
from written_ontology.question_concepts import concept_key, game_play_id, question_id
from written_ontology.sol_recall import load, sha


def _sources(rows):
    # The entire inventory influenced selection, including rows without cards.
    sources = set()
    for row in rows:
        items = row.get("sources")
        if not isinstance(items, list) or not items:
            sources.add("unknown")
            continue
        known = {s for s in items if isinstance(s, str) and re.fullmatch(r"[a-z][a-z0-9_-]*", s)}
        sources.update(known)
        count = row.get("source_count", 0)
        if len(known) != len(items) or type(count) is not int or not 0 <= count <= len(known):
            sources.add("unknown")
    return sorted(sources or {"unknown"})


def project(deck: dict, rows: list, version: str, fingerprint: str) -> dict:
    """Reduce an already verified deck or synthetic fixture to answerable units."""
    claims = {c["id"]: c for c in deck["claims"]}
    if len(claims) != len(deck["claims"]):
        raise ValueError("Duplicate claim ID")
    delivery.visible_questions(deck["questions"], {})  # Validate even unopened branches.
    cards = []
    for q in deck["questions"]:
        text, category = q["question"], q["category"]
        key, = q["claim_ids"]
        claim = claims.get(key)
        if (not claim or claim["category"] != category or category not in cq.FORMS
                or not claim["ids"] or claim["ids"] != q["evidence_ids"]
                or q["id"] != question_id(text)
                or not valid_intent(category, q["intent"], q)):
            raise ValueError("Unbound question or citations")
        family, ratings, events = category, dict.fromkeys(tx.DIMENSIONS, "unknown"), None
        if category == "topic":
            family = claim["family"]
            ratings = dict(claim.get("dimensions", ratings))
            events = claim.get("counts", {}).get("events")
            if (family not in tx.FAMILIES or set(ratings) != set(tx.DIMENSIONS)
                    or any(v not in tx.LEVELS for v in ratings.values())
                    or events is not None and (type(events) is not int or events < 0)):
                raise ValueError("Invalid topic features")
        card = dict(id=q["id"], concept=concept_key(text), category=category, intent=q["intent"],
                    family=family, dimensions=ratings, events=events,
                    evidence=cp.digest([q["claim_ids"], q["evidence_ids"], text]))
        if category == "game":
            play = game_play_id(text, q["intent"])
            if q["intent"] == "game_preference":
                # Keep the exact possible parent ID after removing free text.
                card["play_id"] = play
        if "requires_yes" in q:
            card["requires_yes"] = q["requires_yes"]
        if "requires_any_yes" in q:
            card["requires_any_yes"] = list(q["requires_any_yes"])
        cards.append(card)
    check_game_parents(cards)
    return dict(version=version, fingerprint=fingerprint, sources=_sources(rows), cards=cards)


def _roles(dest, seal, rows, fingerprint, metadata_digest, topics):
    # Check the sealed manifest and reconstruct the bindings from saved decisions.
    modules = (rq, rq.rp, cp, cq, delivery, rq.topics, tx, tx.tm)
    code = {Path(m.__file__).name: sha(Path(m.__file__)) for m in modules}
    design = dict(version=rq.VERSION, profile_version=rq.rp.VERSION, model=rq.MODEL,
                  topic_metadata=metadata_digest, profile=cp.digest(rows), input=fingerprint, code=code)
    artifacts = seal["artifacts"]
    required = {"design.json", "assessments.json", "aliases.json", "profile.json",
                "choices.json", "new.json"}
    if (seal["input"] != fingerprint or seal["claims"] != design["profile"]
            or not required <= artifacts.keys() or seal["output"] != artifacts["new.json"]
            or any(Path(name).name != name or sha(dest/name) != digest
                   for name, digest in artifacts.items())
            or load(dest/"design.json") != design):
        raise ValueError("Changed role run, code or inventory")

    # Rebuild from sealed decisions only. No selection, generation or cache writes.
    pool = rq.rp.admitted(load(dest/"assessments.json"))
    roles = rq.rp.project(rows, pool, load(dest/"aliases.json"))
    profile = rq.rp.with_topics(roles, topics["claims"])
    choices = load(dest/"choices.json")
    by_rank = {d["id"]: d for d in choices}
    if len(by_rank) != len(choices) or profile != load(dest/"profile.json"):
        raise ValueError("Inconsistent role decisions")
    # Only unshared city and cuisine details can be inherited after a Yes.
    owners = Counter(n for c in profile for n in c["primary"] + c["detail"])
    eligible = [dict(c, detail=[n for n in c["detail"] if owners[n] == 1])
                if c["category"] in ("city", "cuisine") else c for c in profile]
    questions = tx.gate_topics(profile, cq.assemble(eligible, by_rank, rows, titles=True))
    rq.topics.validate_deck(profile, questions)
    deck = dict(model=rq.MODEL, claims=profile, questions=questions)
    if (deck != load(dest/"new.json") or seal["profile"] != len(profile)
            or seal["questions"] != len(questions)
            or seal["opening"] != len(delivery.visible_questions(questions, {}))):
        raise ValueError("Role deck does not match sealed choices and evidence")
    return deck


def _read(frozen, dest, snapshot):
    rows, fingerprint = cp.frozen(frozen)
    seal = load(dest/"freeze.json")
    if "version" in seal and seal["version"] != tx.VERSION:
        raise ValueError("Unsupported deck version")
    folder = dest if "version" in seal else dest/"topics"
    topic_seal = seal if folder == dest else load(folder/"freeze.json")
    artifacts = topic_seal["artifacts"]
    if (not {"new.json", "decisions.json", "design.json"} <= artifacts.keys()
            or any(Path(name).name != name for name in artifacts)):
        raise ValueError("Invalid topic manifest")
    topics = tx.locked(frozen, folder, snapshot)
    meta = tx.tm.metadata(rows, fingerprint, snapshot)
    if snapshot is not None and any(
            set(row.get("sources", [])) != {r[2] for r in meta[row["rank"]]} for row in rows):
        raise ValueError("Source provenance differs from cited observations")
    for c in topics["claims"]:
        if c["counts"] != tx.tm.summary(c["primary"] + c["detail"], meta):
            raise ValueError("Topic counts differ from cited observations")
    if folder == dest:
        deck, version = topics, tx.VERSION
    else:
        deck = _roles(dest, seal, rows, fingerprint, topic_seal["metadata"], topics)
        version = rq.VERSION
    # Even uncited records influenced the search and choice of topics.
    if snapshot is not None:
        inventory, _ = tx.cr.snapshot(snapshot)
        if cp.digest(inventory) != fingerprint:
            raise ValueError("Inventory changed during review")
        rows = rows + [dict(sources=[c.get("source")]) for c in inventory]
    return dict(project(deck, rows, version, fingerprint), model=deck["model"],
                seal=cp.digest([seal, topic_seal]))


def read_deck(frozen: Path, dest: Path, snapshot: Path | None = None) -> dict:
    """Verify original ranked rows, topic decisions and any enclosing role deck."""
    try:
        return _read(frozen, dest, snapshot)
    except (KeyError, IndexError, TypeError, AttributeError, FileNotFoundError):
        raise ValueError("Incomplete or malformed sealed deck") from None
