"""Align two frozen private inventories after unblinding, without any model calls."""
from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
import re

from written_ontology.question_concepts import proposition
from written_ontology.sol_questions import _norm

_EXACT, _SUBJECT, _QUALIFIER = 3, 2, 1


@dataclass(frozen=True)
class _Item:
    ref: str
    exact: tuple
    kind: tuple
    subject: tuple
    citations: frozenset

    def keys(self):
        yield "exact", self.exact
        yield "subject", self.kind, self.subject
        for ref in self.citations:
            yield "cite", ref


def _items(rows, side, cards):
    result = {}
    for number, row in enumerate(rows, 1):
        ref = row.get("id") or f"{side}-{number}"
        if ref in result:
            raise ValueError("Duplicate comparison ID")
        text = _norm(row["question" if cards else "label"])
        if not text:
            raise ValueError("Missing comparison text")
        if cards:
            action, subject = proposition(text)
            kind = (row.get("intent"), action)
            exact = (text,)
        else:
            kind = (_norm(row["kind"]),)
            exact = (*kind, text)
            subject = text
            if kind == ("interest",):
                subject = re.sub(r"^(?:interest in|interested in|curious about|enjoys|likes) ", "", text)
        # Keep significant punctuation (C++, C#), qualifiers and word order.
        words = tuple(re.sub(r"[-‐‑]", " ", subject).split())
        ids = row.get("evidence_ids" if cards else "ids", ())
        if isinstance(ids, str):
            raise ValueError("Expected a list of citations")
        result[ref] = _Item(ref, exact, kind, words, frozenset(ids))
    return result


def _strength(a, b, shared, cards):
    if a.exact == b.exact:
        return _EXACT
    if a.kind != b.kind or not a.subject or not b.subject:
        return 0
    if a.subject == b.subject:
        return _SUBJECT
    # Only suggest a possible change of scope with an actual shared citation.
    # Keep different names, visits and experience questions separate.
    if not shared or (cards and a.kind not in {
            ("activity_preference", "preference"), ("concept_preference", "preference")}):
        return 0
    narrow, broad = sorted((a.subject, b.subject), key=len, reverse=True)
    if len(narrow) != len(broad) + 1:
        return 0
    return _QUALIFIER if narrow[1:] == broad or narrow[:-1] == broad else 0


def compare(old, new, *, cards=False):
    """Return one row per pair plus every unpaired item, in input order.

    'same' refers only to normalized label + kind, or normalized question text.
    Confidence, explanation and citations may still differ. 'changed' is a
    possible rewording for human inspection, never an equivalence or authority
    to reuse an answer. 'related' lists opposite-side IDs sharing citations,
    including split/merge candidates. The shared count is for the pair only.
    Missing IDs use one-based old-N/new-N references.
    """
    before = _items(old, "old", cards)
    after = _items(new, "new", cards)
    index = defaultdict(list)
    for b in after.values():
        for key in b.keys():
            index[key].append(b)

    related_old, related_new = defaultdict(list), defaultdict(list)
    candidates = []
    for a in before.values():
        peers = {b for key in a.keys() for b in index.get(key, ())}
        for b in peers:
            shared = len(a.citations & b.citations)
            if shared:
                related_old[a.ref].append((-shared, b.ref))
                related_new[b.ref].append((-shared, a.ref))
            strength = _strength(a, b, shared, cards)
            if strength:
                candidates.append((strength, shared, a.ref, b.ref))

    # Reserve exact pairs first. Never present one of several equally strong
    # rewordings as a unique before/after change just because it sorted first.
    pairs, taken = {}, set()
    candidates.sort(key=lambda c: (-c[0], -c[1], c[2], c[3]))
    for strength, shared, left, right in candidates:
        if strength == _EXACT and left not in pairs and right not in taken:
            pairs[left] = ("same", right, shared)
            taken.add(right)

    by_old, by_new = defaultdict(list), defaultdict(list)
    for strength, shared, left, right in candidates:
        if left not in pairs and right not in taken:
            by_old[left].append((strength, shared, right))
            by_new[right].append((strength, shared, left))

    def strongest(choices):
        if len(choices) == 1 or choices[0][:2] != choices[1][:2]:
            return choices[0][2]
        return None

    for left, choices in by_old.items():
        right = strongest(choices)
        if right is not None and strongest(by_new[right]) == left:
            pairs[left] = ("changed", right, choices[0][1])
            taken.add(right)

    results = []
    for left in before:
        status, right, shared = pairs.get(left, ("previous", None, 0))
        related = [] if right is not None else [ref for _, ref in sorted(related_old[left])]
        results.append(dict(status=status, old_id=left, new_id=right, shared=shared, related=related))
    for right in after:
        if right not in taken:
            results.append(dict(status="new", old_id=None, new_id=right, shared=0,
                                related=[ref for _, ref in sorted(related_new[right])]))
    return results
