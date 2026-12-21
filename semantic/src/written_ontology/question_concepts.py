"""Private delivery identity. Never change the signed question or the tap token."""
from __future__ import annotations

import re
from hashlib import sha256

from .normalize import stable_hash
from . import public_names
from .sol_questions import ACTIONS, QUESTION_NAMESPACE, _norm


_ACTIONS = sorted(ACTIONS, key=len, reverse=True)
_TYPOGRAPHY = str.maketrans("‘’“”‐‑", "''\"\"--")


def question_id(text):
    return "Q" + sha256((QUESTION_NAMESPACE + "\n" + _norm(text)).encode()).hexdigest()[:24]


def game_play_id(text, intent):
    """Identify the only possible play prerequisite, without creating an answer."""
    prefix = {"game_experience": "Have you ever played ", "game_preference": "Do you like "}.get(intent)
    if not prefix or not text.startswith(prefix) or not text.endswith("?"):
        raise ValueError("Game wording does not match intent")
    title = text[len(prefix):-1]
    if not title or title != title.strip() or "?" in title:
        raise ValueError("Invalid game title")
    return question_id(f"Have you ever played {title}?")


def _literal_proposition(text):
    """Match only questions that ask the same thing about the same subject.

    Keep qualifiers, punctuation inside names, and the action. A change of
    category from activity to topic cannot change a literal preference.
    """
    value = _norm(text).translate(_TYPOGRAPHY).removesuffix("?").strip()
    pref = re.fullmatch(r"(?:do you (?:like|enjoy)|are you interested in) (.+)", value)
    if pref:
        return "preference", pref[1]
    exp = re.fullmatch(r"have you (?:ever )?(.+)", value)
    if exp:
        for action in _ACTIONS:
            if exp[1].startswith(action + " "):
                key = "visited" if action == "been to" else action
                subject = exp[1][len(action)+1:]
                if action == "learned to play":
                    subject = subject.removeprefix("the ")
                return "experience/" + key, subject
    return "literal", value


def proposition(text, public_name=None):
    action, subject = _literal_proposition(text)
    if public_name is not None:
        pair = public_names.pair(public_name)
        if not pair or subject != _norm(pair.display).translate(_TYPOGRAPHY):
            raise ValueError("Mismatched public name")
    else:
        pair = public_names.pair(subject) if action != "literal" else None
    return action, _norm(pair.english).translate(_TYPOGRAPHY) if pair else subject


def concept_key(text, public_name=None):
    return "C" + stable_hash("personality-concept-v1", *proposition(text,public_name))[:32]


def legacy_key(text):
    return "C" + stable_hash("personality-concept-v1", *_literal_proposition(text))[:32]


def card_key(card):
    name = card.get("public_name") or card.get("_trace",{}).get("public_name")
    key = concept_key(card["question"], name)
    # The explicit action distinguishes enjoyment of doing from general
    # interest. Paraphrases of the same question keep their shared key.
    intent = card.get("intent") or card.get("_trace", {}).get("intent")
    if intent == "activity_preference":
        return "C" + stable_hash(intent, key)[:32]
    return key


def translated_keys(text, name):
    """Map earlier spellings only for this exact action. Never turn play into taste."""
    action, _ = proposition(text,name)
    if action == "literal":
        raise ValueError("Unknown public name action")
    return {"C"+stable_hash("personality-concept-v1",action,_norm(s).translate(_TYPOGRAPHY))[:32]
            for s in public_names.pair(name).variants()}


def equivalent_groups(questions):
    """Only accept reviewed synonyms that still describe the final question.

    An original binding alone can be a narrower, broader or incidental topic.
    It supplies provenance, never permission to reuse an answer.
    """
    for q in questions:
        peers = q.get("equivalent_questions", ())
        if not peers:
            continue
        original_ids = set(q["originals"])
        group = {question_id(t): concept_key(t) for t in [q["question"], *peers]}
        if (q["id"] not in group or q["id"] != question_id(q["question"])
                or not group.keys() <= original_ids
                or any(proposition(t)[0] != proposition(q["question"])[0] for t in peers)):
            raise ValueError("Invalid concept equivalence")
        yield group
