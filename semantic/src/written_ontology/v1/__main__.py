"""Reproducible, synthetic demonstration. No network, profile files or model calls."""

import argparse
import json

from . import VERSION, Packet, Proposition, Store, links, registry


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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("registry", "demo"))
    args = parser.parse_args()
    print(json.dumps(registry() if args.command == "registry" else demo(), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
