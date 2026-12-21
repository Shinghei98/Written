"""Check the structure of a proposed subject independently of its popularity.

The reader decides whether an unfamiliar phrase is an established unit. This
layer checks for conflicting typed evidence and for support of an intersection.
It never promotes a component by trimming words off the observed label.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import re

from . import catalogue, diagnosticity
from ..public_names import key


@dataclass(frozen=True)
class Resolution:
    action: str
    rule: str
    hold: bool = False


_CREDIT = re.compile(
    r"(?:^|[·|;\n])\s*(?:composer|author|creator|director|designer|performer|artist)"
    r"\s*[=:]\s*([^·|;\n]+)", re.I)
_FORMAT = re.compile(r"\s(?:recordings|compilations|playlists|repertoire|masterworks|"
                     r"screenshots|clips|uploads|posts|video tutorials)$", re.I)
_BUNDLE = re.compile(r"\s(?:and|or|&|\+|/)\s", re.I)
_MUSIC = {"apple_music", "music_library", "spotify"}


def credited_people(contexts):
    """Use only explicit, local credit fields, never infer a role from a title."""
    return {name.strip() for context in contexts for name in _CREDIT.findall(context)
            if name.strip()}


def music_name(text):
    """A collection of music can describe a taste without changing its scope."""
    if re.search(r"\srepertoire$", text, re.I):
        text = re.sub(r"(?:\s+music)?\s+repertoire$", " music", text, flags=re.I)
    # Leave proper nouns, acronyms, demonyms and historical periods alone.
    return re.sub(r"^(Classical|Instrumental|Choral|Acoustic|Orchestral|Solo|Modern)\b",
                  lambda m: m[0].lower(), text)


def structure(form, subject, claims, evidence, *, choice=None):
    """Inspect only the citations of this decision. Preserve typed names/actions."""
    if form not in {"genre", "topic", "specialty", "cuisine"}:
        return Resolution(choice or "single", "typed_target")
    name = key(subject).replace("’", "'")
    # A creator credit plus a description of the credited output is a link.
    # A name with punctuation, or a word in the middle of a title, is not.
    credits = credited_people(e["context"] for e in evidence)
    credits.update(c["term"] for c in claims if c.get("type") in ("person", "group"))
    possessive = bool(re.search(r"\b\w+'s\s", name))
    def starts_with(text):
        text = key(text).replace("’", "'")
        return bool(text) and name.startswith((text + " ", text + "'s "))
    prefix = any(starts_with(n) for n in credits)
    # Abbreviated credits need a second structural clue to avoid homonyms.
    initial = re.sub("['’]s$", "", subject.split()[0]) if name else ""
    cited_name = any(starts_with(n.split()[-1]) and initial == n.split()[-1]
                     for n in credits if len(n.split()) > 1)
    title_credit = any(
        (head := e["context"].partition(":"))[1] and starts_with(head[0]) for e in evidence)
    if (prefix or cited_name or title_credit and (possessive or _BUNDLE.search(subject)
            or _FORMAT.search(subject) or any(e["source"] in _MUSIC for e in evidence))):
        return Resolution("decompose", "credit_and_output", True)
    if possessive and (_FORMAT.search(subject) or _BUNDLE.search(subject)):
        return Resolution("decompose", "attributed_collection", True)
    # A format can itself be the object of a deliberate choice. Require
    # distinguishing support for that reading, just as for other intersections.
    if _FORMAT.search(subject) and choice != "keep":
        return Resolution("simplify", "incidental_format", True)
    if _BUNDLE.search(subject) and choice != "keep" and not any(
            name in key(e["context"]).replace("’", "'") for e in evidence):
        return Resolution("decompose", "unresolved_bundle", True)
    return Resolution(choice or "single", "one_target")


def _qualified(decision, proof, roles, evidence):
    """A modifier can use only its own reviewed choices. Never split a name."""
    base, parts = key(proof["base"]), proof["qualifiers"]
    subject = key(decision["subject"])
    if not base or not parts:
        return Resolution("keep", "missing_distinction", True)
    specialty = decision["form"] == "specialty"
    if specialty and base not in {key(p) for p in decision.get("parents", ())}:
        return Resolution("keep", "unbound_parent", True)
    # A categorical parent need not be a word in a specialty's name.
    # In that case the entire child must be accounted for by the proof.
    spans = [] if specialty and f" {base} " not in f" {subject} " else [base]
    spans.extend(key(part["text"]) for part in parts)
    if (len(set(spans)) != len(spans) or any(not s or f" {s} " not in f" {subject} " for s in spans)
            or Counter(" ".join(spans).split()) != Counter(subject.split())):
        return Resolution("keep", "incomplete_distinction", True)
    available = {e["id"] for e in evidence}
    for part in parts:
        ids = part["ids"]
        if not ids or len(set(ids)) != len(ids) or not set(ids) <= available:
            return Resolution("keep", "invalid_distinction", True)
        if not any(diagnosticity.FACTOR[roles.get(i, "context")] for i in ids):
            return Resolution("keep", "undistinguished_qualifier", True)
    return Resolution("keep", "distinguishing_choice")


_ROOTS = frozenset(map(key, catalogue.ACTIVITY_PARENTS))


def assess(decision, claims, evidence, roles, *, verified_unit=False):
    """One scope decision before ranking. Spelling cannot establish a unit.

    A reader or registry identifies the unit and any refinements. Only the
    current proposition's cited choices can support those refinements. An
    unknown scope is an abstention, never evidence against that proposition.
    """
    proof = decision.get("composition")
    choice = "keep" if isinstance(proof, dict) else proof
    result = structure(decision["form"], decision["subject"], claims, evidence,
                       choice=choice)
    if result.hold:
        return result
    if isinstance(proof, dict):
        return _qualified(decision, proof, roles, evidence)
    if proof == "refinement":
        # The direct reader names an alternative, not a list of word spans.
        # Compare it once, against the supported roots of the pooled batch.
        if (decision["form"] not in {"specialty", "cuisine", "genre"}
                or not decision.get("parents")):
            return Resolution("simplify", "unbound_parent", True)
        return Resolution("keep", "reviewed_refinement")
    # A historical 'keep' covered the whole phrase, never each distinction.
    if choice == "keep" or decision["form"] == "specialty":
        return Resolution("keep", "missing_distinction", True)
    form, subject = decision["form"], key(decision["subject"])
    if form not in {"topic", "genre", "cuisine", "activity", "occasion"}:
        return result
    if any(h.get("type") == "concept" and key(h["term"]) == subject and h.get("parent")
           and key(h["parent"]) != subject for h in claims):
        return Resolution("simplify", "missing_distinction", True)
    if choice is None and not verified_unit and not (form == "activity" and subject in _ROOTS):
        return Resolution("simplify", "missing_unit_review", True)
    return result
