"""One complete graph followed by independent, source-grounded discoveries.

Only the reader proposes subjects, relations, evidence, branches and groups.
Field references are local to the first cited, already screened observation.
"""
from copy import deepcopy
import unicodedata

from jsonschema import Draft202012Validator

import consolidated_plan as prior
from portfolio_review import check, safe
from written_ontology import observation_rows

core = prior.core
_FIELDS = frozenset(("title", "artist", "composer", "genre", "album"))
_CREDITS = ("artist", "composer")
_TYPES = prior.schema(False, 1)["properties"]["plan"]["properties"]["claims"]["items"]["properties"]

INVENTORY = """QUESTION UTILITY NEVER FILTERS DISCOVERY. The preceding rules about
personal importance, priority, brevity and interviewing are for plan only.
Use this contract for inventory.claims ONLY. Keep plan.claims unchanged.
One compact object per proposition: i unique positive claim ID continuing
after plan; r relation; e supporting row IDs; v a string with this grammar:
form basis|subject|cue
Omit the last separator and cue only if unnecessary. One space between form
and basis. No other pipes. Use the same exact basis names as plan.b and
one form: activity character concept event group object organization person
place work. No shorthand in plan. For an inferred subject use a concise,
specific name and an exact diagnostic excerpt from e as cue. For exposure
use the precise literal subject, not a paraphrase of the surrounding action.
For a literal subject use the exact text or a reference to the FIRST row
in e. Reference the visible field by @title @artist @composer @album @genre
or the entire short plain text with @context. For a credited work use
@artist/title or @composer/title only when both fields occur in that same
row. Each reference stands for a whole field, never for a substring,
index number or a credit from another row. Do not infer an attachment
from a credit alone. References may be used as the cue too.

Independent coverage check while writing the inventory: work through all
action families, entities and events, including those not involved in the
interview. Keep EACH independently supported specific discovery. A broader
consolidation NEVER replaces its constituent works, editions, people, groups,
works of origin, characters, affiliations, techniques, places or activities.
Look for distinct subjects in the same event. Consider the less prominent
subjects as carefully as the opening topic. Include tentative and professional
interests even if unaskable. Preserve narrow personal and indirect interests
when evidence warrants them. Do not turn a list of names into assumed tastes.
Check each relation separately. The observation is already recorded. Do
not substitute exposure or past experience for evidence of current interest
or relative preference. Retain multiple relations when independently warranted.
Frequency of consumption can support taste but cannot establish performing
the activity depicted. Give a concise cue for nonliteral links. Preserve
counterevidence and relevant testimony in inventory.links. Consolidate by
adding grounded propositions and linking them in groups, not by suppressing
the rest. A claim needs no group. Do not repeat the plan. Keep annotations
sparse. Preserve all source restrictions, including context-only scope.
At the joint stage apply this coverage check to NEW cross-source findings
only. Reuse the complete earlier inventories and the exact earlier answers."""


def schema(scoped, limit):
    spec = prior.schema(scoped, limit)
    tail = spec["properties"]["inventory"]["properties"]["claims"]
    fields = tail["items"]["properties"]
    tail["items"] = core._obj(**{k: fields[k] for k in ("i", "r", "e")}, v=core._S)
    return spec


def prompt(state, records):
    return prior.prompt(state, records, inventory_guide=INVENTORY)


def _credit(credit, title):
    return credit + ("’ " if credit.casefold().endswith("s") else "’s ") + title


def _resolve(text, row):
    """Never interpolate free-form paths, hidden fields or another observation."""
    if not text.startswith("@"):
        return text, ""
    if row is None or row.get("context") == "Action only":
        raise ValueError("unavailable reference row")
    music = row.get("music", {})
    if text == "@context":
        value = row["context"]
    elif text[1:] in _FIELDS:
        value = music.get(text[1:])
    elif text in ("@artist/title", "@composer/title"):
        title, credit = music.get("title"), music.get(text[1:-6])
        if not safe(title, 180) or not safe(credit):
            raise ValueError("incomplete title and credit")
        value = _credit(credit, title)
        if not safe(value):
            raise ValueError("invalid credited subject")
        return value, title
    else:
        raise ValueError("unknown evidence field")
    if not safe(value) or value not in observation_rows.grounding_text(row):
        raise ValueError("field is absent from the cited observation")
    return value, ""


def _normal(value):
    return " ".join(unicodedata.normalize("NFC", value).casefold().split())


def _literal_title(c, cards):
    """The exact same-row check from the frozen credited-title replay."""
    if (c["f"] != "work" or c["r"] not in ("preference","interest")
            or c["b"] != "focus" or c["c"]):
        return
    for n in c["e"]:
        if type(n) is not int or not 1 <= n <= len(cards):
            continue
        row = cards[n-1]
        if row.get("context") == "Action only":
            continue
        fields = row.get("music", {})
        title = fields.get("title")
        if not safe(title, 180) or not any(x.isalnum() for x in title):
            continue
        for role in _CREDITS:
            credit = fields.get(role)
            if not safe(credit) or not any(x.isalnum() for x in credit):
                continue
            endings = ("’s ", "'s ", "’ ", "' ") if credit.casefold().endswith("s") else ("’s ", "'s ")
            if any(_normal(c["s"]) == _normal(credit+suffix+title) for suffix in endings):
                c["c"] = title
                return


def _decode(item, cards):
    head, sep, rest = item["v"].partition("|")
    tokens = head.split()
    if not sep or len(tokens) != 2:
        raise ValueError("malformed compact claim")
    form, basis = tokens
    if form not in _TYPES["f"]["enum"] or basis not in _TYPES["b"]["enum"]:
        raise ValueError("invalid claim form or basis")
    raw, _, cue = rest.partition("|")
    refs = item["e"]
    row = cards[refs[0]-1] if refs and type(refs[0]) is int and 1<=refs[0]<=len(cards) else None
    subject, title = _resolve(raw.strip(), row)
    clue, _ = _resolve(cue.strip(), row)
    if title and form != "work":
        raise ValueError("credited title requires work form")
    c = dict(i=item["i"], s=subject, r=item["r"], f=form, b=basis, e=refs,
             c=clue or (title if basis=="focus" else ""))
    _literal_title(c, cards)
    return c


def expand(raw, cards, errors=None):
    """Keep rejected proposals in the report, never use one as evidence."""
    data = deepcopy(raw)
    decoded = []
    for item in data["inventory"]["claims"]:
        try:
            c = _decode(item, cards)
        except ValueError as exc:
            if errors is not None:
                errors[item["i"]] = str(exc)
            # Missing support always fails the existing admissibility checks.
            c = dict(i=item["i"], s=item["v"], r=item["r"], e=[], f="concept", b="focus", c="")
        decoded.append(c)
    data["inventory"]["claims"] = decoded
    return data


def generate(state, records, reader, authorize):
    spec = schema(state.source_only, state.limit)
    check(authorize() is True)
    raw = reader(prompt(state, records), deepcopy(spec))
    check(authorize() is True and Draft202012Validator(spec).is_valid(raw))
    errors = {}
    data = expand(raw, state.cards, errors)
    plan = prior.ConsolidatedPlan(state, data, authorize)
    for n, message in errors.items():
        check(n not in plan._claims)
        plan.exclusions[n] = message
    return plan.open(state)
