"""Resolve reviewed subjects before graph identity, scoring and question wording.

The review supplies the target of the action, never a proposed replacement for
an existing vote. If a detail has no independently reviewed target, keep the
underlying observation and decline the question.
"""
import re

from ..public_names import key


UNITS = {
    "activity": ("instrument", "language", "collecting", "cooking", "baking", "pursuit"),
    "occasion": ("occasion",),
    "topic": ("field",),
    "specialty": ("specialty",),
    "genre": ("genre",),
    "cuisine": ("cuisine",),
}

GUIDANCE = """Choose the question target BEFORE judging evidence. Imagine a different
tool, lesson, technique, venue or example. Ask about what would remain worth
knowing. If the evidence does not support that target, keep the detail internal.
Assess motive, strength and readings for the target itself. Support for the
specific thing does not automatically establish a broader preference.
For activities use subject {unit,term}. Use instrument with just the instrument
name, language with the language being learned, collecting with the object in
plural. For cooking and baking use that single word as both unit and term.
For all other pursuits use pursuit with a standalone gerund phrase naming the
sport, art or activity. Keep distinct independently chosen pursuits even if rare.
Match the corresponding activity annotation to the same pursuit. Never split one
practice into exercises. A topic can cover interest without participation. Reserve
enjoyment of doing the activity for its own follow-up. Separate genuinely
different pursuits into separately supported claims. A one-off can be enough.
For topic use field with a recognized concept. For specialty, genre, cuisine and
occasion use the matching unit. Keep term concise, usually up to three words.
Distinguish a deliberate specialty from a combination of an object, style and
setting. Retain these combinations as details unless specifically sought in their
own right. Use detail for components, materials, purchases, steps and exercises.
One named work stays a work. Do not turn its title into a general topic.
For listening preferences name the kind of music in ordinary conversation.
Keep a meaningful instrument or style. Collection labels and recording formats
belong in evidence unless independently sought. Use sentence case for common nouns."""

_ROLE = {"instrument": "playing", "language": "learning", "collecting": "collecting"}
# These describe the structure of a task, independent of the pursuit. Do not
# strip them and guess that a broader choice or a different action was made.
_STEP = re.compile(
    r"^(?:practi[cs]ing|rehearsing|drilling|training for|learning (?:to|how to)|"
    r"trying to|using|buying|shopping for|setting up)\s|"
    r"\b(?:practice (?:routine|session)|techniques?|drills?|exercises?|"
    r"tutorials?|equipment|accessories|lesson plans?|training aids?)$|"
    r"\s(?:using|with (?:a|an|the)|on (?:a|an|the)|for (?:a|an|the))\s"
)


def _matches(subject, term):
    """An annotation can be a noun. Do not equate two different actions."""
    def normalize(text):
        return re.sub(r"^playing the ", "playing ", key(text))
    a, b = normalize(subject), normalize(term)
    return a == b or re.sub(r"^(?:playing|making|learning) ", "", a) == b


def resolve(form, subject, hints):
    """Return (display, reason). A nonempty reason prevents both Ask and Infer."""
    typed = isinstance(subject, dict) and "unit" in subject
    unit, text = (subject["unit"], subject["term"]) if typed else ("", subject)
    if typed and unit not in UNITS[form]:
        return text, "detail" if unit == "detail" else "wrong_unit"
    name = key(text)
    if not name or text != text.strip():
        return text, "invalid_subject"
    if form in ("activity", "occasion", "topic", "specialty") and _STEP.search(name):
        return text, "task_step"
    if form == "activity":
        if unit in _ROLE:
            if re.search(r"^(?:playing|learning|collecting|making|the)\s", name):
                return text, "expected_object"
            if unit == "instrument" and text.isalpha() and text.istitle():
                text = text.lower()
            text = f"{_ROLE[unit]} {text}"
        elif unit in ("cooking", "baking"):
            if name != unit:
                return text, "recipe_detail"
            text = unit
        elif re.match(r"^(?:cooking|baking) .+", name):
            return text, "recipe_detail"
        elif name.startswith("playing the "):
            text = "playing " + text.split(None, 2)[2]
        # The reviewed activity must be that pursuit or its supported parent.
        # A different role (e.g. a creator of a work) is assessed separately.
        targets = {value for h in hints if h["type"] == "activity"
                   for value in (h["term"], h.get("parent")) if value}
        if targets and not any(_matches(text, t) for t in targets):
            return text, "activity_mismatch"
    if form in ("topic", "specialty"):
        if re.match(r"^(?:learning|playing|collecting|practi[cs]ing) ", name):
            return text, "activity_as_topic"
        if any(h["type"] in ("work", "character", "person", "group")
               and key(h["term"]) == name for h in hints):
            return text, "identity_as_topic"
    return text, ""
