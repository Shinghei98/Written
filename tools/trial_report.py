"""Read one isolated trial. No inference, scoring, feedback updates or training."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import UUID

from phone_trial_gate import FIRST_DECK_MINIMUM
from sol_workload import phone_key, prediction_tag


def coverage(events):
    """One disposition per observation. A later successful citation survives a failed sibling."""
    inventories, status, seen = {}, defaultdict(dict), defaultdict(set)
    claims, rejected = {}, Counter()
    priority = ("failed", "missing", "unresolved", "literal", "observed", "uncited", "cited")
    final = snapshot = None
    published, staged, reads, tasks, global_result = set(), set(), {}, {}, {}
    for e in events:
        if e["step"] == "reader_start":
            tasks[e["reader"]] = e["task"]
        elif e["step"] == "inventory":
            if not e.get("prewarm", False):
                final = e
            for source in e["cards_by_source"]:
                inventories[source] = e
                for tag in e.get("literal", {}).get(source, ()):
                    status[source][tag] = "literal"
        elif e["step"] == "reused_visual":
            for tag, first in e["rows"].items():
                status["photos"][tag] = status["photos"][first]
        elif e["step"] == "request_ready":
            reads[e["reader"]] = e.get("packet",e["request"])
        elif e["step"] == "coverage":
            for source, groups in e["rows"].items():
                for state, tags in groups.items():
                    if tasks.get(e["reader"])=="fusion":
                        global_result.update(dict.fromkeys(tags, state))
                        continue
                    for tag in tags:
                        seen[source].add(tag)
                        if tag not in status[source] or priority.index(state) > priority.index(status[source][tag]):
                            status[source][tag] = state
            claims.update(e["claims"])
            # One rejected finding in a mixed packet is not one rejection per source.
            for reason, count in e["rejected"].items():
                key = (reads.get(e["reader"], e["reader"]), reason)
                rejected[key] = max(rejected[key], count)
        elif e["step"] == "selection" and "routes" in e:
            if not snapshot or snapshot["stage"] != "sealed" or e["stage"] == "sealed":
                snapshot = e
        elif e["step"] in ("publication_committed", "seal_committed"):
            published.update(e["questions"])
        elif e["step"] == "staged":
            staged.update(e["questions"])

    table, lineage, sources, by_claim = {}, {}, {}, defaultdict(set)
    for source in sorted(set(inventories) | set(seen)):
        inventory = final or inventories.get(source, {})
        prepared = set(inventory.get("prepared", {}).get(source, ()))
        ids = prepared if inventory else seen[source]
        counts = Counter()
        for tag in ids:
            extraction = status[source].get(tag, "unaccounted")
            value = global_result.get(tag, "pending" if extraction in ("observed","literal") else extraction)
            if extraction in ("failed","missing") and value != "cited":
                value = extraction
            counts[value] += 1
            sources[tag] = source
            lineage[tag] = dict(source=source, extraction=extraction, investigation=value)
        table[source] = dict(records=inventory.get("records_by_source", {}).get(source),
                             projected=inventory.get("cards_by_source", {}).get(source),
                             screening=inventory.get("screened", {}).get(source),
                             prepared=len(ids) if inventory else None,
                             investigation=counts, extraction=Counter(lineage[t]["extraction"] for t in ids),
                             global_inputs=sum(t in global_result for t in ids),
                             outside_snapshot=len(seen[source]-ids),
                             claims=0, pooled=0, terms=0, cards=0)
    for key, ids in claims.items():
        by_claim[key] = {sources[i] for i in ids if i in sources}
        for source in by_claim[key]:
            table[source]["claims"] += 1
    snapshot = snapshot or {}
    rows, routes = snapshot.get("propositions", {}), snapshot.get("routes", {})
    terms = defaultdict(set)
    for row in rows.values():
        contributors = set().union(*(by_claim[k] for k in row["claims"]))
        row["sources"] = sorted(contributors)
        for source in contributors:
            table[source]["pooled"] += 1
            terms[source].add(row["term"])
            table[source]["cards"] += int(bool(row["card"]))
            table[source]["terms"] = len(terms[source])
    errors = Counter()
    for (_, reason), n in rejected.items():
        errors[reason] += n
    cards = {r["card"] for r in rows.values() if r["card"]}
    return dict(stage=snapshot.get("stage"), final_inventory=bool(final), sources=table,
                projected_duplicates=final and final["projected_duplicate_count"],
                uploaded_photos=final and final["uploaded"],
                rejected_findings=errors, observations=len(lineage), uncaptured=sum(
                    v["extraction"]=="unaccounted" for v in lineage.values()),
                claim_count=len(claims), routed=Counter(routes.values()),
                outside_selection=len(claims.keys()-routes.keys()), missing_links=len(routes.keys()-claims.keys()),
                pooled_propositions=len(rows), multi_claim_pools=sum(len(r["claims"])>1 for r in rows.values()),
                cross_source_pools=sum(len(r["sources"])>1 for r in rows.values()),
                distinct_terms=len({r["term"] for r in rows.values()}),
                relationships=Counter(r["relation"] for r in rows.values()),
                duplicate_questions=snapshot.get("duplicate_questions"), selected=len(cards),
                staged=len(staged), worker_published=len(published), selected_unpublished=len(cards-published),
                trail=dict(observations=lineage, claims=claims, routes=routes, propositions=rows))


def _duration(spans):
    """Length of the union, not a sum of overlapping jobs."""
    end, total = float("-inf"), 0
    for a,b in sorted(spans):
        total += max(0, b-max(a,end))
        end = max(end,b)
    return round(total, 2)


def timing(events):
    phases = defaultdict(list)
    starts, requests, calls, tasks, totals = {}, {}, Counter(), {}, Counter()
    counts = Counter(e["step"] for e in events)
    cache, by_task, downloads, publishes = Counter(), defaultdict(Counter), Counter(), []
    pairs = {
        "cli_exit":("cli_launch","all_models"),
        "slot_acquired":("slot_wait","slot_wait"),
        "request_lock_acquired":("request_ready","request_lock_wait"),
        "source_lock_acquired":("source_lock_wait","source_lock_wait"),
        "response_validated":("wire_expanded","response_validation"),
        "response_parsed":("cli_exit","response_parse"),
        "wire_expanded":("response_parsed","response_expand"),
        "verify_done":("verify_start","verification"),
        "source_check_done":("source_check_start","source_check"),
        "reader_done":("reader_start","reader"), "reader_failed":("reader_start","reader"),
        "export_done":("export_start","export"), "ocr_done":("ocr_start","OCR"),
        "source_started":("source_queued","source_queue"), "group_verified":("sources_grouped","group_check"),
        "history_checked":("publication_start","history"), "write_returned":("write_start","database_write"),
        "publication_committed":("publication_start","preview_publication"),
        "seal_committed":("seal_start","sealed_publication"), "staged":("publication_start","staging"),
        "job_prepared":("job_started","final_preparation"), "job_analyzed":("job_prepared","final_analysis"),
        "job_completed":("job_analyzed","final_publication")}
    playable = None
    outstanding, retries, checks = Counter(), 0, Counter()
    for e in events:
        step, t = e["step"], e["ms"]
        reader = e.get("reader")
        scope = reader or e.get("source")
        if step in pairs:
            start, name = pairs[step]
            a = starts.get((start, scope))
            if a is not None:
                phases[name].append((a,t))
                if step=="cli_exit":
                    phases["Sol" if tasks[reader]=="fusion" else "observation_model"].append((a,t))
        starts[step,scope] = t
        if step == "reader_start":
            tasks[reader] = e["task"]
            if e.get("queued_ms") is not None:
                phases["reader_queue"].append((e["queued_ms"],t))
        elif step == "request_ready":
            requests[reader] = e.get("packet",e["request"])
        elif step == "cli_launch":
            calls[requests.get(reader,reader)] += 1
            retries += int(outstanding[reader]>0)
            outstanding[reader] += 1
            by_task[tasks[reader]]["calls"] += 1
        elif step == "turn.completed":
            for key in ("input_tokens","cached_input_tokens","output_tokens","reasoning_output_tokens"):
                if key in e:
                    totals[key] += e[key]
                    by_task[tasks[reader]][key] += e[key]
        elif step == "cache_checked":
            cache[e["cache"]] += 1
        elif step == "history_checked":
            checks["reused" if e["reused"] else "refreshed"] += 1
        elif step == "publication_start":
            playable = None
        elif step == "write_returned":
            playable = e["playable"]
        elif step == "publication_committed" and playable is not None and playable >= 0:
            publishes.append(dict(ms=t, selected=e["cards"], playable=playable))
        elif step == "selection":
            phases["selection"].append((e["start"],t))
            for phase in ("pool","ontology"):
                if phase+"_done" in e:
                    phases[phase].append((e[phase+"_start"], e[phase+"_done"]))
        elif step in ("download","guard_query","guard_reused"):
            phases[step].append((e["start"],t))
            if step == "download":
                downloads[e["item"]] += 1
    first = min([events[0]["ms"]] + [a for spans in phases.values() for a,_ in spans])
    def elapsed(step):
        return next((round(e["ms"]-first,2) for e in events if e["step"]==step), None)
    for p in publishes:
        p["since_first_event_ms"] = round(p.pop("ms")-first,2)
    def ready(n):
        return next((p["since_first_event_ms"] for p in publishes if p["playable"]>=n),None)
    return dict(worker_elapsed_ms=round(events[-1]["ms"]-first,2), final_job_start_ms=elapsed("job_started"),
                final_job_done_ms=elapsed("job_completed"), final_deck_published_ms=elapsed("seal_committed"),
                preview_batches=publishes,
                first_worker_playable_ms=ready(1), first_30_worker_playable_ms=ready(FIRST_DECK_MINIMUM),
                staged_batches=counts["staged"],
                phases_ms={k:dict(wall=_duration(v), work=round(sum(b-a for a,b in v),2), operations=len(v))
                           for k,v in phases.items()},
                sol_calls=by_task.get("fusion", {}).get("calls", 0), model_calls=sum(calls.values()),
                observation_calls=sum(by_task[k]["calls"] for k in ("vision","observe") if k in by_task),
                retries=retries, history_checks=checks,
                request_repeats=sum(n-1 for n in calls.values())-retries,
                uncovered_wall_ms=round(events[-1]["ms"]-first-_duration(
                    span for spans in phases.values() for span in spans),2),
                failed_transports=counts["transport_failed"], invalid_envelopes=counts["response_rejected"],
                reader_failures=counts["reader_failed"], cache=cache, by_task=dict(by_task), tokens=totals,
                repeated_downloads=sum(n-1 for n in downloads.values()),
                selections=counts["selection"], unchanged_skipped=counts["unchanged_selection"],
                write_attempts=counts["write_start"]+counts["seal_start"],
                published_batches=counts["publication_committed"]+counts["seal_committed"],
                full_resends=sum(e.get("playable")==-1 for e in events),
                guard_queries=counts["guard_query"], guard_reused=counts["guard_reused"])


# The phone gets card_id, a rotating token. Never join by question text, array offset
# or concept alone. Replay an accepted answer only against its original proof.
_RECEIPTS = """
with answers as (
  select * from private.personality_effective_responses_with_strength(%(owner)s)
  where import_id=%(batch)s and origin='live' and original_answered_at is not null
), cards as (
  select * from private.personality_questions where user_id=%(owner)s and import_id=%(batch)s
)
select q.card_id,coalesce(h.question_id,q.question_id),coalesce(h.question,q.question),
       case when h.question_id is null then q.provenance else h.provenance end,
       h.response,h.answered_at,h.recency,h.hidden,h.edited,h.favourite
  from cards q full join answers h on q.question_id=h.question_id
    and q.provenance->>'receipt'=h.provenance->>'receipt'
"""
_EDITS = """select operation,count(*) from private.personality_claim_edits
            where user_id=%(owner)s and original_import_id=%(batch)s group by operation"""


def ledger(db, owner, batch, grant=None, manifest=None, *, run):
    """Read actual receipt state once at report time. Never infer a training label from exposure."""
    import swipe_feedback as feedback
    import swipe_receipts as receipts
    params = dict(owner=owner,batch=batch)
    saved, answers, reasons, fitted, versions = {}, Counter(), Counter(), Counter(), set()
    for token, qid, text, trace, answer, stamp, recency, hidden, edited, favourite in db.execute(_RECEIPTS,params):
        entry = dict(question=phone_key(batch,qid), saved=bool(answer))
        key = phone_key(batch,token) if token else "retired-"+entry["question"]
        saved[key] = entry
        try:
            receipts.verify(trace,owner,batch,qid,text)
        except (ValueError,KeyError,TypeError,AttributeError):
            entry["status"] = "invalid_receipt"
            if answer:
                reasons["invalid_receipt"] += 1
            continue
        info = trace.get("ontology",{})
        if info:
            entry["prediction"] = prediction_tag(run,trace["stage"],qid,info)
        versions.add((trace["model"], trace["implementation"],info.get("selection_version"),
                      info.get("weights_sha256")))
        entry.update(stage=trace["stage"], intent=trace["intent"],
                     direct_episodes=info.get("direct_episodes"), support=info.get("support"),
                     sources=sorted({r["source"] for r in trace["records"]}))
        if not answer:
            continue
        status = ("hidden" if hidden else "superseded" if recency != 1 else
                  feedback.training_status(trace,grant))
        entry.update(status=status, edited=edited, favourite=favourite)
        reasons[status] += 1
        if not hidden and recency == 1:
            answers[answer] += 1
        if manifest and status == "eligible":
            receipt = trace["receipt"]
            match = feedback.answer_version(receipt,stamp,favourite) == manifest["answer_versions"].get(receipt)
            entry["fitted"] = [t for t,ids in manifest["targets"].items() if match and receipt in ids]
            fitted.update(entry["fitted"])
    return dict(receipts=saved, saved=sum(r["saved"] for r in saved.values()), effective_answers=answers,
                effective_favourites=sum(1 for r in saved.values() if r.get("favourite") is True),
                training_status=reasons, fitted=fitted if manifest else None,
                offline_candidate=manifest and manifest["sha256"], versions=[dict(
                    model=m,implementation=i,policy=p,weights=w) for m,i,p,w in sorted(versions,key=str)],
                edit_operations=dict(db.execute(_EDITS,params)))


def phone_report(rows, batch, server):
    if not rows:
        return None, None
    if (rows[0]["event"]!="paste" or sum(row["event"]=="paste" for row in rows)!=1
            or {row["run"] for row in rows if "run" in row}!={batch}
            or any(row.get("card") and row.get("run")!=batch for row in rows)):
        raise ValueError("Wrong phone trace for this import")
    def first(event):
        return next((r["seconds"] for r in rows if r["event"]==event),None)
    connected, visible = first("connected"), first("visible")
    trail, counts, emptied = defaultdict(dict), Counter(), []
    for row in rows:
        name = row["event"]
        if "card" in row:
            item = trail[row["card"]]
            item.setdefault(name,row["seconds"])
            if "rank" in row:
                item["rank"] = row["rank"]
        if name=="swipe" and row.get("remaining")==0:
            emptied.append(row["seconds"])
    for key,item in trail.items():
        for event in ("visible","swipe","ack","refused"):
            counts[event] += int(event in item)
        if "visible" in item and "swipe" not in item:
            counts["seen_unanswered"] += 1
        if "swipe" in item and "ack" not in item and "refused" not in item:
            counts["unacknowledged"] += 1
        if server is not None:
            receipt = server["receipts"].get(key)
            if receipt:
                item["question"] = receipt["question"]
            if "swipe" in item and (not receipt or not receipt["saved"]):
                counts["swipe_without_receipt"] += 1
    first30 = next((r["seconds"] for r in rows if r["event"] in ("deck","final")
                    and len(set(r["ids"]))>=FIRST_DECK_MINIMUM), None)
    swipes = [r["seconds"] for r in rows if r["event"]=="swipe"]
    gaps = [b-a for a,b in zip(swipes,swipes[1:])]
    return dict(counts=counts, exposures=trail), dict(paste_to_connection_s=connected,
        paste_to_first_visible_s=visible, paste_to_30_received_s=first30,
        received_to_visible_s=round(visible-first30,3) if None not in (visible,first30) else None,
        connection_to_visible_s=round(visible-connected,3) if None not in (visible,connected) else None,
        swipes=len(swipes), minimum_remaining=min((r["remaining"] for r in rows if r["event"]=="swipe"),default=None),
        maximum_swipe_interval_s=round(max(gaps),3) if gaps else None,
        empty_after_swipe_s=emptied, final_received_s=first("final"))


def reports(events, phone=(), server=None):
    if not events or len({r["run"] for r in events})!=1:
        raise ValueError("Select one isolated worker run")
    events = sorted(events,key=lambda r:r["ms"])
    batches = {r["batch"] for r in events if r.get("batch")}
    if len(batches)>1:
        raise ValueError("Multiple imports in one trace. Use a fresh trial cache.")
    batch = next(iter(batches),None)
    device, times = phone_report(phone,batch,server)
    evidence = coverage(events)
    cost = timing(events)
    cost["phone"] = times
    warnings = []
    if server is not None:
        predictions = {r["prediction"]:r for e in events for r in e.get("propositions",{}).values()
                       if r.get("prediction")}
        final = {r["prediction"] for r in evidence["trail"]["propositions"].values() if r["card"]}
        earlier = {}
        for r in server["receipts"].values():
            key = r.get("prediction")
            if key not in predictions:
                continue
            r["card"] = predictions[key]["card"]
            if key not in final:
                earlier[key] = predictions[key]
        evidence["trail"]["earlier_predictions"] = earlier
        if any("card" not in r for r in server["receipts"].values() if r["saved"]):
            warnings.append("unmatched_predictions")
    if not evidence["final_inventory"] or cost["final_job_done_ms"] is None or evidence["stage"]!="sealed":
        warnings.append("incomplete_job")
    if evidence["uncaptured"] or evidence["missing_links"]:
        warnings.append("unaccounted_observations_or_missing_claim_links")
    if any(e.get("incomplete") for e in events):
        warnings.append("partial_selection_trace")
    if cost["reader_failures"]:
        warnings.append("failed_reader_attempts")
    if cost["request_repeats"]:
        warnings.append("repeated_model_request")
    if evidence["selected_unpublished"]:
        warnings.append("selected_without_worker_publication")
    if not phone:
        warnings.append("device_not_measured")
    if server is None:
        warnings.append("feedback_not_checked")
    elif len(server["versions"])>1:
        warnings.append("multiple_versions")
    if device and device["counts"]["swipe_without_receipt"]:
        warnings.append("unmatched_swipes")
    job = next((e for e in events if e["step"]=="job_started"), {})
    common = dict(run=batch or events[0]["run"], worker=events[0]["run"], warnings=warnings,
                  versions={k:job.get(k) for k in ("implementation","reader_version","policy")})
    return dict(coverage=dict(common,**evidence), learning=dict(common,device=device,server=server),
                timing=dict(common,**cost))


def study_files(folder, owner):
    if folder is None:
        return None,None
    import swipe_feedback as feedback
    grants = [g for g in feedback.load(folder/("roster"+feedback.SUFFIX)).values()
              if g["owner"]==str(owner)]
    if len(grants)>1:
        raise ValueError("One participant has multiple grants")
    path = folder/("testflight-manifest"+feedback.SUFFIX)
    manifest = None
    if path.exists():
        manifest = feedback.load(path)
        candidate = feedback.load(folder/("testflight-candidate"+feedback.SUFFIX))
        digest = candidate.pop("sha256")
        content = {k:manifest[k] for k in ("answer_versions","targets")}
        if (digest!=feedback.learning.digest(candidate) or manifest["sha256"]!=digest
                or candidate["manifest_sha256"]!=feedback.learning.digest(content)
                or manifest["version"]!=candidate["version"]):
            raise ValueError("Offline fit manifest differs from the saved candidate")
    return next(iter(grants),None),manifest


def reconcile(root, batch_tag, study, run):
    from personality_worker import database
    scope = json.loads((root/"scope.json").read_bytes())
    owner = UUID(scope["owner_id"])
    grant,manifest = study_files(study,owner)
    with database(scope["project"]) as db:
        db.execute("set transaction isolation level repeatable read, read only")
        row = db.execute("""
            select import_id,exists(select 1 from private.collaborators where user_id=%s)
              from private.personality_jobs where user_id=%s and private.profile_test_eligible(user_id)
        """,(owner,owner)).fetchone()
        if not row or phone_key(row[0])!=batch_tag:
            raise ValueError("Trace does not match the current authorized job")
        return ledger(db,owner,row[0],grant if row[1] else None,manifest,run=run)


def _read(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError("Expected a regular file")
    return [json.loads(line) for line in path.read_bytes().splitlines() if line.strip()]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cache",type=Path,help="isolated worker cache containing sol-workload.jsonl")
    parser.add_argument("--phone",type=Path,help="written-phone-timing.jsonl from the same trial")
    parser.add_argument("--server",action="store_true",help="reconcile accepted receipts in a read-only transaction")
    parser.add_argument("--study",type=Path,help="operator-approved study folder for eligibility and fit accounting")
    args = parser.parse_args()
    if args.study and not args.server:
        parser.error("--study requires --server")
    try:
        cache = args.cache
        if cache.is_symlink() or cache.stat().st_mode & 0o077:
            raise ValueError("Use a private cache")
        events = _read(cache/"sol-workload.jsonl")
        phone = _read(args.phone) if args.phone else ()
        server = None
        if args.server:
            batch, = {r["batch"] for r in events if r.get("batch")}
            run, = {r["run"] for r in events}
            server = reconcile(cache.resolve().parent,batch,args.study,run)
        output = reports(events,phone,server)
        for name,report in output.items():
            with NamedTemporaryFile("w",dir=cache,delete=False) as temp:
                json.dump(report,temp,ensure_ascii=False,allow_nan=False,indent=2)
            Path(temp.name).replace(cache/("trial-"+name+".json"))
    except Exception as exc:
        parser.exit(1, "Could not reconcile trial ("+type(exc).__name__+"). Check private inputs and run scope.\n")
    summary = {k:{name:v for name,v in report.items() if name not in
               ("trail","server","device","preview_batches")} for k,report in output.items()}
    if server is not None:
        summary["learning"]["server"] = {k:v for k,v in server.items() if k!="receipts"}
    if phone:
        summary["learning"]["device"] = output["learning"]["device"]["counts"]
    print(json.dumps(summary,indent=2))


if __name__=="__main__":
    main()

