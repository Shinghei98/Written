"""Read frozen observations and historical wording for offline comparisons."""
from __future__ import annotations
import run_sol_analysis as sol
from written_ontology import sol_recall as recall
from written_ontology.sol_pipeline import _json
from written_ontology.question_concepts import question_id


def write(path, data):
    path.parent.mkdir(parents=True,mode=0o700,exist_ok=True)
    tmp = path.with_suffix(".writing")
    with tmp.open("w",encoding="utf-8") as f:
        tmp.chmod(0o600)
        f.write(_json(data))
    tmp.replace(path)


def snapshot(folder):
    """Project only observations after verifying the participant-bound inputs."""
    run, sealed = folder/"run", folder/"sealed"
    freeze = recall.load(sealed/"freeze.json")
    proof = recall.load(run/"proof.json")
    digest = recall.sha(sealed/"predictions.json")
    if proof != freeze["inputs"] or digest != freeze["prediction_sha256"]:
        raise ValueError("Changed freeze")
    decisions = recall.load(folder/"reviewed-deck.json")
    if decisions["prediction_sha256"] != digest:
        raise ValueError("Stale exclusions")
    excluded = set(decisions.get("excluded_evidence_ids",[]))
    index = recall.source_index(run)
    observe = recall.load(sealed/"predictions.json")["evidence"]
    scans = {}
    for sheet in (run/"vision").glob("sheet-*.json"):
        for key,row in recall.load(sheet):
            if key in index:
                if key in scans or row["image"] != f"images/{key}.jpg":
                    raise ValueError("Mismatched image observation")
                scans[key] = row
    if (not excluded <= index.keys() or len(observe)!=len(index)
            or {c["id"] for c in observe} != index.keys()):
        raise ValueError("Evidence mismatch")
    for c in observe:
        original = index[c["id"]]
        if original.get("photo"):
            original = dict(original,scan=scans[c["id"]],context=c["context"])
        if original != c:
            raise ValueError("Unverified observation fields")
    return [c for c in observe if c["id"] not in excluded], proof["snapshot"]


def observations(cards):
    rows = sol._rows(cards)
    for row,c in zip(rows,cards,strict=True):
        if c.get("scan"):
            scan = c["scan"]
            meta = {k:v for k,v in scan["metadata"].items()
                    if k in ("created","favourite","pixels","city","region","country","locality")}
            row.extend([meta,scan.get("ocr")])
    return rows


def context_index(cards):
    """Use the same observed text for checking citations as for discovery."""
    index={}
    for card,row in zip(cards,observations(cards),strict=True):
        item={k:card[k] for k in ("id","source","action","date","event","context")}
        if len(row)>6:
            if row[6]:
                item["context"]+=" · Metadata "+_json(row[6])
            if row[7]:
                item["context"]+=" · OCR "+_json(row[7])
        index[item["id"]]=item
    return index


def eligible_view(data,excluded):
    """A cited exclusion invalidates the finding, including mixed-source bindings."""
    excluded=set(excluded)
    if not excluded<=set(e["id"] for e in data["evidence"]):
        raise ValueError("unknown exclusion")
    clean=[e for e in data["evidence"] if e["id"] not in excluded]
    claims=[c for c in data["claims"] if not excluded.intersection(c["ids"])]
    eligible={c["id"] for c in claims}
    questions=[q for q in data["questions"] if set(q["claim_ids"])<=eligible
               and not excluded.intersection(q["evidence_ids"])]
    return dict(evidence=clean,claims=claims,questions=questions)


def baseline(folder,delivered):
    """After locking the new report, restore actual preview and final wording.

    Earlier question text is authorized for comparison only. The input may
    be a prior export with swipes. Select wording and identity exclusively.
    """
    old=recall.load(folder/"sealed"/"predictions.json")
    reviewed=recall.load(folder/"reviewed-deck.json")
    excluded=set(reviewed.get("excluded_evidence_ids",[]))
    if excluded:
        old=eligible_view(old,excluded)
    questions=reviewed["questions"]
    if delivered is not None:
        by_key={q["id"]:q for q in old["questions"]+questions}
        questions=[]
        for item in recall.load(delivered):
            if item.get("deck","Current")!="Current":
                continue
            key=item["question_id"]
            if key!=question_id(item["question"]):
                raise ValueError("Different delivery inventory")
            if key in by_key:
                questions.append(dict(by_key[key],question=item["question"]))
            else:
                # A delivered preview can retire before the seal. Preserve
                # the exact exported wording without inventing its citations.
                questions.append(dict(id=key,question=item["question"],intent="preview",
                    evidence_ids=[],reason="Earlier preview. Original evidence links unavailable in the final inventory."))
    if any(set(q["evidence_ids"]) & excluded for q in questions):
        raise ValueError("Excluded binding")
    return dict(claims=old["claims"],questions=questions)
