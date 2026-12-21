"""Term facts only. Neither an inverse lookup nor a graph path is a new observation."""

import json
import re

from .catalogue import CREDITS, LINKS, ROLES, SPECIALIZATIONS


SCHEMA = """
CREATE TABLE IF NOT EXISTS term_links (
    source TEXT NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
    relation TEXT NOT NULL,
    target TEXT NOT NULL REFERENCES terms(id) ON DELETE CASCADE,
    role TEXT NOT NULL,
    context TEXT NOT NULL,
    verified INTEGER NOT NULL CHECK (verified IN (0,1)),
    PRIMARY KEY (source, relation, target, role, context),
    CHECK (source <> target)
) WITHOUT ROWID;
CREATE INDEX IF NOT EXISTS term_links_reverse ON term_links(target, relation);
CREATE VIEW IF NOT EXISTS shared_links AS
    SELECT l.* FROM term_links l
    JOIN terms s ON s.id = l.source AND s.shared = 1
    JOIN terms t ON t.id = l.target AND t.shared = 1
    WHERE l.verified = 1;
"""

_HIERARCHIES = {"is_a_type_of", "is_part_of", "is_a_member_of", "located_in"}
_SPECIALIZATIONS = {
    "Instrument": ("object", "Musical instrument"),
    "Beverage": ("object", "Beverage"),
    "Genre": ("concept", "Genre"),
    "Literary genre": ("concept", "Genre"),
    "Dance genre": ("concept", "Genre"),
    "Language": ("concept", "Language"),
    "Academic discipline": ("concept", "Discipline"),
    "Cause": ("concept", "Cause"),
}


def _term(db, term_id):
    row = db.execute("SELECT kind, metadata FROM terms WHERE id=?", (term_id,)).fetchone()
    if row is None:
        raise ValueError("Unknown term in link")
    return row[0], json.loads(row[1])


def _valid(relation, source, target, role):
    """Check structure only. A contextual reviewer must establish the fact."""
    left, a = source
    right, b = target
    subtypes = set(b.get("subtypes", ()))
    if relation == "is_a_type_of":
        return left == right and left in {"activity", "concept", "object"} and not role
    if relation == "is_part_of":
        return not role and ((left == right and left != "person")
                             or (left in {"group", "place"} and right == "organization"))
    if relation == "is_a_member_of":
        return not role and ((left in {"person", "group", "organization"} and right in {"group", "organization"})
                             or left == right == "character")
    if relation == "credited_to":
        return left in {"work", "object"} and right in {"person", "group", "organization"} and role in CREDITS
    if relation == "performed_by":
        return left in {"work", "character"} and right in {"person", "group"} and not role
    if relation == "appears_in":
        return right == "work" and (
            (left == "character" and not role) or
            (left == "work" and "Musical composition" in a.get("subtypes", ())
             and role in {"original_soundtrack", "pre_existing_music"}))
    if relation == "classified_as":
        return right == "concept" and bool(subtypes & {"Genre", "Style"}) and not role
    if relation == "about":
        return left == "work" and not role
    if relation == "geographic_cultural_link":
        return ((right == "place" and role == "origin") or
                (right == "concept" and role == "cultural_association"
                 and bool(subtypes & {"Culture", "Subculture"})))
    if relation == "located_in":
        return left in {"place", "event"} and right == "place" and not role
    if relation == "uses":
        return left == "activity" and right == "object" and not role
    if relation == "specializes_in":
        if left == "person":
            ceilings = {re.sub(r"[^a-z]+", "_", k.lower()): ROLES[k] for k in a.get("roles", {})}
            ceiling = ceilings.get(role)
        elif left in {"organization", "work"} and not role:
            # Genre has a dedicated Classified as edge. Platform is an attribute.
            return any(SPECIALIZATIONS.get(s) not in (None, "Genre", "Mobile or console")
                       for s in a["subtypes"])
        else:
            return left in {"group", "activity"} and not role
        if ceiling in _SPECIALIZATIONS:
            kind, subtype = _SPECIALIZATIONS[ceiling]
            return right == kind and subtype in subtypes
        if ceiling == "Sport or activity":
            return right == "activity" or (right == "work" and "Interactive work" in subtypes)
        return ceiling not in (None, "Mobile or console")
    return False


def _walk(view):
    # UNION collapses every alternate path to the same ancestor.
    return f"""
        WITH RECURSIVE path(id) AS (
            VALUES (:target)
            UNION
            SELECT l.target FROM {view} l JOIN path p ON p.id = l.source
            WHERE l.relation = :relation AND l.verified = 1
        ) SELECT id FROM path WHERE id <> :target
    """


def link(db, source, relation, target, *, role="", context="", verified=False):
    """Propose a fact, or activate it after review. Context identifies a public
    qualification (e.g. a portrayal or membership period), never a user's data.
    Repeating a proposal cannot undo verification.
    """
    if (not all(isinstance(v, str) and v and v == v.strip() for v in (source, target))
            or not isinstance(role, str) or not isinstance(context, str)
            or not isinstance(verified, bool) or source == target or relation not in LINKS):
        raise ValueError("Invalid term link")
    a, b = _term(db, source), _term(db, target)
    if not _valid(relation, a, b, role):
        raise ValueError("Incompatible terms or role for link")
    # Check and write atomically, including verified facts currently hidden by
    # a term's provisional status. Restoring a term cannot introduce a cycle.
    guard = "1"
    if verified and relation in _HIERARCHIES:
        guard = f":source NOT IN ({_walk('term_links')})"
    result = db.execute(f"""
        INSERT INTO term_links (source, relation, target, role, context, verified)
        SELECT :source, :relation, :target, :role, :context, :verified WHERE {guard}
        ON CONFLICT DO UPDATE SET verified = max(verified, excluded.verified)
    """, dict(source=source, relation=relation, target=target, role=role,
              context=" ".join(context.split()), verified=verified))
    if not result.rowcount:
        raise ValueError("Cyclic term link")


def revoke(db, source, relation, target, *, role="", context=""):
    """Return one fact to provisional review without removing its identity."""
    db.execute("""UPDATE term_links SET verified=0
                  WHERE source=? AND relation=? AND target=? AND role=? AND context=?""",
               (source, relation, target, role, " ".join(context.split())))


def neighbors(db, term_id, *, inverse=False):
    """Scan outgoing or incoming links. Keep the original fact orientation."""
    column = "target" if inverse else "source"
    fields = ("source", "relation", "target", "role", "context")
    rows = db.execute(f"""SELECT source, relation, target, role, context
                         FROM shared_links WHERE {column}=?
                         ORDER BY source, relation, target, role, context""", (term_id,))
    direction = "inverse" if inverse else "forward"
    return [dict(zip(fields, row), weight_key=(*row, direction)) for row in rows]


def ancestors(db, term_id):
    """Return each verified categorical ancestor exactly once, in stable order."""
    sql = _walk("shared_links") + " ORDER BY id"
    return [row[0] for row in db.execute(sql, dict(target=term_id, relation="is_a_type_of"))]
