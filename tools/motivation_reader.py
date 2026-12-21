"""Validate frozen motivation proposals for offline analysis."""
from dataclasses import asdict
from written_ontology.v1 import Packet, Proposition, catalogue, diagnosticity
from written_ontology.v1.claims import require_text

_UNVERIFIED = "unverified ai interpretation"
_BASIS = ("reported", "observed", "inferred")


def _action(record):
    return record.action.casefold().replace("_", " ")


def _matches_observation(record, claim):
    """A report, plan, or picture may suggest a relationship without recording its occurrence."""
    action = _action(record)
    if claim.relationship != "experience":
        return False
    return (action == claim.action.replace("_", " ")
            or claim.action == "tried" and action in {"logged activity", "course progress"}
            or claim.action == "listened_to" and action == "recently played")


def validate(packet, response):
    """Reject an invalid response as a unit. Stable IDs bind to the records actually delivered."""
    if not isinstance(packet, Packet) or "user" in packet.sources:
        raise ValueError("Expected permitted source observations")
    if not isinstance(response, dict) or response.keys() != {"proposals"}:
        raise ValueError("Expected a proposals object")
    if not isinstance(response["proposals"], list):
        raise ValueError("Expected a list of propositions")
    results = []
    for row in response["proposals"]:
        # Frozen replies predate the granularity field. Never manufacture a model rating.
        if not isinstance(row, dict) or row.keys() - {"granularity"} != {
                "term", "type", "relationship", "action", "basis", "evidence", "reason", "rival"}:
            raise ValueError("Unexpected proposition fields")
        require_text(row["term"], row["reason"])
        if (row.get("granularity", "unknown") not in ("broad", "specific", "unknown")
                or row["type"] not in catalogue.TYPES or row["relationship"] not in catalogue.RELATIONSHIPS
                or row["basis"] not in _BASIS or not isinstance(row["rival"], str)
                or row["rival"] != row["rival"].strip()):
            raise ValueError("Invalid proposition or basis")
        claim = Proposition(row["term"], row["relationship"], row["action"])
        claim.validate(row["type"], {})
        references = row["evidence"]
        if not isinstance(references, list) or any(
                not isinstance(ref, dict) or ref.keys() != {"id", "role"}
                or ref["role"] not in diagnosticity.ROLES for ref in references):
            raise ValueError("Invalid evidence roles")
        cited = packet.cited([ref["id"] for ref in references])
        readings = {ref["id"]: ref["role"] for ref in references}
        if any(_action(r) == _UNVERIFIED and readings[r.id] != "context" for r in cited):
            raise ValueError("Unverified interpretation must be context only")
        # Hard source/action rules and cancellation of an episode can override a proposed role.
        roles = diagnosticity.roles_for([asdict(r) for r in cited], row["type"],
                                         claim.relationship, claim.action, readings=readings)
        positive = [r for r in cited if diagnosticity.FACTOR[roles[r.id]] > 0]
        if not positive:
            raise ValueError("Proposition lacks positive eligible evidence")
        if row["basis"] == "reported" and not any(_action(r) in {"said", "stated"} for r in positive):
            raise ValueError("Self-report requires a cited personal statement")
        if row["basis"] == "observed" and not any(_matches_observation(r, claim) for r in positive):
            raise ValueError("Observed experience requires a matching recorded act")
        if claim.action == "lived_in" and row["basis"] != "reported":
            raise ValueError("Residence requires an explicit personal statement")
        results.append(dict(row, evidence=[dict(id=r.id, role=roles[r.id]) for r in cited]))
    return results
