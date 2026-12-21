"""Resolve proposition identity in one permitted owner-scoped inventory.

The result binds meaning, never evidence roles or votes. Only the preparer may
supply verified term IDs, public-name pairs and authenticated review bridges.
"""
import re
from collections import defaultdict

from .. import public_names
from . import diagnosticity, subjects
from .claims import alias_key, require_text

VERSION = "claim-merging-1"


def _scope(target):
    return (target["type"], target["relationship"], target.get("action", ""),
            target.get("status", "unknown"), target.get("qualifier", ""))


def pooled_readings(role_maps):
    """Return agreed per-ID roles and all conflicting alternatives for audit."""
    by_id = defaultdict(set)
    for mapping in role_maps:
        for evidence_id, role in mapping.items():
            require_text(evidence_id)
            if role not in diagnosticity.ROLES:
                raise ValueError("Unknown evidence role")
            by_id[evidence_id].add(role)
    agreed = {}
    conflicts = {}
    for evidence_id, roles in by_id.items():
        if len(roles) == 1:
            agreed[evidence_id], = roles
        else:
            conflicts[evidence_id] = sorted(roles)
    return agreed, conflicts


def review_bridge(source, review):
    """Extract a same-proposition alias from an authenticated typed activity review.

    A reviewer can examine another relationship or suggest a broader subject.
    Neither alone asserts that the input hypothesis is equivalent. An explicit
    enjoyment reading can name the equivalent *interest* as a separate proposition.
    """
    if (source.get("type") != "activity" or review.get("form") != "activity"
            or review.get("tier") != "independent" or review.get("scope_reason")
            or review.get("relation") == "unsupported"):
        return None
    hashes = [review.get(field, "") for field in ("request_sha256", "response_sha256")]
    if any(not isinstance(h, str) or not re.fullmatch("[0-9a-f]{64}", h) for h in hashes):
        return None
    target = dict(review["target"])
    owners = {obj["owner"] for obj in (source, target, review) if "owner" in obj}
    if len(owners) > 1:
        raise ValueError("Review belongs to another inventory")
    if owners:
        target["owner"], = owners
    if (source["relationship"] == "interest" and target["relationship"] == "experience"
            and review.get("enjoyment_roles")):
        target.update(relationship="interest", action="")
    if _scope(source) != _scope(target):
        return None
    subject = review.get("subject")
    if not isinstance(subject, dict) or subject.get("unit") not in subjects.UNITS["activity"]:
        return None
    # Exclude the parent from hints. A switch to a parent is generalization,
    # and evidence for the child needs a separate reading against that parent.
    display, reason = subjects.resolve("activity", subject, [{"type": "activity", "term": source["term"]}])
    if reason or alias_key(display) != alias_key(target["term"]):
        return None
    # The surface resolver also governs card phrasing. Restrict merge identity
    # to case/spacing plus the explicitly declared role and its optional article.
    variants = {alias_key(display), alias_key(subject["term"])}
    if subject["unit"] == "instrument":
        variants.add("playing the " + alias_key(subject["term"]))
    if alias_key(source["term"]) not in variants:
        return None
    return (source, target, ":".join(hashes))


class ClaimIdentityIndex:
    """One-pass alias resolution using shared term IDs and local review witnesses."""

    def __init__(self, targets, *, bridges=(), store=None, owner=None):
        self.store, self.owner = store, owner
        self.names = public_names.Index()
        self.destinations = defaultdict(dict)
        for target in targets:
            if target.get("owner", self.owner) != self.owner:
                raise ValueError("Target belongs to another inventory")
            # Only an explicitly supplied translation is a bilingual identity.
            # A parenthetical fragment inside ordinary evidence is untrusted text.
            name = target.get("public_name")
            if isinstance(name, dict):
                pair = public_names.pair(name)
                if pair and alias_key(target["term"]) in {alias_key(s) for s in pair.variants()}:
                    self.names.add(target["type"], pair)
        for source, target, witness in bridges:
            require_text(witness)
            if _scope(source) != _scope(target):
                raise ValueError("Cannot alias different proposition scopes")
            a, _, source_method = self._base(source)
            b, dest, dest_method = self._base(target)
            if a == b or "ambiguous_alias" in (source_method, dest_method):
                continue
            if a[-2] == "term_id" and b[-2] == "term_id":
                continue  # Distinct known entities require a catalogue correction.
            if a[-2] == "term_id":
                # Keep the existing stable identity as destination.
                b, a = a, b
                _, dest, _ = self._base(source)
            choices = self.destinations[a]
            if b not in choices or witness < choices[b][1]:
                choices[b] = (dest, witness)

    def _base(self, target):
        scope = _scope(target)
        label = target["term"]
        normalized = alias_key(label)
        if target.get("owner", self.owner) != self.owner:
            raise ValueError("Target belongs to another inventory")
        term_id = target.get("term_id")
        if self.store is not None:
            ids = [i for i in self.store.candidates(label, owner=self.owner)
                   if self.store.term(i)["kind"] == target["type"]]
            if term_id is not None and term_id not in ids:
                raise ValueError("Term ID is outside the matching typed aliases")
            if not term_id and len(ids) > 1:
                return (*scope, "label", normalized), target, "ambiguous_alias"
            if ids:
                term_id = term_id or ids[0]
                target = dict(target, term=self.store.term(term_id)["label"], term_id=term_id)
        if term_id is not None:
            require_text(term_id)
            return (*scope, "term_id", term_id), target, "verified_term_id"
        name = self.names.resolve(scope[0], label)
        if name:
            return (*scope, "label", alias_key(name.display)), dict(target, term=name.display), "verified_public_name"
        if self.names.ambiguous(scope[0], label):
            return (*scope, "label", normalized), target, "ambiguous_alias"
        return (*scope, "label", normalized), target, "exact_typed_wording"

    def resolve(self, target, *, occurrence=None):
        """Return (key, display target, reason). Unknown collisions need an occurrence ID."""
        key, canonical, reason = self._base(target)
        destinations = self.destinations.get(key, {})
        if reason == "ambiguous_alias" or len(destinations) > 1:
            require_text(occurrence)
            return (*key, "unresolved", occurrence), canonical, "ambiguous_alias"
        if destinations:
            dest, (display, witness) = next(iter(destinations.items()))
            # Do not build an equivalence chain from individually scoped reviews.
            if dest not in self.destinations:
                return dest, display, "reviewed_alias " + witness
        return key, canonical, reason
