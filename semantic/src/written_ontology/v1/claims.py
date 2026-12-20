"""A proposition outlives its wording, current evidence and model revision."""

from dataclasses import asdict, dataclass
from functools import cached_property
from hashlib import sha256
import json
from types import MappingProxyType
import unicodedata

from .catalogue import ACTIONS, INTERNAL, RELATIONSHIPS


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def digest(value):
    return sha256(encode(value).encode()).hexdigest()


def require_text(*values):
    if any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in values):
        raise ValueError("Expected nonempty text without surrounding whitespace")


def alias_key(label):
    """Do not erase punctuation, diacritics or script. C and C++ must stay distinct."""
    require_text(label)
    return " ".join(unicodedata.normalize("NFC", label).casefold().split())


@dataclass(frozen=True)
class Proposition:
    term: str
    relationship: str
    action: str = ""
    status: str = "unknown"
    qualifier: str = ""  # Trusted, stable scope ID, e.g. a role or the individual pet.

    def __post_init__(self):
        require_text(self.term, self.relationship)
        if self.relationship not in (*RELATIONSHIPS, "pet_ownership"):
            raise ValueError("Unknown relationship")
        if self.status not in ("current", "former", "unknown"):
            raise ValueError("Unknown temporal status")
        for v in (self.action, self.qualifier):
            if v != "":
                require_text(v)
        if (self.relationship == "experience") != bool(self.action):
            raise ValueError("Exactly Experience requires an action")

    def key(self, owner):
        require_text(owner)
        return digest(["proposition-1", owner, asdict(self)])

    def validate(self, kind, metadata):
        if self.action and self.action not in ACTIONS.get(kind, ()):
            raise ValueError("Experience action does not apply to this type")
        if self.relationship == "pet_ownership" and (
            kind != "object" or "Animal" not in metadata["subtypes"]
        ):
            raise ValueError("Only pets have an ownership relationship")

    def internal(self):
        return self.relationship in INTERNAL


@dataclass(frozen=True)
class Evidence:
    """A permitted observation after source preparation, never raw app data."""

    id: str
    source: str
    action: str
    context: str
    date: str | None = None  # Permit partial dates and ranges without inventing precision.
    event: str | None = None  # One underlying decision may span several sources.

    def __post_init__(self):
        require_text(self.id, self.source, self.action, self.context)
        for value in (self.date, self.event):
            if value is not None:
                require_text(value)


@dataclass(frozen=True, init=False)
class Packet:
    """One exact, owner-scoped input. Authorization belongs to the caller upstream."""

    owner: str
    model: str
    synthetic: bool
    records: tuple[Evidence, ...]

    def __init__(self, owner, model, rows, *, allowed_sources, synthetic):
        """Fail closed on a bad packet. Filtering after the model call would change its context."""
        require_text(owner, model)
        if not isinstance(allowed_sources, (set, frozenset)) or type(synthetic) is not bool:
            raise ValueError("Pass the current permitted sources and dataset explicitly")
        unique = {}
        for row in rows:
            if not isinstance(row, dict) or not row.keys() <= {
                "id", "source", "action", "context", "date", "event", "owner", "synthetic",
                "excluded", "hidden", "revoked",
            }:
                raise ValueError("Expected only prepared evidence fields")
            if (row.get("owner") != owner or not isinstance(row.get("source"), str)
                    or row["source"] not in allowed_sources
                    or row.get("synthetic") is not synthetic
                    or any(row.get(k, False) is not False for k in ("excluded", "hidden", "revoked"))):
                raise ValueError("Ineligible observation or mismatched owner or dataset")
            item = Evidence(**{k: row.get(k) for k in Evidence.__dataclass_fields__})
            if unique.setdefault(item.id, item) != item:
                raise ValueError("Conflicting evidence for one ID")
        if not unique:
            raise ValueError("An evidence packet needs eligible observations")
        object.__setattr__(self, "owner", owner)
        object.__setattr__(self, "model", model)
        object.__setattr__(self, "synthetic", synthetic)
        object.__setattr__(self, "records", tuple(unique.values()))

    @cached_property
    def fingerprint(self):
        return digest(asdict(self))

    @cached_property
    def sources(self):
        return tuple(sorted({r.source for r in self.records}))

    @cached_property
    def _index(self):
        return MappingProxyType({r.id: r for r in self.records})

    def cited(self, ids):
        if not isinstance(ids, (list, tuple)) or not ids:
            raise ValueError("Supply a nonempty list of citations")
        require_text(*ids)
        if len(set(ids)) != len(ids) or any(i not in self._index for i in ids):
            raise ValueError("Duplicate citation or evidence outside this packet")
        return [self._index[i] for i in ids]
