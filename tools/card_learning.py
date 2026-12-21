"""Offline learning from explicit, receipt-bound Written card reviews."""
from __future__ import annotations

from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
import math
from pathlib import Path
import re

import conditional_questions as delivery
import topic_pairs
from concise_questions import FORMS
from topic_taxonomy import DIMENSIONS, FAMILIES, LEVELS
from written_ontology.sol_evidence import SOURCES
from written_ontology.source_policy import SOURCE_LAYOUT

RECEIPT_SCHEMA = "card-learning-v1"
VERSION = "card-learning-v2"
LIVE_POLICIES = ("written-card-policy-v1", "written-card-policy-v2")
PREFERENCES = {"person_preference", "activity_preference", "concept_preference", "game_preference"}
EXPERIENCES = {intent for _, intent in FORMS.values()} - PREFERENCES
# Positive inventory only. A source available for private recall does not
# automatically enter a training corpus (0041 and backup_distillations).
RESTRICTED = {"youtube", "spotify", "google_calendar"}
CORPUS = (set(SOURCES) | set(SOURCE_LAYOUT)) - RESTRICTED
TARGETS = ("non_neutral", "interest", "experience")


def valid_intent(category, intent, policy):
    return (category in FORMS and (
        intent == FORMS[category][1]
        or category == "activity" and intent == "activity_preference" and bool(policy.get("requires_yes"))
        or category == "game" and intent == "game_preference"))


def check_game_parents(cards):
    """Offline decks have the whole graph. Live receipts are already accepted taps."""
    games = {c["id"] for c in cards if c["category"] == "game" and c["intent"] == "game_experience"}
    for c in cards:
        if c["category"] == "game" and c["intent"] == "game_preference":
            play = c.get("play_id", "")
            if (not re.fullmatch(r"Q[0-9a-f]{24}", play)
                    or c.get("requires_yes") != (play if play in games else None)):
                raise ValueError("Incorrect game prerequisite")


def digest(data):
    encoded = json.dumps(data, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(encoded.encode()).hexdigest()


def freeze(deck, participant, import_id, *, synthetic=False, split="development"):
    """Bind a private deck to one participant and one specific delivery, before review."""
    if not all(isinstance(v, str) and v.strip() for v in (participant, import_id)):
        raise ValueError("Missing participant or import")
    if split not in ("development", "evaluation"):
        raise ValueError("Missing participant split")
    run = dict(deck=deck, participant=participant, import_id=import_id, split=split,
               corpus="fixture" if synthetic else "collaborator", schema=RECEIPT_SCHEMA)
    return dict(run, receipt=digest(run))


def permit_status(permit, sources):
    """Check the entire selection inventory against one trusted study input."""
    if not permit or permit.get("purpose") != "training":
        return "missing_grant"
    approved = set(permit.get("sources", ()))
    if (approved | set(sources)) & RESTRICTED:
        return "restricted_source"
    if not sources or not set(sources) <= approved <= CORPUS:
        return "unapproved_inventory"
    return "eligible"


def allowed(run, grant, *, synthetic=False):
    """Grant comes from the study operator, never from a card or a client."""
    if not grant:
        return False
    if synthetic:
        return run["corpus"] == "fixture"
    if (run["corpus"] != "collaborator" or grant.get("collaborator") is not True
            or grant.get("card_training") is not True):
        return False
    # The entire upstream inventory can affect selection. Require the
    # authorized input fingerprint and source inventory, even for one card.
    deck = run["deck"]
    permit = grant.get("inputs", {}).get(deck["fingerprint"], {})
    if "preview_revision" in permit:
        # A separately granted early receipt never authorizes the later deck.
        if (deck.get("preview_revision") != permit["preview_revision"]
                or len(deck["cards"]) != 1 or deck["cards"][0]["evidence"] != deck["fingerprint"]):
            return False
    return permit_status(permit, deck["sources"]) == "eligible"


def _check(run):
    expected = freeze(run["deck"], run["participant"], run["import_id"],
                      synthetic=run["corpus"] == "fixture", split=run["split"])
    if run != expected:
        raise ValueError("Changed card receipt")
    cards = run["deck"]["cards"]
    delivery.visible_questions(cards, {})
    if len({c["concept"] for c in cards}) != len(cards):
        raise ValueError("Repeated concept")
    check_game_parents(cards)
    for c in cards:
        # Keep pre-policy receipts as unknown. A newer live receipt can carry
        # a verified family and ratings without a replay of the user's deck.
        live = c["category"] == "testflight"
        topic_pairs.level(c)
        rated = live and c.get("policy_version") in LIVE_POLICIES
        if live and (run["deck"]["version"] != "written-swipe-v1"
                     or c["intent"] not in PREFERENCES | EXPERIENCES
                     or not rated and set(c["dimensions"].values()) != {"unknown"}):
            raise ValueError("Invalid TestFlight features")
        if (live and c["intent"] == "game_preference"
                and (c.get("policy_version") != "written-card-policy-v2" or c["family"] != "game")):
            raise ValueError("Unverified game preference")
        families = FORMS if rated else FAMILIES if c["category"] == "topic" else (c["category"],)
        if (not re.fullmatch(r"Q[0-9a-f]{24}", c["id"])
                or not re.fullmatch(r"C[0-9a-f]{32}", c["concept"])
                or not re.fullmatch(r"[0-9a-f]{64}", c["evidence"])
                or c["family"] not in families
                or not live and not valid_intent(c["category"], c["intent"], c)
                or set(c["dimensions"]) != set(DIMENSIONS)
                or not set(c["dimensions"].values()) <= set(LEVELS)
                or "strength" in c and c["strength"] not in ("weak", "moderate", "strong")
                or c["events"] is not None and (type(c["events"]) is not int or c["events"] < 0)):
            raise ValueError("Invalid learning features")


def collect(runs, swipes, roster, *, synthetic=False, split="development"):
    """Rebuild from current authorized history. Omitted grants withdraw entire people."""
    accepted, index, audit, owners = {}, {}, Counter(), {}
    for run in runs:
        person = run["participant"]
        grant = roster.get(person, {})
        if not allowed(run, grant, synthetic=synthetic):
            continue
        if owners.setdefault(run["deck"]["fingerprint"], person) != person:
            raise ValueError("Same evidence inventory assigned to multiple participants")
        if grant.get("split") != run["split"]:
            raise ValueError("Participant split changed after delivery")
        if grant.get("split") != split:
            continue
        _check(run)
        key = run["receipt"]
        if key not in accepted:
            accepted[key] = run
            for card in run["deck"]["cards"]:
                index[key, card["id"]] = card
    audit["eligible_cards"] = len(index)
    batches = defaultdict(list)
    for s in swipes:
        if roster.get(s["participant"], {}).get("split") != split:
            continue
        run = accepted.get(s.get("receipt"))
        card = index.get((s.get("receipt"), s.get("question_id")))
        if (not card or s["participant"] != run["participant"]
                or s.get("import_id") != run["import_id"]
                or s.get("concept_key", card["concept"]) != card["concept"]):
            audit["unbound_or_ineligible"] += 1
            continue
        if (s.get("origin") not in {"live", "edit"}
                or s.get("response") not in {"yes", "no", "neutral", "withdraw"}):
            audit["no_explicit_response"] += 1
            continue
        when = datetime.fromisoformat(s["answered_at"])
        if when.tzinfo is None:
            raise ValueError("An accepted swipe needs a timestamp with time zone")
        batches[when.astimezone(timezone.utc)].append((s["receipt"], card["id"], s["response"]))

    # Replay in event time. A later Yes cannot make an earlier hidden swipe valid.
    # Previous explicit answers count only for the same person's exact proposition.
    latest = {}
    def reachable(receipt, card):
        person = accepted[receipt]["participant"]
        parents = card.get("requires_any_yes") or (
            [card["requires_yes"]] if card.get("requires_yes") else [])
        for qid in parents:
            parent = index[receipt, qid]
            vote = latest.get((person, parent["concept"]))
            if vote and vote["response"] == "yes" and reachable(receipt, parent):
                return True
        return not parents

    for stamp in sorted(batches):
        changes = defaultdict(set)
        for receipt, qid, response in batches[stamp]:
            card = index[receipt, qid]
            if response != "withdraw" and not reachable(receipt, card):
                audit["closed_followup"] += 1
                continue
            key = (accepted[receipt]["participant"], card["concept"])
            changes[key].add((receipt, qid, response))
        for key, updates in changes.items():
            if len(updates) != 1 or next(iter(updates))[2] == "withdraw":
                latest.pop(key, None)
                audit["conflict_or_withdrawal"] += 1
                continue
            receipt, qid, response = updates.pop()
            latest[key] = dict(participant=key[0], card=index[receipt, qid],
                               receipt=receipt, response=response)
    audit["retries_or_superseded"] = sum(map(len,batches.values())) - len(latest) - (
        audit["closed_followup"] + audit["conflict_or_withdrawal"])
    labels = []
    for _, item in sorted(latest.items()):
        if reachable(item["receipt"], item["card"]):
            labels.append(item)
            audit[item["response"]] += 1
        else:
            audit["closed_followup"] += 1
    coverage = dict(audit)
    if outcomes := topic_pairs.outcomes(labels):
        coverage["topic_pairs"] = outcomes
    return labels, coverage


def features(card, shared=()):
    """A repeated concept may inform question usefulness, never someone's taste."""
    keys = ["bias", "family/" + card["family"], "intent/" + card["intent"]]
    if card["concept"] in shared:
        keys.append("concept/" + card["concept"])
    if card.get("requires_yes") or card.get("requires_any_yes"):
        keys.append("followup")
    for dim in DIMENSIONS:
        keys.append(dim + "/" + card["dimensions"][dim])
    events = card["events"]
    keys.append("events/" + ("unknown" if not events else "one" if events == 1 else "several"))
    if "topic_pair" in card:
        first = card["topic_pair"]["first"] == topic_pairs.level(card)
        keys.append("assigned/" + ("first" if first else "second"))
        if events:
            keys.append("event_scale/" + str(events.bit_length() - 1))
        if card.get("reported"):
            keys.append("action/reported")
    if "source_families" in card:
        keys.append("sources/" + ("multiple" if card["source_families"] > 1 else "single"))
    if "strength" in card:
        keys.append("strength/" + card["strength"])
    return keys


def truth_task(card):
    if card["intent"] in PREFERENCES:
        return "interest"
    if card["intent"] in EXPERIENCES:
        return "experience"
    raise ValueError("Unknown feedback intent")


def target(label, task):
    if task == "non_neutral":
        return int(label["response"] != "neutral")
    if task == truth_task(label["card"]) and label["response"] in ("yes", "no"):
        return int(label["response"] == "yes")
    return None


def predict(head, card):
    score = sum(head["weights"].get(key, 0) for key in features(card, head["shared"]))
    return 1 / (1 + math.exp(-score))


def _examples(labels, task):
    data = [(x, y) for x in labels if (y := target(x, task)) is not None]
    counts = Counter(x["participant"] for x, y in data)
    # Total influence is one per participant for each task, even for long decks.
    return [(x, y, 1 / counts[x["participant"]]) for x, y in data], len(counts)


def fit_head(labels, task, *, fitted=None):
    data, people = _examples(labels, task)
    # Remain uninformative across accounts with a single contributor.
    weights, shared = {}, {}
    if people >= 2:
        if task == "non_neutral":
            # One vote per person/concept after revisions. Preserve disagreement.
            votes = defaultdict(Counter)
            for item, y, w in data:
                votes[item["card"]["concept"]][item["response"]] += 1
            shared = {k:dict(v) for k,v in votes.items() if v.total() >= 3}
        people_per_feature = defaultdict(set)
        for item, y, w in data:
            for k in features(item["card"], shared):
                people_per_feature[k].add(item["participant"])
        rows = [([k for k in features(item["card"], shared) if len(people_per_feature[k]) >= 2],
                 y, w) for item, y, w in data]
        # Batch gradient descent on person-weighted logistic loss + ||w||²/2.
        # The Hessian norm is bounded by 1 + sum(weight * ||x||² / 4).
        step = 1 / (1 + sum(w * len(keys) / 4 for keys, y, w in rows))
        for _ in range(150):
            grad = Counter(weights)
            for keys, y, weight in rows:
                logit = sum(weights.get(k, 0) for k in keys)
                error = weight * (1 / (1 + math.exp(-logit)) - y)
                for k in keys:
                    grad[k] += error
            weights = {k: weights.get(k, 0) - step * g for k, g in grad.items()}
    if fitted is not None:
        fitted[task] = sorted(x["card"]["evidence"] for x, _, _ in data) if weights else []
    baseline = (1 + sum(y*w for _, y, w in data)) / (2 + people) if people >= 2 else 0.5
    return dict(people=people, labels=len(data), fitted_labels=len(data) if weights else 0,
                baseline=baseline, weights=weights, shared=shared)


def train(labels, *, manifest=None):
    design = {name:sha256(Path(__file__).with_name(name).read_bytes()).hexdigest()
              for name in ("card_learning.py", "card_learning_deck.py", "learn_cards.py",
                           "swipe_feedback.py","swipe_receipts.py","topic_pairs.py")}
    fitted = {} if manifest is not None else None
    model = dict(version=VERSION, code=design, input=digest(labels),
                 heads={task:fit_head(labels, task, fitted=fitted) for task in TARGETS})
    if manifest is not None:
        # Every fitted truth label also fits non-neutral. A lone participant
        # changes their own answers but never receives shared training credit.
        manifest.update(targets=fitted,
                        answer_versions={k:manifest["answer_versions"][k] for k in fitted["non_neutral"]})
        model["manifest_sha256"] = digest(manifest)
    if any("topic_pair" in row["card"] for row in labels):
        # A partial response is still a label at its own level. Never use
        # the other answer as a feature or count an inherited confirmation.
        model["topic_levels"] = {}
        for level in topic_pairs.LEVELS:
            subset = [x for x in labels if topic_pairs.level(x["card"]) == level]
            model["topic_levels"][level] = {task:fit_head(subset, task) for task in TARGETS}
    return dict(model, sha256=digest(model))


def _adjust_counts(prior, positive, total):
    """Four prior observations keep sparse feedback from dominating."""
    return (4 * prior + positive) / (4 + total)


def _adjust(prior, local):
    return _adjust_counts(prior, sum(local), len(local))


def scope_prior(counts):
    """A non-card updates validity only. No individual swipe log is needed."""
    yes = counts.get("yes", 0)
    valid = yes + counts.get("no", 0)
    return dict(interest=_adjust_counts(.5, yes, valid),
                non_neutral=_adjust_counts(.5, valid, valid + counts.get("neutral", 0)))


def scope_votes(db, owner):
    """Only unambiguous, visible answers on the current concept scope can inform ranking."""
    return db.execute("""
        select category, level, response from (
            select h.provenance#>>'{policy,category}' as category,
                   h.provenance#>>'{structure,scope,level}' as level, h.response,
                   h.hidden, h.provenance,
                   count(*) over (partition by coalesce(h.concept_key, h.question_id)) as matches
              from private.personality_effective_responses(%s) h where h.recency=1
        ) latest
        where matches=1 and not hidden and provenance->>'intent'='concept_preference'
          and provenance#>>'{structure,scope,version}'='scope-1'
          and category in ('topic','cuisine') and level in ('base','detail')
          and response in ('yes','no','neutral')
    """, (owner,)).fetchall()


def scope_priors(votes):
    """Owner-local interest and question validity. No answers enter discovery."""
    groups = defaultdict(Counter)
    for category, level, response in votes:
        if response in ("yes", "no", "neutral"):
            groups[category, level][response] += 1
    return {key: scope_prior(counts) for key, counts in groups.items()}


def recommend(run, labels, model):
    """Rank only the currently reachable, unanswered cards for this private profile."""
    _check(run)
    own = [x for x in labels if x["participant"] == run["participant"]]
    answers = {x["card"]["concept"]: x["response"] for x in own}
    cards = run["deck"]["cards"]
    by_id = {c["id"]: answers[c["concept"]] for c in cards if c["concept"] in answers}
    results = []
    for c in delivery.visible_questions(cards, by_id):
        row = dict(id=c["id"], adjustments={})
        side = topic_pairs.level(c)
        heads = model.get("topic_levels", {}).get(side, model["heads"])
        truth = truth_task(c)
        for task, head in heads.items():
            if task not in ("non_neutral", truth):
                continue
            p = predict(head, c)
            local = [target(x, task) for x in own if x["card"]["family"] == c["family"]
                     and x["card"]["intent"] == c["intent"] and target(x, task) is not None
                     and topic_pairs.level(x["card"]) == side]
            # A few own answers can adjust the family prior without determining it.
            row[task] = _adjust(p, local)
            row["adjustments"][task] = dict(prior=p, local_positive=sum(local),
                                            local_negative=len(local) - sum(local))
        # Within the existing selection, favor informative uncertainties.
        # Keep a floor on the uncertainty term so distinctive cases remain visible.
        probability = row[truth]
        row["priority"] = row["non_neutral"] * (0.5 + 2 * probability * (1 - probability))
        results.append(row)
    if any("topic_pair" in c for c in cards):
        return results  # Preserve experimental order, even after a model update.
    return sorted(results, key=lambda r:-r["priority"])


def _metrics(heads, held_out):
    report = {}
    for task, head in heads.items():
        data, people = _examples(held_out, task)
        def score(f):
            if not people:
                return None
            return sum(w * (f(x["card"]) - y)**2 for x, y, w in data) / people
        report[task] = dict(people=people, labels=len(data),
                            brier=score(lambda c:predict(head, c)),
                            baseline_brier=score(lambda c:head["baseline"]))
    return report


def evaluate(model, held_out):
    """Compare each level with the pooled prediction on the same unseen participants."""
    report = _metrics(model["heads"], held_out)
    for level, heads in model.get("topic_levels", {}).items():
        subset = [x for x in held_out if topic_pairs.level(x["card"]) == level]
        report.setdefault("topic_levels", {})[level] = dict(
            separate=_metrics(heads, subset), pooled=_metrics(model["heads"], subset))
    return report

