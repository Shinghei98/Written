"""Offline claim-level regions. Ordinal evidence support is distinct from calibrated truth.

Inputs are already permitted records and contextual readings for this exact proposition.
Granularity describes the term. It does not stand in for evidence specificity.
The same claim can be scored on one citation or on its whole permitted packet.
"""
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from math import isfinite, nextafter, sqrt
from types import MappingProxyType

from . import diagnosticity
from .catalogue import RELATIONSHIPS
from .claims import digest, require_text

VERSION = "claim-regions-3"
GRANULARITIES = ("broad", "specific", "unknown")
_RELATIONSHIPS = {*RELATIONSHIPS, "pet_ownership"}
_STRENGTH = {"context": 0, "against": 0, "indirect": 1, "targeted": 2, "diagnostic": 3}
_CONFIDENCE = ("unsupported", "weak", "moderate", "strong", "reinforced")


def _check_pattern(pattern):
    if not isinstance(pattern, str) or len(pattern) != 64 or any(c not in "0123456789abcdef" for c in pattern):
        raise ValueError("Expected the pattern from the exact scored exposure")


@dataclass(frozen=True)
class Boundary:
    ask: int = 1
    infer: int = 5

    def __post_init__(self):
        # Five means no score reaches the boundary. Zero means no positive evidence.
        if type(self.ask) is not int or type(self.infer) is not int or not 1 <= self.ask <= 5 or self.infer != 5:
            raise ValueError("Ordinal cutoffs cannot authorize automatic inference")


@dataclass(frozen=True)
class Calibration:
    relationship: str
    score: int
    pattern: str
    sample_count: int
    owner_count: int
    probability: float
    lower: float
    upper: float

    def __post_init__(self):
        _check_pattern(self.pattern)
        if self.relationship not in _RELATIONSHIPS or type(self.score) is not int or not 1 <= self.score <= 4:
            raise ValueError("Unknown calibration cell")
        if (type(self.sample_count) is not int or type(self.owner_count) is not int
                or not 1 <= self.owner_count <= self.sample_count
                or not 0 <= self.lower <= self.probability <= self.upper <= 1):
            raise ValueError("Invalid calibration support or interval")


@dataclass(frozen=True)
class Cutoffs:
    """Versioned policy. Shared by default; can express separately validated scope overrides."""
    boundaries: dict = field(default_factory=lambda: {g: Boundary() for g in GRANULARITIES})
    calibration: tuple[Calibration, ...] = ()
    infer_target: float = .8

    def __post_init__(self):
        if set(self.boundaries) != set(GRANULARITIES) or not all(
                isinstance(b, Boundary) for b in self.boundaries.values()):
            raise ValueError("One boundary is required for each granularity")
        object.__setattr__(self, "boundaries", MappingProxyType(dict(self.boundaries)))
        if (not isinstance(self.calibration, tuple) or not all(isinstance(c, Calibration) for c in self.calibration)
                or len({(c.relationship, c.score, c.pattern) for c in self.calibration}) != len(self.calibration)
                or not .5 < self.infer_target < 1):
            raise ValueError("Invalid empirical cutoffs")

    def cell(self, relationship, score, pattern):
        return next((c for c in self.calibration if (c.relationship, c.score, c.pattern)
                     == (relationship, score, pattern)), None)

    def inference(self, relationship, score, pattern):
        cell = self.cell(relationship, score, pattern)
        if cell and cell.owner_count >= 2:
            if cell.lower >= self.infer_target:
                return True, "confirmed_in_comparable_cases"
            if cell.upper < self.infer_target:
                return False, "low_precision_in_comparable_cases"
        return False, "awaiting_confirmations"

    def to_dict(self):
        return {"version": VERSION, "boundaries": {g: asdict(self.boundaries[g]) for g in GRANULARITIES},
                "calibration": [asdict(c) for c in self.calibration], "infer_target": self.infer_target}

    @classmethod
    def from_dict(cls, row):
        if row.keys() != {"version", "boundaries", "calibration", "infer_target"} or row["version"] != VERSION:
            raise ValueError("Unsupported cutoff artifact")
        return cls({g: Boundary(**b) for g, b in row["boundaries"].items()},
                   tuple(Calibration(**c) for c in row["calibration"]), row["infer_target"])


def decide(records, *, readings, kind, relationship, granularity="unknown", action="",
           can_infer=True, can_ask=True, rival="unknown", independence=None, cutoffs=None):
    """The caller binds records and per-ID roles to the exact reviewed claim.

    Eligibility flags describe what the product can show or infer about *this* subject.
    A review-only detail may have strong evidence. Its eligibility does not reduce that score.
    """
    records = list(records)
    ids = [r["id"] for r in records]
    if not ids or len(ids) != len(set(ids)) or any(
            r.get(f, False) is not False for r in records for f in ("excluded", "revoked", "hidden")):
        raise ValueError("Expected distinct eligible cited records")
    if granularity not in GRANULARITIES or rival not in {"low", "medium", "high", "unknown"}:
        raise ValueError("Unknown granularity or rival strength")
    if independence not in {None, "low", "unknown", "medium", "high"}:
        raise ValueError("Unknown independence assessment")
    if type(can_infer) is not bool or type(can_ask) is not bool:
        raise ValueError("Supply explicit Boolean eligibility flags")
    cutoffs = cutoffs or Cutoffs()
    boundary = cutoffs.boundaries[granularity]
    result = dict(granularity=granularity, cutoffs=asdict(boundary), pattern=None,
                  score=None, confidence="unknown", decision="suppress", roles={},
                  independent_events=None, positive_episode_groups=0, positive_citations_by_episode={},
                  calibrated_probability=None,
                  calibration_sample_count=0, calibration_interval=None, reason="missing_claim_specific_reading")
    if readings is None:
        return result
    roles = diagnosticity.roles_for(records, kind, relationship, action, readings=readings)
    positive = [r for r in records if _STRENGTH[roles[r["id"]]] > 0]
    # Different citations, including cross-source echoes, may describe the same
    # prepared episode. Preserve every citation while crediting the episode once.
    episodes = defaultdict(list)
    for record in positive:
        if episode := diagnosticity.decision_id(record):
            episodes[episode].append(record["id"])
    score = max((_STRENGTH[roles[r["id"]]] for r in positive), default=0)
    independent = None if independence in {"unknown", "low"} else len(episodes)
    if independent is not None and independent >= 2:
        score += 1  # One bounded corroboration bonus, regardless of source volume.
    if score and (rival == "high" or "against" in roles.values()):
        score = max(1, score - 1)
    # Compare like subject types, actions and contextual roles. Individual subjects,
    # owners, evidence IDs, event IDs, wording and row multiplicity never enter the key.
    channels = sorted({(r["source"].casefold(), r["action"].casefold().replace("_", " "), roles[r["id"]])
                       for r in records})
    pattern = digest([VERSION, kind, relationship, action, channels])
    cell = cutoffs.cell(relationship, score, pattern)
    supports_inference, infer_reason = cutoffs.inference(relationship, score, pattern)
    if not positive:
        decision, reason = "suppress", "no_positive_evidence"
    elif can_infer and supports_inference:
        decision, reason = "infer", infer_reason
    elif can_ask and score >= boundary.ask:
        decision = "ask"
        reason = infer_reason if infer_reason == "low_precision_in_comparable_cases" else "at_ask_cutoff"
    elif not can_ask:
        decision, reason = "suppress", "ineligible_for_surface"
    else:
        decision, reason = "suppress", "below_cutoff"
    return dict(result, score=score, pattern=pattern, confidence=_CONFIDENCE[score], decision=decision,
                reason=reason, roles=roles, independent_events=independent, positive_episode_groups=len(episodes),
                positive_citations_by_episode=dict(episodes),
                calibrated_probability=cell.probability if cell else None,
                calibration_sample_count=cell.sample_count if cell else 0,
                calibration_interval=(cell.lower, cell.upper) if cell else None)


def decide_pool(records, *, readings, **options):
    """Score known roles together, retaining unknown citations and structural counterevidence."""
    records = list(records)
    ids = [r["id"] for r in records]
    if not set(readings) <= set(ids):
        raise ValueError("Pooled reading outside this proposition's cited records")
    missing = [key for key in ids if key not in readings]
    if missing:
        options["can_infer"] = False
    # Unrated rows cast no vote. Keep them present so a canceled order or
    # invitation can still invalidate another positive row in the same episode.
    votes = {key: readings.get(key, "context") for key in ids} if readings else None
    result = decide(records, readings=votes, **options)
    if missing:
        result.update(pattern=None, calibrated_probability=None,
                      calibration_sample_count=0, calibration_interval=None)
        result["roles"] = {key: role for key, role in result["roles"].items()
                           if key in readings or role == "against"}
    result["ungraded_evidence_ids"] = missing
    return result


@dataclass(frozen=True)
class Feedback:
    """One matched, independently sampled owner judgment of one scored proposition.

    The caller verifies the signed receipt and copies its exact score and evidence
    pattern into this row. The propensity is the logged selection probability.
    A true/false answer labels truth. Only an explicit question-value judgment labels
    worth_asking. Hidden, skipped, unasked and unanswered claims supply neither label.
    """
    owner: str
    respondent: str
    proposition: str
    receipt: str
    version: str
    score: int
    granularity: str
    probability: float
    relationship: str
    pattern: str
    truth: bool | None = None
    worth_asking: bool | None = None
    can_infer: bool = True
    can_ask: bool = True

    def __post_init__(self):
        _check_pattern(self.pattern)
        require_text(self.owner, self.respondent, self.proposition, self.receipt)
        if self.owner != self.respondent or self.version != VERSION:
            raise ValueError("Expected matching owner judgment and score version")
        if self.granularity not in GRANULARITIES or type(self.score) is not int or not 1 <= self.score <= 4:
            raise ValueError("Only supported, scored propositions can calibrate thresholds")
        if self.relationship not in _RELATIONSHIPS:
            raise ValueError("Bind calibration to the exact proposition's relationship")
        if type(self.probability) not in (int, float) or not 0 < self.probability <= 1:
            raise ValueError("Provide the logged nonzero inclusion probability")
        if any(v is not None and type(v) is not bool for v in (self.truth, self.worth_asking)):
            raise ValueError("Labels are independently true, false or unknown")
        if type(self.can_infer) is not bool or type(self.can_ask) is not bool:
            raise ValueError("Expected eligibility flags")


def _fit(rows, label, candidates, prior, false_positive_cost):
    labeled = [(row, getattr(row, label)) for row in rows if getattr(row, label) is not None]
    if {truth for _, truth in labeled} != {True, False} or len({r.owner for r, _ in labeled}) < 2:
        return prior
    scale = min(r.probability for r, _ in labeled)

    def objective(threshold):
        loss = 0.
        for row, actual in labeled:
            predicted = row.score >= threshold
            if predicted != actual:
                loss += (false_positive_cost if predicted else 1.) * (scale / row.probability)
        return loss, abs(threshold - prior), threshold

    return min(candidates, key=objective)


def _calibrate(relationship, score, pattern, rows):
    # Estimate P(user confirms | exact evidence pattern, relationship, support tier). Scale the
    # inverse inclusion weights to avoid overflowing for very small probabilities.
    scale = min(r.probability for r in rows)
    owner_weights = defaultdict(float)
    confirmed = 0.
    for row in rows:
        weight = scale / row.probability
        owner_weights[row.owner] += weight
        if row.truth:
            confirmed += weight
    total = sum(owner_weights.values())
    rate = confirmed / total
    # Treat repeated observations from an owner as clustered. This conservative
    # effective count can never exceed the number of independently voting owners.
    n = 1. / sum((w / total) ** 2 for w in owner_weights.values())
    probability = (n * rate + .5) / (n + 1.)
    # Approximate 95% Wilson interval, using effective owner count and raw rate.
    z2 = 1.96 ** 2
    center = (rate + z2 / (2 * n)) / (1 + z2 / n)
    half = sqrt(z2 * max(0., rate * (1 - rate) / n + z2 / (4 * n ** 2))) / (1 + z2 / n)
    return Calibration(relationship, score, pattern, len(rows), len(owner_weights), probability,
                       max(0., center - half), min(1., center + half))


def _unique(examples):
    unique = {}
    for row in examples:
        if not isinstance(row, Feedback):
            raise ValueError("Expected an owner feedback example")
        key = (row.owner, row.proposition)
        if unique.setdefault(key, row) != row:
            raise ValueError("Export one resolved judgment per owner and proposition")
    return tuple(unique.values())


def _tune_target(calibrated, validation, false_infer_cost):
    prior = calibrated.infer_target
    labeled = []
    for row in validation:
        cell = calibrated.cell(row.relationship, row.score, row.pattern)
        if row.can_infer and row.truth is not None and cell and cell.owner_count >= 2:
            labeled.append((row, cell.lower))
    # One operating point is shared. A single grade or one person's assessment
    # cannot justify a new point for the population. Require independent examples
    # of both truth labels and distinct attained lower bounds on the validation set.
    levels = {lower for _, lower in labeled}
    if len(levels) < 2 or any(len({r.owner for r, _ in labeled if r.truth is truth}) < 2 for truth in (True, False)):
        return prior
    scale = min(r.probability for r, _ in labeled)
    def objective(target):
        loss = 0.
        for row, lower in labeled:
            infer = lower >= target
            if row.truth != infer:
                loss += (false_infer_cost if infer else 1.) * (scale / row.probability)
        return loss, abs(target - prior), -target

    # The target is for automatically asserting a positive claim. Higher than
    # even odds is the admissible range; the prior wins when outcomes tie.
    candidates = {prior, *(v for v in levels if .5 < v < 1), nextafter(max(levels), 1.)}
    return min((v for v in candidates if .5 < v < 1), key=objective)


def fit_cutoffs(examples, *, initial=None, false_infer_cost=4.0, validation=()):
    """Refit from the complete eligible feedback snapshot. No labels are fetched or saved.

    Truth estimates pool all granularities in a relationship, evidence pattern and support tier. Only
    an observed cell can authorize inference, when its lower bound clears the error-cost
    threshold. The default target is 80%. An explicitly supplied validation set of
    disjoint owners can tune the target to minimize costly false inferences and missed
    true inferences. It then serves as development data, not a final evaluation set.
    All-True cells can qualify. A lack of labels and weak coverage are not
    evidence against a claim. Logged sampling probabilities help with selection bias
    but cannot recover groups never sampled or correct unobserved non-response bias.
    The separate optional ask floor uses explicit question-value labels. Assess candidate
    policies on held-out owners before deploying them or adding finer subdivisions.
    """
    if type(false_infer_cost) not in (int, float) or not isfinite(false_infer_cost) or false_infer_cost <= 0:
        raise ValueError("Provide a positive finite cost")
    rows, validation = _unique(examples), _unique(validation)
    if {r.owner for r in rows} & {r.owner for r in validation}:
        raise ValueError("Calibration and operating-point selection must use disjoint owners")
    initial = initial or Cutoffs()
    priors = set(initial.boundaries.values())
    if len(priors) != 1:
        raise ValueError("The shared fitter requires a single shared starting boundary")
    boundary, = priors
    cells = defaultdict(list)
    for row in rows:
        if row.can_infer and row.truth is not None:
            cells[(row.relationship, row.score, row.pattern)].append(row)
    calibration = tuple(_calibrate(*k, cells[k]) for k in sorted(cells))
    calibrated = Cutoffs(dict(initial.boundaries), calibration, initial.infer_target)
    target = _tune_target(calibrated, validation, false_infer_cost)
    calibrated = Cutoffs(dict(initial.boundaries), calibration, target)
    candidates = (r for r in rows if r.can_ask and
                  (not r.can_infer or not calibrated.inference(r.relationship, r.score, r.pattern)[0]))
    ask = _fit(candidates, "worth_asking", range(1, 6), boundary.ask, 1.)
    return Cutoffs({g: Boundary(ask=ask) for g in GRANULARITIES}, calibration, target)
