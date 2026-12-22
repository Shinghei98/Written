"""Reproducible, synthetic demonstration. No network, profile files or model calls."""

import argparse
from datetime import date
import json

from . import VERSION, Packet, Proposition, Store, extraction, links, registry


def demo():
    with Store(synthetic=True) as store:
        store.register("a1", "activity", "Bookbinding", domains=["Crafts & collecting"],
                       aliases=["Reliure", "製本"])
        store.register("o1", "object", "Bone folder", subtypes=["Physical tool/equipment"])
        with store.db:
            links.link(store.db, "a1", "uses", "o1", verified=True)
        # These are deliberately synthetic observations with already grouped episode IDs.
        rows = [
            ("E1", "calendar", "booked", "Bookbinding workshop for two", "2030-01-12", "outing"),
            ("E2", "photos", "photographed", "Half-sewn notebook at the workbench", "2030-01-12", "outing"),
            ("E3", "photos", "photographed", "Notebook with a hand-stitched cover", "2030-01-12", "outing"),
            ("E4", "video", "saved", "Repair a family cookbook by hand", "2030-03", "save"),
        ]
        packet = Packet("reader", "synthetic-v1", [
            dict(id=i, source=s, action=a, context=c, date=d, event=e, synthetic=True, owner="reader")
            for i, s, a, c, d, e in rows
        ], allowed_sources={"calendar", "photos", "video"}, synthetic=True)
        tried = Proposition("a1", "experience", "tried")
        likes = Proposition("a1", "interest")
        first = store.record(packet, tried, ["E1", "E2", "E3"],
                             reason="One booking and two workshop photos suggest a first-hand experience.",
                             alternative="The other attendee may have done the binding.",
                             dimensions={"specificity": "high", "independence": "low", "rival": "medium"},
                             question="Have you ever tried bookbinding?",
                             value="A single workshop can be a story worth sharing.")
        second = store.record(packet, likes, ["E1", "E2", "E3", "E4"],
                              reason="A later voluntary save revisits the craft.",
                              alternative="The save could be for a single repair.",
                              dimensions={"persistence": "medium", "diversity": "high", "rival": "medium"},
                              question="Do you enjoy bookbinding?",
                              value="Distinguish an ongoing interest from a one-off experience.",
                              requires=[tried.key("reader")])

        def ready():
            return [x["question"] for x in store.review("reader") if x["ask"]]

        before = ready()
        store.respond("reader", first, "true", event_id="tap1")
        follow_up = ready()
        store.respond("reader", second, "false", event_id="tap2")
        claims = []
        for entry in store.review("reader"):
            trace = store.inspect("reader", entry["receipt"])
            claims.append(dict(term=entry["label"], relationship=entry["claim"]["relationship"],
                               action=entry["claim"]["action"], answer=entry["answer"],
                               episodes=len(entry["episodes"]), evidence_ids=entry["ids"],
                               reason=trace["reason"], alternative=trace["alternative"],
                               value=trace["value"]))
        return dict(ontology=VERSION, synthetic=True, first=before, after_yes=follow_up, claims=claims,
                    evidence=[dict(id=i, source=s, action=a, date=d, event=e, context=c)
                              for i, s, a, c, d, e in rows],
                    interpretation="Confirmed experience. No assumption of a shared hobby or dislike.")


def extract_demo():
    """Exercise the exact review handoff without an API client or any stored data."""
    rows = [
        dict(id="E1", source="classes", action="booked", context="製本 workshop for two"),
        dict(id="E2", source="video", action="saved", context="Repairing tide clocks"),
    ]
    packet = Packet("reader", "fixture", [dict(r, owner="reader", synthetic=True) for r in rows],
                    allowed_sources={"classes", "video"}, synthetic=True)
    kept = {
        "a": dict(kind="experience", label="Bookbinding workshop", ids=["E1"],
                  reason="The booking suggests a visit, but attendance is uncertain.", confidence="tentative"),
        "b": dict(kind="interest", label="Tide clocks", ids=["E2"],
                  reason="One targeted save could also be for a single repair.", confidence="tentative"),
    }
    # A fixed synthetic review response. Neither the example nor the catalogue enters GUIDANCE.
    annotations = [
        dict(id=1, term="製本", type="activity", domain="Crafts & collecting", parent="",
             relationship="experience", action="tried", basis="inferred"),
        dict(id=2, term="Tide clocks", type="object", domain="", parent="",
             relationship="interest", action="", basis="inferred"),
    ]
    reviewed = extraction.panel(rows, kept, kept, {k: dict(target=k) for k in kept},
                                annotations, model=packet.model)
    with Store(synthetic=True) as store:
        store.register("a1", "activity", "Bookbinding", aliases=["製本"])
        return dict(synthetic=True, evidence=rows,
                    proposals=extraction.resolve(store, packet, reviewed),
                    published_claims=len(store.review(packet.owner)))


def score_demo():
    """Two independent decisions. Each vote affects only its own relationship."""
    from . import scoring
    at = date(2030, 5, 1)
    with Store(synthetic=True) as store:
        store.register("narrow", "activity", "Wood engraving")
        store.register("broad", "activity", "Printmaking")
        with store.db:
            links.link(store.db, "narrow", "is_a_type_of", "broad", verified=True)
        rows = [
            ("A", "calendar", "Booking recorded", "Class", "Engraving workshop"),
            ("B", "photos", "Camera capture", "Class", "Block on the bench"),
            ("C", "video", "Saved to list", "Later", "Making prints at home"),
        ]
        packet = Packet("reader", "fixture", [
            dict(id=i, source=s, action=a, event=e, context=c, date="2030-04",
                 owner="reader", synthetic=True) for i, s, a, e, c in rows
        ], allowed_sources={"calendar", "photos", "video"}, synthetic=True)
        store.record(packet, Proposition("narrow", "interest"), ["A", "B"],
                     reason="A booking and a workshop photo.", alternative="A one-off outing.")
        receipt = store.record(packet, Proposition("broad", "interest"), ["C"],
                               reason="A later save about making prints.")
        direct = scoring.rank(store, "reader", as_of=at, graph=False)
        scoring.rank(store, "reader", as_of=at, freeze=True)
        trace = scoring.prediction(store, "reader", receipt)
        store.respond("reader", receipt, "true", event_id="first")
        candidate = scoring.fit(store, {"reader": ()})
        store.respond("reader", receipt, "withdraw", event_id="undo")
        return dict(synthetic=True, term=trace["label"],
                    direct_support=next(r["support"] for r in direct if r["receipt"] == receipt),
                    graph_support=trace["support"], episodes=trace["episodes"],
                    sources=trace["sources"], counted=[
                        dict(id=v["id"], event=v["event"], via=[e["relation"] for e in v["path"]],
                             mass=round(v["mass"], 4)) for v in trace["contributions"]],
                    candidate_changed=candidate.version != trace["weights"],
                    withdrawal_restores_baseline=scoring.fit(store, {"reader": ()}).version == trace["weights"])


def cards_demo():
    """A small, entirely invented review with three explicit answers."""
    from .cards import Deck
    with Store(synthetic=True) as store:
        for term, kind, subtype in (("Porto", "place", "City"), ("Art museum", "place", "Attraction"),
                                    ("Wood engraving", "activity", None)):
            store.register(term, kind, term, subtypes=[subtype] if subtype else [])

        def add(term, event, action="", question="", **kw):
            row = dict(id=term + event, event=event, source="calendar", action="Booking recorded",
                       context=term, owner="reader", synthetic=True)
            packet = Packet("reader", "fixture", [row], allowed_sources={"calendar"}, synthetic=True)
            claim = Proposition(term, "experience", action) if action else Proposition(term, "interest")
            return store.record(packet, claim, [row["id"]], reason="A synthetic booking.",
                                question=question, **kw)

        city = add("Porto", "trip", "visited", "Have you been to Porto?", value="Check the trip.")
        add("Art museum", "trip", "visited", detail_of=city)
        add("Wood engraving", "class", "tried", "Have you tried wood engraving?",
            value="Check participation.")
        add("Wood engraving", "second class", question="Do you enjoy wood engraving?",
            value="Separate enjoyment from participation.")
        for name in ("Fern Quartet", "Reed Trio", "Iris Duo"):
            store.register(name, "group", name, domains=["Music"], subtypes=["Musical group"])
            add(name, "show", question=f"Do you like {name}?", value="Distinguish taste from attendance.")

        deck = Deck(store, "reader", as_of=date(2030, 5, 1))
        answers = []
        while card := deck.next_card():
            response = "false" if "tried" in card["question"] else "true"
            deck.respond(card["id"], response, event_id=str(len(answers)))
            answers.append([card["question"], response])
        return dict(synthetic=True, cards=answers, explicit_labels=len(list(store.examples("reader"))),
                    review=[[r["label"], r["claim"]["relationship"], r["decision"], r["answer"]]
                            for r in deck.review()])


def eval_demo():
    """Identical shortening, different consequences in two fictional cases."""
    from .evaluation import Fact, Review, compare, evaluate
    output = []
    for owner, exception in (("sample-a", False), ("sample-b", True)):
        with Store(synthetic=True) as store:
            names = ["Alder Owls", "Salt Sharks", "Sky Hawks", "Pine Foxes",
                     "Fern Wolves", "Echo Swifts", "Ash Bears", "Elm Badgers"]
            rows = [dict(id=name, owner=owner, synthetic=True, event=f"match-{i}",
                         source="video", action="Watched", context=name + " match")
                    for i, name in enumerate(names)]
            rows.append(dict(id="workshop", owner=owner, synthetic=True, event="class",
                             source="calendar", action="Booking recorded", context="Stained glass class"))
            packet = Packet(owner, "synthetic", rows, allowed_sources={"video", "calendar"},
                            synthetic=True)
            reference, script, reviews = {}, {}, {}
            for i, name in enumerate(names):
                store.register(name, "group", name, domains=["Sports"], subtypes=["Competitive team"])
                prop = Proposition(name, "interest")
                store.record(packet, prop, [name], reason="Watched a match.", confidence="supported",
                             dimensions={"commitment": "high" if i == 0 else "medium"},
                             question=f"Do you like {name}?", value="Check inferred preference.")
                likes = not (exception and i == len(names)-1)
                reference[prop] = Fact(likes, (name,) if likes else ())
                script[prop] = "true" if likes else "false"
                reviews[prop] = Review((name,), ("infer", "ask"), True, True)
            store.register("glass", "activity", "Stained glass")
            tried = Proposition("glass", "experience", "tried")
            store.record(packet, tried, ["workshop"], reason="Booked a workshop.",
                         question="Have you tried making stained glass?", value="Check attendance.")
            reference[tried], script[tried] = Fact(True, ("workshop",)), "true"
            reviews[tried] = Review(("workshop",), ("ask",), True, True)
            # Both fictional drafts assert the same eight preferences before any swipe.
            runs = [evaluate(store, [packet], version=name, as_of=date(2030, 5, 1),
                             inferred=[Proposition(n, "interest") for n in names], reviews=reviews,
                             sample=sample, reference=reference, responses=script)
                    for name, sample in (("unsampled", False), ("representative", True))]
            comparison = compare(*runs)
            fields = ("budget", "shown", "recovered", "eligible", "wrong", "one_event_missed")
            output.append(dict(case=owner, exception=exception,
                checkpoints={r["config"]["version"]: [{k: c[k] for k in fields}
                             for c in r["checkpoints"]] for r in runs},
                sustained_quality_cost=comparison["sustained_quality_cost"],
                fewer_at_preserved_quality=comparison["fewer_at_preserved_quality"]))
    return dict(synthetic=True, cases=output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = {"registry": registry, "demo": demo, "extract-demo": extract_demo,
                "score-demo": score_demo, "cards-demo": cards_demo, "eval-demo": eval_demo}
    parser.add_argument("command", choices=commands)
    args = parser.parse_args()
    print(json.dumps(commands[args.command](), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
