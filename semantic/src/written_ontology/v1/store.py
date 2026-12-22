"""Local ontology store. Callers supply reviewed catalogue IDs, never model-generated keys."""

from dataclasses import asdict
import json
import sqlite3

from . import diagnosticity, links
from .catalogue import DIMENSIONS, INTERNAL, LEVELS, VERSION, card_identity_supported, validate_term
from .claims import Packet, Proposition, alias_key, digest, encode, require_text


_SCHEMA = """
CREATE TABLE IF NOT EXISTS config (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), version TEXT, synthetic INTEGER
);
CREATE TABLE IF NOT EXISTS terms (
    id TEXT PRIMARY KEY, kind TEXT NOT NULL, label TEXT NOT NULL, metadata TEXT NOT NULL,
    seed INTEGER NOT NULL, shared INTEGER NOT NULL, admitted_at_threshold INTEGER
);
CREATE TABLE IF NOT EXISTS aliases (
    normalized TEXT, term TEXT REFERENCES terms(id), original TEXT,
    PRIMARY KEY(normalized, term, original)
);
CREATE TABLE IF NOT EXISTS evidence (
    owner TEXT, id TEXT, observation TEXT NOT NULL, PRIMARY KEY(owner, id)
);
-- Multiple immutable receipts can ask the same proposition in different words.
CREATE TABLE IF NOT EXISTS claims (
    seq INTEGER PRIMARY KEY, receipt TEXT UNIQUE, owner TEXT NOT NULL,
    proposition TEXT NOT NULL, term TEXT REFERENCES terms(id), relationship TEXT,
    snapshot TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS claim_history ON claims(owner, proposition, seq);
-- One immutable prediction per presented receipt. Never reconstruct it after a vote.
CREATE TABLE IF NOT EXISTS score_traces (
    receipt TEXT PRIMARY KEY REFERENCES claims(receipt), snapshot TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS feedback (
    seq INTEGER PRIMARY KEY, event_id TEXT NOT NULL, owner TEXT NOT NULL,
    receipt TEXT REFERENCES claims(receipt), response TEXT NOT NULL,
    recorded_at TEXT DEFAULT CURRENT_TIMESTAMP, UNIQUE(owner, event_id)
);
CREATE INDEX IF NOT EXISTS receipt_history ON feedback(receipt, seq);
-- A dismissal changes relevance. Visibility and truth are independent histories.
CREATE VIEW IF NOT EXISTS latest_feedback AS
    SELECT * FROM (
      SELECT f.*, c.term, c.relationship, c.proposition, c.snapshot,
        row_number() OVER (
          PARTITION BY f.owner, c.proposition, f.response IN ('hide','restore')
          ORDER BY f.seq DESC
        ) AS position
      FROM feedback f JOIN claims c USING(receipt, owner)
    ) WHERE position=1;
CREATE VIEW IF NOT EXISTS labels AS
    SELECT f.* FROM latest_feedback f
    WHERE f.response IN ('true','false','neutral') AND NOT EXISTS (
      SELECT 1 FROM latest_feedback v WHERE v.proposition=f.proposition
        AND v.owner=f.owner AND v.response='hide'
    );
"""


class Store:
    """One trusted local process. The in-memory default writes no profile to disk."""

    def __init__(self, path=":memory:", *, synthetic: bool, threshold=2):
        if type(synthetic) is not bool or type(threshold) is not int or threshold < 2:
            raise ValueError("Expected an explicit dataset and at least two independent users")
        self.threshold = threshold
        self.synthetic = synthetic
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        try:
            self.db.execute("PRAGMA foreign_keys=ON")
            existing = {r[0] for r in self.db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if existing:
                if "config" not in existing or self.db.execute(
                    "SELECT 1 FROM config WHERE singleton=1 AND version=? AND synthetic=?",
                    (VERSION, synthetic),
                ).fetchone() is None:
                    raise ValueError("Wrong ontology version or dataset")
            self.db.executescript(_SCHEMA + links.SCHEMA)
            with self.db:
                self.db.execute("INSERT OR IGNORE INTO config VALUES(1,?,?)", (VERSION, synthetic))
        except Exception:
            self.db.close()
            raise

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.db.close()

    def term(self, term_id):
        require_text(term_id)
        row = self.db.execute("SELECT * FROM terms WHERE id=?", (term_id,)).fetchone()
        if row is None:
            raise ValueError("Unknown term")
        return dict(dict(row), metadata=json.loads(row["metadata"]))

    def register(self, term_id, kind, label, *, domains=(), subtypes=(), roles=None,
                 aliases=(), seed=False):
        """Register one trusted identity. Unseeded Concepts require independent confirmations."""
        require_text(term_id, label)
        roles = {} if roles is None else roles
        validate_term(kind, domains, subtypes, roles)
        if type(seed) is not bool or not isinstance(aliases, (list, tuple)):
            raise ValueError("Expected explicit seed flag and list of aliases")
        metadata = encode(dict(domains=sorted(domains), subtypes=sorted(subtypes),
                               roles={k: sorted(v) for k, v in roles.items()}))
        with self.db:
            self.db.execute("INSERT OR IGNORE INTO terms VALUES(?,?,?,?,?,?,NULL)",
                            (term_id, kind, label, metadata, seed, seed or kind != "concept"))
            row = self.term(term_id)
            if (row["kind"], row["label"], encode(row["metadata"]), row["seed"]) != (
                kind, label, metadata, seed
            ):
                raise ValueError("Reusing a term ID with different attributes requires review")
            self.db.executemany("INSERT OR IGNORE INTO aliases VALUES(?,?,?)",
                                ((alias_key(a), term_id, a) for a in (label, *aliases)))

    def candidates(self, label, *, owner=None):
        """Only verified aliases. A collision returns all matches and leaves resolution open."""
        return [r[0] for r in self.db.execute("""
            SELECT DISTINCT a.term FROM aliases a JOIN terms t ON t.id=a.term
            WHERE a.normalized=? AND (t.shared=1 OR EXISTS (
              SELECT 1 FROM claims c WHERE c.term=t.id AND c.owner=?
            )) ORDER BY a.term""", (alias_key(label), owner))]

    def record(self, packet: Packet, claim: Proposition, ids, *, reason, basis="inferred",
               confidence="tentative", discovery="independent", question="", value="",
               alternative="", policy="local-1", requires=(), dimensions=None, favorite=None,
               detail_of=None, readings=None, scope="standalone", survives=None):
        """Store the exact basis for a private review. No inference is a user response.

        The question and its conversational value are optional. Prerequisites are
        proposition IDs in this person's inventory. Any explicit Yes suffices.
        """
        if not isinstance(packet, Packet) or packet.synthetic != self.synthetic:
            raise ValueError("Mismatch between packet and store")
        term = self.term(claim.term)
        claim.validate(term["kind"], term["metadata"])
        require_text(reason, policy)
        if (basis not in ("observed", "reported", "inferred")
                or discovery not in ("independent", "assisted")
                or confidence not in ("tentative", "supported")):
            raise ValueError("Invalid claim provenance")
        if not isinstance(requires, (list, tuple)) or not isinstance(alternative, str):
            raise ValueError("Invalid claim context")
        if question or value or requires:
            require_text(question, value, *requires)
            if term["kind"] == "character" or claim.internal():
                raise ValueError("Internal claims cannot generate cards")
        elif question != "" or value != "":
            raise ValueError("Missing question or purpose")
        if claim.action == "lived_in" and basis != "reported":
            raise ValueError("Residence requires an explicit statement")
        if favorite is not None and (
            type(favorite) is not bool or basis != "reported" or claim.relationship != "interest"
        ):
            raise ValueError("Favorite requires an explicit report about this interest")
        dimensions = {} if dimensions is None else dimensions
        if not isinstance(dimensions, dict) or any(
            k not in DIMENSIONS or v not in LEVELS for k, v in dimensions.items()
        ):
            raise ValueError("Unknown evidence dimension or level")
        cited = packet.cited(ids)
        owner = packet.owner
        key = claim.key(owner)
        if scope != "standalone" and (scope not in ("detail", "incidental") or question):
            raise ValueError("Only standalone subjects can have questions")
        for prerequisite in requires:
            if prerequisite == key or not self.db.execute(
                "SELECT 1 FROM claims WHERE owner=? AND proposition=?", (owner, prerequisite)
            ).fetchone():
                raise ValueError("Invalid or foreign prerequisite")
        snapshot = dict(claim=asdict(claim), label=term["label"], kind=term["kind"],
                        model=packet.model, ontology=VERSION, policy=policy,
                        packet=packet.fingerprint, ids=sorted(ids), reason=reason,
                        input_sources=packet.sources, favorite=favorite,
                        dimensions={d: dimensions.get(d, "unknown") for d in DIMENSIONS},
                        discovery=discovery, basis=basis, confidence=confidence,
                        question=question, value=value, alternative=alternative,
                        requires=sorted(set(requires)))
        if scope != "standalone":
            snapshot["scope"] = scope
        if survives is not None:
            if type(survives) is not bool:
                raise ValueError("Invalid alternative explanation assessment")
            snapshot["survives"] = survives
        if readings is not None:
            # Bind roles to the exact proposition, including negative observations.
            # Preserve the legacy receipt when the caller has no contextual review.
            snapshot["readings"] = diagnosticity.roles_for(
                [asdict(r) for r in cited], term["kind"], claim.relationship, claim.action,
                readings=readings)
        if detail_of is not None:
            from .cards import check_detail
            check_detail(self, owner, detail_of, snapshot, cited)
            snapshot["detail_of"] = detail_of
        receipt = digest([key, snapshot])
        with self.db:
            for row in cited:
                data = encode(asdict(row))
                self.db.execute("INSERT OR IGNORE INTO evidence VALUES(?,?,?)", (owner, row.id, data))
                stored = self.db.execute("SELECT observation FROM evidence WHERE owner=? AND id=?",
                                         (owner, row.id)).fetchone()
                if stored[0] != data:
                    raise ValueError("Changed observation needs a new evidence ID")
            self.db.execute("""
                INSERT OR IGNORE INTO claims(receipt,owner,proposition,term,relationship,snapshot)
                VALUES(?,?,?,?,?,?)""",
                (receipt, owner, key, claim.term, claim.relationship, encode(snapshot)))
        return receipt

    def inspect(self, owner, receipt):
        """Owner-scoped trace to the exact evidence for this version of the claim."""
        require_text(owner, receipt)
        row = self.db.execute("SELECT * FROM claims WHERE owner=? AND receipt=?",
                              (owner, receipt)).fetchone()
        if row is None:
            raise ValueError("Unknown claim receipt")
        snapshot = json.loads(row["snapshot"])
        evidence = [json.loads(r[0]) for r in self.db.execute("""
            SELECT observation FROM evidence WHERE owner=? AND id IN
            (SELECT value FROM json_each(?)) ORDER BY id""", (owner, encode(snapshot["ids"])))]
        if len(evidence) != len(snapshot["ids"]):
            raise ValueError("Incomplete evidence trace")
        return dict(snapshot, receipt=receipt, key=row["proposition"], evidence=evidence)

    def _admission(self, term_id):
        term = self.term(term_id)
        if term["seed"] or term["kind"] != "concept":
            return
        # Hiding a previously admitted confirmation is not a withdrawal. No hidden
        # content can contribute to training or to a new admission.
        view = "latest_feedback" if term["shared"] else "labels"
        count = self.db.execute(f"""
            SELECT count(DISTINCT owner) FROM {view}
            WHERE term=? AND relationship='interest' AND response='true'
        """, (term_id,)).fetchone()[0]
        threshold = term["admitted_at_threshold"] or self.threshold
        shared = count >= threshold
        self.db.execute("UPDATE terms SET shared=?, admitted_at_threshold=? WHERE id=?",
                        (shared, threshold if shared else None, term_id))

    def respond(self, owner, receipt, response, *, event_id):
        """Append one explicit decision or correction in local event order. Retries are inert."""
        require_text(owner, receipt, event_id)
        if response not in ("true", "false", "neutral", "withdraw", "hide", "restore"):
            raise ValueError("Unknown response")
        with self.db:
            row = self.db.execute("SELECT * FROM claims WHERE owner=? AND receipt=?",
                                  (owner, receipt)).fetchone()
            if not row or row["relationship"] in INTERNAL:
                raise ValueError("No actionable receipt for that person")
            changed = self.db.execute("""
                INSERT OR IGNORE INTO feedback(event_id,owner,receipt,response) VALUES(?,?,?,?)
            """, (event_id, owner, receipt, response))
            if not changed.rowcount:
                existing = self.db.execute("SELECT receipt,response FROM feedback WHERE owner=? AND event_id=?",
                                           (owner, event_id)).fetchone()
                if tuple(existing) != (receipt, response):
                    raise ValueError("Conflicting retry")
                return
            requires = json.loads(row["snapshot"])["requires"]
            if requires and response in ("true", "false", "neutral"):
                ok = self.db.execute("""
                    SELECT 1 FROM labels WHERE owner=? AND response='true' AND
                    proposition IN (SELECT value FROM json_each(?)) LIMIT 1
                """, (owner, encode(requires))).fetchone()
                if not ok:
                    raise ValueError("The question prerequisite is no longer satisfied")
            self._admission(row["term"])

    def examples(self, owner, *, eligible_packets=()):
        """Unhidden labels. For real data pass only fingerprints cleared by the upstream training policy."""
        require_text(owner)
        if not isinstance(eligible_packets, (tuple, frozenset, set)):
            raise ValueError("Expected approved packet fingerprints")
        for row in self.db.execute("SELECT * FROM labels WHERE owner=? ORDER BY seq", (owner,)):
            snapshot = json.loads(row["snapshot"])
            if not self.synthetic and snapshot["packet"] not in eligible_packets:
                continue
            answer = row["response"]
            yield dict(key=row["proposition"], receipt=row["receipt"], term=row["term"],
                       relationship=row["relationship"], action=snapshot["claim"]["action"],
                       relevant=answer != "neutral", truth={"true": True, "false": False}.get(answer),
                       dimensions=snapshot["dimensions"], synthetic=self.synthetic,
                       evidence=snapshot["ids"], ontology=snapshot["ontology"], policy=snapshot["policy"],
                       model=snapshot["model"], discovery=snapshot["discovery"])

    def review(self, owner, *, include_internal=False):
        """One private entry per proposition, with all supporting receipt references."""
        entries, _, _ = self._inventory(owner, include_internal=include_internal)
        for entry in entries.values():
            if entry["ask"] and entry["kind"] in {"person", "group"}:
                term = self.term(entry["claim"]["term"])
                meta = term["metadata"]
                entry["ask"] = card_identity_supported(entry["kind"], meta["domains"],
                                                       roles=meta["roles"], subtypes=meta["subtypes"])
        return list(entries.values())

    def _inventory(self, owner, *, include_internal):
        """Group current rows and their exact citations in one owner-scoped read."""
        require_text(owner)
        responses = {}
        hidden = set()
        for row in self.db.execute("SELECT * FROM latest_feedback WHERE owner=?", (owner,)):
            key, value = row["proposition"], row["response"]
            if value == "hide":
                hidden.add(key)
            elif value in ("true", "false", "neutral"):
                responses[key] = value
        entries, known = {}, set()
        for row in self.db.execute("""
            SELECT * FROM claims WHERE owner=? AND json_type(snapshot,'$.selection') IS NULL
            ORDER BY seq""", (owner,)):
            known.add(row["proposition"])  # Hidden prerequisites still close dependent cards.
            if (not include_internal and row["relationship"] in INTERNAL) or row["proposition"] in hidden:
                continue
            prior = entries.get(row["proposition"], {})
            snapshot = json.loads(row["snapshot"])
            entry = dict(snapshot, receipts=prior.get("receipts", []), history_ids=prior.get("history_ids", set()),
                         receipt=row["receipt"], key=row["proposition"], answer=responses.get(row["proposition"]))
            entries[row["proposition"]] = entry
            entry["history_ids"].update(snapshot["ids"])
            entry["receipts"].append(row["receipt"])
        ids = {i for entry in entries.values() for i in entry["ids"]}
        sources = {r[0]: json.loads(r[1]) for r in self.db.execute("""
            SELECT id, observation FROM evidence WHERE owner=?
            AND id IN (SELECT value FROM json_each(?))""", (owner, encode(sorted(ids))))}
        citations = {}
        for key, entry in entries.items():
            entry["history_ids"] = sorted(entry["history_ids"])
            records = [sources[i] for i in dict.fromkeys(entry["ids"]) if i in sources]
            if len(records) != len(entry["ids"]):
                raise ValueError("Incomplete evidence trace")
            citations[key] = records
            entry["sources"] = sorted({r["source"] for r in records})
            entry["episodes"] = sorted({r["event"] for r in records if r["event"]})
            entry["unknown_episodes"] = sum(r["event"] is None for r in records)
            entry["ask"] = bool(entry["question"]) and entry["answer"] is None and (
                not entry["requires"] or any(
                    responses.get(key) == "true" and key not in hidden for key in entry["requires"]
                )
            )
        return entries, citations, known

    def interest_support(self, owner, term_id):
        """Current supporting observations, without issuing a claim or manufacturing votes.

        Aggregate unqualified interests only. Keep former interests and role-specific
        qualifiers separate until a caller can establish whether they still apply.
        """
        require_text(owner, term_id)
        target = Proposition(term_id, "interest").key(owner)
        blocked = self.db.execute("""
            SELECT 1 FROM latest_feedback WHERE owner=? AND proposition=?
            AND response IN ('false', 'hide')
        """, (owner, target)).fetchone()
        records, contributors = {}, {}
        for row in ([] if blocked else self.review(owner)):
            claim = row["claim"]
            source = claim["term"]
            if ("scope" in row or claim["relationship"] != "interest" or claim["status"] != "unknown"
                    or claim["qualifier"] or row["answer"] == "false"):
                continue
            if source != term_id and term_id not in links.ancestors(self.db, source):
                continue
            for record in self.inspect(owner, row["receipt"])["evidence"]:
                if not diagnosticity.FACTOR[row.get("readings", {}).get(record["id"], "targeted")]:
                    continue
                records[record["id"]] = record
                contributors.setdefault(record["id"], []).append(row["receipt"])
        return dict(evidence=[records[i] for i in sorted(records)], receipts=contributors,
                    episodes=sorted({r["event"] for r in records.values() if r["event"]}),
                    unknown_episodes=sum(r["event"] is None for r in records.values()))
