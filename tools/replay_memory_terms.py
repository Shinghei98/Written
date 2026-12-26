"""Replay two checked, saved Memories publications into a private term review.

From the project root, set PYTHONPATH=semantic/src and pass the original run
directory, the appended publication directory, and a new private output directory.
"""
import argparse
from collections import defaultdict
from hashlib import sha256
from itertools import combinations
import json
import os
import re
from pathlib import Path

import claim_review
from prepare_internal_recall import _bytes
from publish_personality_result import verified_proof
from written_ontology import public_names, sol_recall
from written_ontology.v1 import memory_terms
from written_ontology.question_concepts import question_id


def read(path):
    return json.loads(_bytes(path))


def require(condition, message):
    if not condition:
        raise ValueError(message)


def snapshot(folder, owner, key):
    proof = verified_proof(folder / "run", owner, key)
    raw = _bytes(folder / "sealed/predictions.json")
    digest = sha256(raw).hexdigest()
    freeze = read(folder / "sealed/freeze.json")
    require((digest, proof) == (freeze["prediction_sha256"], freeze["inputs"]), "Mismatched saved report")
    report = json.loads(raw)
    sol_recall.require_direct_report(report)
    return digest, proof, report


def unique(rows, key):
    indexed = {r[key]: r for r in rows}
    require(len(indexed) == len(rows), f"Ambiguous {key}")
    return indexed


def evidence_ids(row):
    return [e["id"] for e in row["evidence"]]


def check_cards(review, old):
    questions = unique(review["questions"], "id")
    selected = unique([row for row in review["ontology"]["rows"]
                       if row.get("selected") and row.get("question_id")], "question_id")
    require(selected.keys() == questions.keys(), "Mismatched saved card inventory")
    claims = unique(old["claims"], "id")
    for qid, q in questions.items():
        cited = {i for ref in q["claim_ids"] for i in claims[ref]["ids"]}
        trace = q["ontology_trace"]
        require(qid == question_id(q["question"]) and q["evidence_ids"] and set(q["evidence_ids"]) <= cited
                and trace.get("selected") is True and selected[qid]["claim_ids"] == q["claim_ids"]
                and all(selected[qid].get(k) == v for k, v in trace.items()), "Changed saved card trace")


def review_sections(folder, facets):
    """Recover the later saved section review, keeping its roles separate from term identity."""
    path = folder / "ranked-memories-by-section.md"
    if not path.exists():
        return {c["id"]: c["memory_lists"] for c in facets}, "ranked-memory-list-review.json"
    # This format has display labels rather than claim IDs. Require a unique
    # exact published proposition, never use these names as evidence of identity.
    lookup = defaultdict(list)
    for c in facets:
        lookup[c["label"], c["kind"], c.get("term_action", "")].append(c["id"])
    sections = defaultdict(list)
    title = None
    for line in _bytes(path).decode().partition("## Evidence index")[0].splitlines():
        if line.startswith("## "):
            title = line[3:].split(" · ")[0]
            if title in {"Works", "Franchises"}:
                title = claim_review.memory_lists.SECTIONS["works"]
        elif re.match(r"^\| [0-9]+ \|", line):
            fields = [s.strip() for s in line.strip("|").split("|")]
            relation, _, action = fields[2].partition(" · ")
            candidates = lookup[fields[1].replace(r"\*", "*"), relation, action]
            require(title and len(candidates) == 1, "Ambiguous archived section row")
            sections[candidates[0]].append(title)
    require(sections.keys() == {c["id"] for c in facets}, "Incomplete archived section review")
    return sections, path.name


def replay(original, refresh):
    owner = read(original.parent / "scope.json")["owner_id"]
    key = original.parent / "owner.key"
    deck, proof, old = snapshot(original, owner, key)
    extra, new_proof, new = snapshot(refresh, owner, key)
    require(deck != extra and proof == new_proof and old["evidence"] == new["evidence"],
            "Different owner, import or evidence ledger")
    review = read(original / "reviewed-deck.json")
    check_cards(review, old)
    published = read(refresh / "final-publication.json")
    ranked = read(refresh / "ranked-memory-list-review.json")
    require(ranked["schema"] == "written-memories-private-list-review-v1" and
            {r["report_sha256"] for r in ranked["sources"]} == {deck, extra}, "Wrong ranked review")
    ranked_ids = unique(ranked["claims"], "claim_id")
    excluded = review["excluded_evidence_ids"]
    originals, _, _ = claim_review.inventory(old, deck, excluded, review=review)
    original_rows = unique(originals, "id")
    eligible = [c for c in old["claims"] if review["outcomes"].get(c["id"]) in ("ask", "infer", "internal")]
    protected_ids = claim_review._correction_ids(eligible, review)
    added = unique(published["added"], "claim_id")
    require(set(original_rows).isdisjoint(added) and original_rows.keys() | added.keys() == ranked_ids.keys()
            and set(published["removed"]).isdisjoint(ranked_ids), "Different final claim population")
    require((len(originals), len(ranked_ids), len(review["questions"])) ==
            (published["before_count"], published["after_count"], published["saved_card_count"]),
            "Different saved publication counts")
    reports = {deck: old, extra: new}
    sealed_counts = {label: dict(claims=len(data["claims"]),
                                 terms=len(memory_terms.report_index(data["claims"], data["eligibility"])))
                     for label, data in (("Original investigation", old), ("Memories refresh", new))}
    sealed = {d: unique(r["claims"], "id") for d, r in reports.items()}
    correction_ids = {r["source_claim_id"]: r["claim_id"] for r in ranked["claims"] if r["report_sha256"] == extra}
    projected, _ = claim_review.project(dict(new, claims=[c for c in new["claims"] if c["id"] in correction_ids]),
                                        extra, excluded, correction_ids=correction_ids)
    added_rows = unique(projected, "id")
    require(added_rows.keys() == added.keys(), "Mismatched appended claims")
    for cid, archived in added.items():
        require(archived["memory_report_sha256"] == extra and
                all(archived[k] == added_rows[cid][k] for k in
                    ("kind", "label", "reason", "confidence", "receipt", "evidence")), "Changed appended claim")
    rows = {**original_rows, **added_rows}
    facets, typed_inputs, eligibility, names = [], [], {}, {}
    local_ids = unique(old["evidence"], "id")
    for r in ranked["claims"]:
        cid, digest, ref = r["claim_id"], r["report_sha256"], r["source_claim_id"]
        source = sealed[digest][ref]
        stored = rows[cid]
        require(digest == (deck if cid in original_rows else extra) and r["receipt"] == stored["receipt"],
                "Wrong claim receipt")
        decision, = reports[digest]["eligibility"][source["draft_key"]]["decisions"]
        if digest == deck:
            require(claim_review.projected_id(source, decision, protected_ids) == cid, "Wrong archived claim origin")
        # Verify this *particular* sealed claim supplies the displayed citations.
        cited = [claim_review.receipts.record(local_ids[i])["id"] for i in source["ids"]]
        require(cited == evidence_ids(stored), "Saved source claim citations differ from published claim")
        tag = source.get("ontology") or {}
        if stored.get("term_id"):
            # Sealed claim IDs repeat across reports. Use the checked published
            # ID to resolve names across the exact combined publication.
            typed_inputs.append(dict(source, id=cid, draft_key=cid))
            eligibility[cid] = dict(decisions=[decision])
            names[cid] = public_names.pair(stored["term_label"])
        facets.append(dict(id=cid, claim_id=cid, receipt=r["receipt"], report_sha256=digest,
                           source_claim_id=ref, label=stored["label"], kind=stored["kind"],
                           evidence_ids=cited, confidence=stored["confidence"], rationale=stored["reason"],
                           memory_lists=r["memory_lists"], evidence_score=r["evidence_score"],
                           source_term=tag.get("term"), source_type=tag.get("type"), parent=tag.get("parent"),
                           basis=tag.get("basis")))

    inventory = memory_terms.TermInventory(typed_inputs, eligibility, names=names)
    for facet in facets:
        facet.update(inventory.coordinates(facet))

    # Freeze values before grouping so an in-place change cannot pass the audit.
    before = json.dumps(unique(facets, "claim_id"), sort_keys=True)
    terms = memory_terms.entries(facets)
    after = unique([c for t in terms for c in t["claims"]], "claim_id")
    require(json.dumps(after, sort_keys=True) == before, "Grouping changed a published claim")
    sections, section_source = review_sections(refresh, facets)
    by_list = defaultdict(list)
    for t in terms:
        t["list_memberships"] = sorted({s for c in t["claims"] for s in sections[c["id"]]})
        for section in t["list_memberships"]:
            by_list[section].append(sum(section in sections[c["id"]] for c in t["claims"]))
    parents = []
    for t in terms:
        if not t["term_id"]:
            continue
        for name in sorted({c["parent"] for c in t["claims"] if c["parent"]}):
            matches = [p for p in terms if p["term_id"] and any(public_names.key(c["source_term"] or "") == public_names.key(name)
                                               for c in p["claims"])]
            if len(matches) == 1:
                parent, = matches
                require(parent is not t, "Grouping collapsed a cited broader category")
                parents.append(dict(child=t["term_id"], parent=parent["term_id"]))
    return dict(schema="written-private-memory-term-replay-v1", owner=owner, import_id=proof["chatgpt_import_id"],
                deck_digest=deck, refresh_digest=extra, sealed_counts=sealed_counts,
                claims_before=len(facets), terms_after=len(terms),
                saved_cards=published["saved_card_count"], saved_swipes=published["swipes"],
                sources=ranked["sources"], section_source=section_source, sections={s: dict(claims=sum(n), terms=len(n)) for s, n in by_list.items()},
                parents=parents, terms=[t for t in terms if t["term_id"]],
                ungrouped=[t for t in terms if not t["term_id"]])


def markdown(result):
    terms = result["terms"] + result["ungrouped"]
    facets = [c for t in terms for c in t["claims"]]
    by_id = {t["term_id"]: t for t in terms if t["term_id"]}
    links = [i for c in facets for i in c["evidence_ids"]]
    merged = [t for t in terms if len(t["claims"]) > 1]
    out = ["# Private Memories term replay", "",
           f"{len(facets)} published claims → **{len(terms)} term entries**. "
           f"**{len(merged)}** {'entry combines' if len(merged) == 1 else 'entries combine'} multiple claims. "
           f"All {len(facets)} claim IDs and receipts, {len(links)} claim-to-evidence links, "
           f"and {len(set(links))} distinct evidence IDs survive grouping.", "",
           *[f"- {label} before publication: {n['claims']} sealed claims across {n['terms']} terms."
             for label, n in result["sealed_counts"].items()], "",
           f"The saved publication records {result['saved_cards']} cards and {result['saved_swipes']} swipes. "
           f"All {result['saved_cards']} question IDs, source-claim links, citations and selected ontology traces verify. "
           "Both sealed reports verify against the same signed owner and import proof. Individual swipe answers and current database state "
           "are outside this snapshot.", "", "## Duplicate entries", ""]
    for t in merged:
        out += [f"### {t['term_label']}", "", f"Term ID `{t['term_id']}`", ""]
        for c in t["claims"]:
            action = " · " + c["term_action"] if c.get("term_action") else ""
            out += [f"- **{c['kind']}{action}** ({c['confidence']}). {c['rationale']}  ",
                    f"  Saved claim `{c['claim_id']}` · sealed `{c['source_claim_id']}` · receipt `{c['receipt']}`  ",
                    "  Evidence " + ", ".join(f"`{i}`" for i in c["evidence_ids"])]
        out += [""]
    if not merged:
        out += ["No published claims share a term.", ""]
    multiple = [t for t in terms if len(t["list_memberships"]) > 1]
    if multiple:
        out += ["## One heading across multiple lists", ""]
        for t in multiple:
            out.append(f"- {t['term_label']} · {', '.join(t['list_memberships'])}. "
                       f"One heading retains all {len(t['claims'])} underlying claim(s).")
        out.append("")
    out += ["## Broader terms kept separate", "",
            "These pairs each have two published entries and an explicit broader category in the sealed ontology.", ""]
    for edge in result["parents"]:
        out.append(f"- {by_id[edge['child']]['term_label']} → {by_id[edge['parent']]['term_label']}")
    # Evidence overlap can explain why names look related. It never changes grouping.
    works = [t for t in terms if any(c["source_type"] == "work" for c in t["claims"])]
    overlap = []
    for a, b in combinations(works, 2):
        refs_a, refs_b = ({i for c in t["claims"] for i in c["evidence_ids"]} for t in (a, b))
        if refs_a & refs_b:
            overlap.append(f"- {a['term_label']} / {b['term_label']} · {len(refs_a & refs_b)} shared evidence IDs")
    if overlap:
        out += ["", "## Distinct work terms citing the same evidence", "", *overlap]
    out += ["", "## Per-list counts", "", "| List | Claims | Terms |", "|---|---:|---:|"]
    for section, counts in sorted(result["sections"].items()):
        out += [f"| {section} | {counts['claims']} | {counts['terms']} |"]
    out += ["", f"List assignments come from `{result['section_source']}`. Works and franchises share one section.",
            "A term can belong to several lists. Global term counts count it once.",
            "The accompanying JSON contains every term with its original claim and evidence IDs.", ""]
    return "\n".join(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("original", "refresh", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    result = replay(args.original, args.refresh)
    os.umask(0o077)
    args.output.mkdir(mode=0o700)
    (args.output / "terms.json").write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (args.output / "review.md").write_text(markdown(result), encoding="utf-8")
    print(f"{result['claims_before']} published claims → {result['terms_after']} terms; wrote private replay.")


if __name__ == "__main__":
    main()
