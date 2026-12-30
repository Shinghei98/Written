"""Build a private comparison from independent model responses.

Pass an Interview backed by a replay-only reader to keep this offline. With a
live reader this makes four separate model calls per offered question.
"""
from sol_anchors import CHOICES, _group, _same
from portfolio_review import check, encode
import direct_claims


def _effect(target, choice):
    return {
        "yes": f"{target} confirmed for this simulation only.",
        "no": f"{target} denied. No alternative is established.",
        "skip": f"{target} unanswered. No change to support.",
        "favourite": f"{target} confirmed once and marked important."
    }[choice]


def _witness(row):
    _, source, action, _, obj, event = row
    text = obj if type(obj) is str else encode(obj)
    group = "" if event is None else f" · event {event}"
    return f"{source} · {action} · {text}{group}"


def compare(interview, name, records, *, note=""):
    state = interview.review()
    claims = {c["id"]:c for c in state.claims}
    evidence = {n: _witness(row) for row in direct_claims.investigation(state.cards).payload["evidence"]
                for n in [row[0]]}
    check(set(evidence) == set(range(1, len(state.cards)+1)))
    used = set()
    audit = {"opening_rejected":state.rejected, "branches":[]}

    def refs(c):
        used.update(c["support"] + c["against"])
        return [f"E{i}" for i in c["support"] + c["against"]]

    def explain(c):
        text = f'{c["logic"]} Alternative · {c["alternative"]}'
        if c["against"]:
            text += " Counterevidence · " + ", ".join("E"+str(n) for n in c["against"])
        if c["testimony"]:
            text += " Answer references · " + ", ".join("T"+str(n) for n in c["testimony"])
        return text

    def review(q, choice):
        n = q["target"]
        after = interview.answer(offers[n], choice).review()
        check(after.history[:-1] == state.history and after.history[-1]["answer"] == choice)
        check(after.history[-1]["question"] == claims[n]["question"])
        if choice == "skip":
            check(state.status == after.status and not after.changes)
        else:
            check(after.status[n] == {"yes":"confirmed", "no":"denied",
                                       "favourite":"confirmed favourite"}[choice])
        effects = [_effect(f"C{n}", choice)]
        for ch in after.changes:
            i = ch["claim"]
            effects.append(f'C{i} · {claims[i]["subject"]} · {ch["effect"]}. {ch["why"]}')
        new = [c for c in after.claims if c["id"] not in claims]
        for c in new:
            effects.append(f'New hypothesis · {c["question"]} {explain(c)} · {", ".join(refs(c))}')
        check(len(after.history) == len(state.history)+1)
        index = {c["id"]:c for c in after.claims}
        if after.queue:
            lead = after.queue[0]
            followup = index[lead["target"]]
            check(not _same(followup, claims[n]))
            question = followup["question"]
            if question == claims[n]["question"]:
                question += " (Separate scope · " + ", ".join(refs(followup)) + ")"
            rationale = lead["why"]
        else:
            question = "Stop for now."
            rationale = "No eligible question remained."
        if after.rejected:
            rationale += f" The host filtered {after.rejected} proposal(s) or updates."
        if after.note:
            rationale += " " + after.note
        audit["branches"].append(dict(target=n, answer=choice, status=after.status,
            next=question, changes=after.changes, new_claims=new, rejected=after.rejected,
            next_queue=after.queue))
        return dict(answer=choice,effects=effects,next=question,why=rationale)

    offers = interview.offers()
    anchors = []
    for rank, q in enumerate(state.queue, 1):
        n = q["target"]
        anchors.append(dict(id=f"Q{rank}",kind=q["kind"], question=claims[n]["question"],
            why=q["why"],target=f"C{n}",clarifies=[f"C{i}" for i in q["clarifies"]],
            branches=[review(q,choice) for choice in CHOICES]))
    leads = [dict(id=f"C{n}",subject=c["subject"],relation=c["relation"],
                  status=state.status.get(n, "unverified"), evidence=refs(c),
                  logic=c["question"]+" "+explain(c)) for n,c in claims.items()]
    notes = [note, state.note]
    if state.rejected:
        notes.append(f"The host filtered {state.rejected} opening proposal(s).")
    if state.history:
        notes.append("Prior simulated answers · " + " ".join(
            f'T{a["id"]} ({_group(state.cards[a["support"][0]-1]["source"])}) '
            f'{a["question"]} {a["answer"].capitalize()}.' for a in state.history))
    report = dict(name=name, records=records, visible=len(state.cards),
                  note=" ".join(n for n in notes if n), claims=leads, anchors=anchors,
                  evidence={f"E{i}":evidence[i] for i in sorted(used)})
    return report, audit
