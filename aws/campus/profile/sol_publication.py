"""Build the owner-only Memories payload from an authenticated, settled Sol replay.

The caller owns the ticket, authorizes the frozen inputs, replays the accepted
branches and performs the guarded atomic publication. No inference, database
access or writes to the historical card queue happen here.
"""
from __future__ import annotations

from collections import defaultdict
from uuid import UUID

import anchor_review
import claim_review
import memory_lists
import progressive_review
import sol_anchors as core
import swipe_receipts
from claim_graph import FORMS, TIME
from consolidated_plan import independent
from portfolio_review import check, digest, safe
from written_ontology import public_names, term_policy
from written_ontology.v1.cards import POLICY


_ANSWERS = {"confirmed": "yes", "confirmed favourite": "favourite", "denied": "no"}
_RELATIONS = {
    "interest": ("interest", "Interest"),
    "experience": ("experience", "Experience"),
    "habit": ("experience", "Current habit"),
    "following": ("interest", "Following"),
    "preference": ("interest", "Preference"),
    "aspiration": ("other", "Aspiration"),
}


def proposition(c):
    """The same typed claim can recur across sources. Preserve punctuation and time."""
    check(c["relation"] in (*TIME, "context") and c["form"] in FORMS and safe(c["subject"]))
    return digest(["sol-proposition-v1", c["form"], c["relation"], term_policy.key(c["subject"])])


def _states(settled, owner, sources, provider):
    """Check owner and evidence order independently of model-local claim numbers."""
    seen, states, history, rows = set(), [], [], []
    for interview in settled:
        check(type(interview) is core.Interview)
        s = interview.review()
        check(s.owner == owner and s.grounded and not (s.local_only or s.rejected or s.queue))
        check(s.cards and (not states or not states[-1].global_phase))
        if s.global_phase:
            check(s.inherited_answers == len(history) and s.history[:len(history)] == history)
            check(s.cards[:len(rows)] == rows and not s.earlier)
            extra = s.cards[len(rows):]
            check(extra and all(r["source"] == provider for r in extra))
            prefix = progressive_review._revision(owner, progressive_review.PERSONALITY, states)
            check(s.prefix_revision == digest([prefix, digest(extra)]))
        else:
            groups = {core._group(row["source"]) for row in s.cards}
            check(len(groups) == 1 and not s.inherited_answers)
            source, = groups
            check(source not in seen and source not in core.prep.PERSONALITY_PROVIDERS)
            seen.add(source)
            if source == "health":
                # A fitness-only review never contributes even a fingerprint.
                continue
            check(s.prefix_revision == progressive_review._revision(owner, source, states)
                  and s.earlier == progressive_review._earlier(states))
            for a in s.history:
                history.append(dict(a, id=len(history)+1,
                                    support=[i+len(rows) for i in a["support"]]))
            rows.extend(s.cards)
        check(len(s.cards) == len({r["id"] for r in s.cards}))
        for row in s.cards:
            for item in (row, row["mirror"]) if "mirror" in row else (row,):
                name = item["source"]
                if name in core.prep.PERSONALITY_PROVIDERS:
                    check(s.global_phase and name == provider)
                else:
                    check(name in sources and name != "health")
            if row["source"] == "location":
                check(row["action"] == "Saved area" and row["date"] is None)
            else:
                core._check_card(row)
        states.append(s)
    check(not states or states[-1].global_phase, "Unsettled profile")
    return states


def _claims(state):
    """Only a matching, directly answered offer can confirm or deny a proposition."""
    own_votes = state.history[state.inherited_answers:]
    votes = {}
    for i, answer in enumerate(own_votes, state.inherited_answers+1):
        check(answer["answer"] in core.CHOICES)
        matches = [c["id"] for c in state.claims
                   if core._testimony(c, answer["answer"], i) == answer and c["question"]]
        check(len(matches) == 1 and matches[0] not in votes)
        if answer["answer"] != "skip":
            votes[matches[0]] = answer["answer"]
    check(len({c["id"] for c in state.claims}) == len(state.claims))
    for c in state.claims:
        check(core._admissible(c, state.cards, [*state.earlier, *state.history],
                               inventory=c.get("internal_only") is True,
                               example=c.get("validated_detail")))
        if state.global_phase:
            check(independent(state.cards, c["support"]))
        status = state.status.get(c["id"], "unresolved")
        check(status in (*_ANSWERS, "unresolved", "strengthened", "weakened", "suspended"))
        check(_ANSWERS.get(status) == votes.get(c["id"]))
        if c["relation"] == "context" or c.get("consolidation", {}).get("scope") == "instrumental":
            continue
        yield c, status


def _memories(states, data, directory):
    """Keep support distinct from answers and from counterevidence."""
    scope = set(data["sources"]) - {"health"}
    scope.update(row["source"] for s in states for row in s.cards)
    corrections, typed = [], set()
    for a in data.get("corrections", []):
        if a["source"] == "health":
            continue
        prop = a.get("proposition")
        if swipe_receipts._hash(prop) and a["id"] == "Q"+prop[:24]:
            # Sol identifies propositions, not question text. A context
            # denial must not veto a different relation with similar wording.
            check(a["answer"] == "no" and swipe_receipts._hash(a["revision"]))
            if anchor_review._scope(a, scope) is not None:
                typed.add(prop)
        elif not anchor_review._context_answer(a):
            corrections.append(a)
    blocked_questions, denied = anchor_review._false_claims(
        corrections, data.get("global_corrections", []), UUID(data["owner"]), scope)
    denied.update(typed)
    prior_denials = data.get("sol_denials", [])
    check(isinstance(prior_denials, list) and all(swipe_receipts._hash(k) for k in prior_denials))
    joint_denials = set(prior_denials)
    groups = defaultdict(list)
    names = public_names.Index(directory)
    for state in states:
        positive = {a["id"]:proposition(a) for a in (*state.earlier, *state.history) if core._yes(a)}
        for c, status in _claims(state):
            key = proposition(c)
            if state.global_phase and _ANSWERS.get(status) in ("yes", "favourite"):
                joint_denials.discard(key)
            if status == "denied" or (c["question"] and
                    swipe_receipts.concept_key(c["question"]) in blocked_questions):
                denied.add(key)
            elif status not in ("weakened", "suspended"):
                references = {positive[i] for i in c["testimony"] if i in positive}
                groups[key].append((state, c, status, references))

    denied.update(joint_denials)
    # A retracted premise cannot support its descendants. Independently
    # grounded instances of the same proposition can still survive.
    while True:
        blocked = {k for k, group in groups.items() if all(r & denied for *_,r in group)}
        if blocked <= denied:
            break
        denied.update(blocked)
    active = {k:[(s,c,a) for s,c,a,r in group if not r & denied]
              for k,group in groups.items() if k not in denied}
    for group in active.values():
        for _, c, _ in group:
            names.observe(c["form"], c["subject"])

    result = []
    for key, group in active.items():
        _, c, _ = group[0]
        relation = c["relation"]
        kind, caption = _RELATIONS[relation]
        name = names.resolve(c["form"], c["subject"])
        subject = name.display if name else public_names.display(c["subject"])
        evidence = {}
        answers = set()
        for state, row, status in group:
            if status in _ANSWERS:
                answers.add(_ANSWERS[status])
            for field in ("support", "against"):
                for i in row[field]:
                    observation = state.cards[i-1]
                    display = claim_review._display(observation)
                    if field == "against":
                        display["action"] = "Counterevidence · " + display["action"]
                    evidence.setdefault(display["id"], display)
        if term_policy.excluded_finding(dict(type=c["form"], term=c["subject"]),
                                        dict(form=c["form"], subject=subject),
                                        {r["source"] for r in evidence.values()}):
            continue
        # The app groups the stable subject while preserving a separate
        # receipt, disposition and relationship for each child proposition.
        entry = dict(id="K"+key[:32], kind=kind, label=subject, model=core.SOL,
                     confidence="supported" if answers else "tentative",
                     evidence=list(evidence.values()), sol_proposition=key,
                     memory_lists=memory_lists.lists_for(dict(type=c["form"], relationship=kind), None),
                     term_id=digest(["sol-term-v1", c["form"], term_policy.key(c["subject"])]),
                     term_label=subject,
                     term_action=relation if kind == "experience" else "" if kind == "interest" else None)
        if answers:
            entry["sol_answer"] = "favourite" if "favourite" in answers else "yes"
            answered = next(claim for _,claim,status in group if _ANSWERS.get(status) == entry["sol_answer"])
            entry["reason"] = answered["question"]
        else:
            # Compact implementation codes and model alternatives stay private.
            entry["reason"] = caption + " suggested by the cited activity."
        result.append(entry)
    return result


def publish(data, metadata, settled, *, directory=None):
    """Return the standard profile completion envelope for an already played interview."""
    owner, batch, revision = data["owner"], data["import"], data["revision"]
    provider, detail = metadata["provider"], metadata["detail_sha256"]
    check(data.get("pipeline") == anchor_review.SOL_PIPELINE and data.get("kind") != "source")
    check(all(UUID(v).int and str(UUID(v)) == v for v in (owner,batch)))
    check(swipe_receipts._hash(revision) and swipe_receipts._hash(detail))
    sources = set(data["sources"])
    anchor_review.check_scope(data, sources)
    check("chatgpt" in sources and len(sources) == len(data["sources"]))
    check(provider in core.prep.PERSONALITY_PROVIDERS)
    states = _states(settled, owner, sources, provider)
    claims = _memories(states, data, directory)
    seal = digest(["student-sol-report-v1", core.SOL, owner, batch, revision, provider, detail,
                   [[s.cards, s.claims, s.status, s.history] for s in states], claims])
    for row in claims:
        row["receipt"] = digest(["student-sol-memory-v1", seal, row])
    return dict(digest=seal, owner=owner, import_id=batch, revision=revision, selection=POLICY,
                provider=provider, detail_sha256=detail, questions=[], aliases={}, evidence=[],
                claims=claims, withheld=[], origin=None)
