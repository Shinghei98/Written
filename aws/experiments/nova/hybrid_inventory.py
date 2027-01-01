"""Pack only the post-deck inventory. Each entry is independently decodable."""
from copy import deepcopy
import re

import breadth_plan as breadth
from portfolio_review import check


_header, _start, _rest = breadth.INVENTORY.partition("One compact object per proposition")
_end, _stop, _suffix = _rest.partition("For an inferred subject")
check(_start and _stop)
INVENTORY = _header + """One JSON string per additional claim, in this order:
i r e form basis|subject|cue
i is a unique positive claim ID continuing after plan, r the full relation
name, e one supporting row ID or comma-separated row IDs without spaces.
Use one space between fields. Use the full plan basis and one form:
activity character concept event group object organization person place work.
Prefer the same literal name, role and original language across mentions.
Omit the last pipe and cue when unnecessary. Use a whole-field reference
for a subject containing a literal pipe. Keep plan and links as objects.
""" + _stop + _suffix


def _claims(spec):
    return spec["properties"]["inventory"]["properties"]["claims"]


def schema(scoped, limit):
    spec = breadth.schema(scoped, limit)
    _claims(spec)["items"] = {"type": "string"}
    return spec


def encode(raw):
    """Offline fixture conversion. Preserve the exact payload after the prefix."""
    result = deepcopy(raw)
    tail = result["inventory"]
    rows = []
    for claim in tail["claims"]:
        check(set(claim) == {"i", "r", "e", "v"})
        refs = ",".join(map(str, claim["e"])) or "[]"
        rows.append(f'{claim["i"]} {claim["r"]} {refs} {claim["v"]}')
    tail["claims"] = rows
    return result


def _number(text):
    if not re.fullmatch("[1-9][0-9]*", text):
        raise ValueError("invalid identifier")
    return int(text)


def decode(raw, errors, *, scoped=False):
    """Return the original breadth wire shape before expansion and admission.

    New separators occur only in the numeric/enum prefix. The old v field
    retains its own rules, including literal commas and spaces, and references
    keep the same first witness. Never infer a missing ID from row position.
    """
    result = deepcopy(raw)
    tail = result["inventory"]
    allowed = _claims(breadth.schema(scoped, 1))["items"]["properties"]["r"]["enum"]
    plan_ids = {c["i"] for c in result["plan"]["claims"]}
    seen, bad = set(), set()
    claims = []
    for position, row in enumerate(tail["claims"], 1):
        try:
            n = _number(row.partition(" ")[0])
        except ValueError:
            errors[-position] = "malformed inventory identifier"
            continue
        check(n not in plan_ids, "Inventory cannot redefine a planned claim")
        if n in seen:
            bad.add(n)
            errors[n] = "repeated inventory identifier"
            continue
        seen.add(n)
        try:
            _, relation, refs, payload = row.split(" ", 3)
            if relation not in allowed:
                raise ValueError("invalid relation")
            evidence = [] if refs == "[]" else [_number(ref) for ref in refs.split(",")]
        except ValueError:
            bad.add(n)
            errors[n] = "invalid inventory relation or citations"
            continue
        claims.append(dict(i=n, r=relation, e=evidence, v=payload))
    # A malformed row must not cause its links to bind to an adjacent claim.
    # No link in the inventory may modify a question from the published plan.
    check(all(link["i"] not in plan_ids for link in tail["links"]))
    valid = seen - bad
    tail["claims"] = [c for c in claims if c["i"] in valid]
    tail["links"] = [link for link in tail["links"] if link["i"] in valid]
    return result
