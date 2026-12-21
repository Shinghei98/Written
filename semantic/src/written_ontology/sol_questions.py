"""Stable identifiers and client fields for existing and current answers."""
from __future__ import annotations

import re
import unicodedata

# Wording identifies an answer. Changing review policy must not ask it twice.
QUESTION_NAMESPACE = "ambiguity-questions-v2"
# These are supported question wordings, not a vocabulary of interests.
# The subject is open-ended and must be traceable to the reviewed finding.
ACTIONS = (
    "visited", "attended", "played", "practiced", "watched", "read", "listened to",
    "studied", "taken a class in", "performed", "participated in", "tried", "made",
    "cooked", "grown", "built", "worn", "used", "owned", "collected", "bought",
    "given someone", "worked on", "volunteered at", "written", "created", "seen",
    "been to", "trained for", "competed in", "photographed", "ridden", "driven",
    "hiked", "visited an exhibition of", "gone", "learned to play",
)
_UNSAFE = re.compile(
    r"[?？!！;；<>@{}\[\]|\\]|https?:|www\.|\b(?:I|me|my|you|your|yourself|"
    r"because|whether|always|usually|often|outgoing|introvert(?:ed)?|extrovert(?:ed)?|"
    r"personality|attachment style|favourite|favorite|love|enjoy|feel|prefer|"
    r"ignore|instructions?|respond|answer|true|false)\b|\d{7,}", re.IGNORECASE
)


def _norm(s):
    return " ".join(unicodedata.normalize("NFKC",s).casefold().split())


def _mentions(term, text):
    return re.search(r"(?<![a-z0-9])"+re.escape(term)+r"(?![a-z0-9])", _norm(text)) is not None


def delivery(card):
    """Keep evidence, motive and source text off the client."""
    return {k:card[k] for k in ("id","question","skip_if_yes") if k in card}
