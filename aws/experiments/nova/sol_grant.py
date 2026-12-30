"""In-memory Sol authorization for one source of one immutable import.

Only a trusted server host constructs this object, after an explicit choice.
Never deserialize it from a client or convert a Nova, artwork or OAuth receipt.
No authority, release or storage is provided here. Both callbacks must consult
trusted live state on every check, including retrieval and result delivery.
"""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
import re
from time import time
from uuid import UUID


PRIVATE = "private_source_clarification"
FITNESS = "fitness_review"
_CALENDARS = ("apple_calendar", "google_calendar", "outlook_calendar")


def _fields(value):
    if type(value) not in (set, frozenset):
        raise ValueError("invalid Sol fields")
    names = frozenset(value)
    if not names or not all(type(s) is str and re.fullmatch(r"[a-z][a-z0-9_]*", s)
                            for s in names):
        raise ValueError("invalid Sol fields")
    return names


def _identifier(value):
    return type(value) is str and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.:=-]*", value))


@dataclass(frozen=True, slots=True, kw_only=True, repr=False)
class SolGrant:
    """A host-bound guard, never a bearer token.

    released(grant) checks the current source, purpose, processor, model,
    policy, fields, region and retention against live release approvals,
    including source-specific requirements and the actual reader route.
    CLI means an explicitly approved private evaluation only.

    current(grant) checks the complete, unchanged consent record for this
    grant ID and policy, the active owner, source and import revision, and
    withdrawal. Comparing just the ID or checking membership is insufficient.
    Use the exact record for both callbacks, with no defaults for missing data.
    A host must also validate and project the actual fields before submission.
    """
    owner: str
    source: str
    revision: str
    purpose: str
    transport: str
    fields: frozenset[str]
    region: str
    retention_seconds: int | None  # CLI can use the operator's account settings.
    grant_id: str
    expires_at: float  # exclusive UTC Unix timestamp
    current: Callable[[SolGrant], bool] = field(compare=False)
    released: Callable[[SolGrant], bool] = field(compare=False)

    def __post_init__(self):
        if not (type(self.owner) is str and str(UUID(self.owner)) == self.owner and UUID(self.owner).int
                and _identifier(self.grant_id) and _identifier(self.revision)
                and type(self.source) is str and self.source in (*_CALENDARS, "location", "health")
                and type(self.purpose) is str
                and self.purpose == (FITNESS if self.source == "health" else PRIVATE)
                and type(self.transport) is str and self.transport in ("api", "cli")
                and type(self.region) is str
                and (self.region == "US" or (self.transport == "cli" and self.region == "global"))
                and ((type(self.retention_seconds) is int and self.retention_seconds >= 0)
                     or (self.transport == "cli" and self.retention_seconds is None))
                and type(self.expires_at) in (float, int) and 0 < self.expires_at < 253402300800
                and callable(self.current) and callable(self.released)):
            raise ValueError("invalid Sol grant")
        object.__setattr__(self, "fields", _fields(self.fields))

    @property
    def model(self):
        return "gpt-6.2-sol"

    @property
    def processor(self):
        return "openai-responses" if self.transport == "api" else "openai-signed-in-cli"

    @property
    def policy(self):
        return ("sol-source-review-api-v1" if self.transport == "api"
                else "sol-private-evaluation-cli-v1")

    def __call__(self) -> bool:
        """No cached decisions. Check expiry again after the host lookups."""
        try:
            return (time() < self.expires_at and self.released(self) is True
                    and self.current(self) is True and time() < self.expires_at)
        except Exception:
            return False

    def permits(self, *, owner, source, revision, purpose, transport, fields) -> bool:
        """Bind the live checks to the actual source request, including its field set."""
        requested = (owner, source, revision, purpose, transport)
        try:
            return (all(type(v) is str for v in requested)
                    and requested == (self.owner, self.source, self.revision, self.purpose, self.transport)
                    and _fields(fields) == self.fields and self())
        except ValueError:
            return False
