"""Reconstruct the wording and evidence bindings of sealed historical decks."""
from __future__ import annotations
import re
import conditional_questions as delivery
import run_sol_analysis as sol
from written_ontology.question_concepts import question_id, concept_key

FORMS = {
    "city": ("Have you ever been to", "place_visit"),
    "activity": ("Have you ever tried", "activity_experience"),
    "occasion": ("Have you ever", "activity_experience"),
    "cuisine": ("Do you like", "concept_preference"),
    "genre": ("Do you like", "concept_preference"),
    "artist": ("Do you like", "person_preference"),
    "creator": ("Do you like", "person_preference"),
    "screen": ("Have you ever watched", "screen_experience"),
    "game": ("Have you ever played", "game_experience"),
    "book": ("Have you ever read", "book_experience"),
    "topic": ("Are you interested in", "concept_preference"),
}


def wording(c, *, titles=False):
    subject = c["subject"].strip()
    # A single punctuation mark can be part of a proper title. Preserve it
    # on display, continuing to reject new questions or repeated punctuation.
    checked = re.sub(r"(?<=\w)[!！](?=\s|$)", "", subject) if titles else subject
    if (not 1 <= len(subject) <= 100 or not subject.isprintable()
            or not any(ch.isalpha() for ch in subject)
            or re.search(r"[?？!！;<>{}@|]|https?:|www\.|\d{7,}", checked, re.I)
            or subject.endswith((",", ":"))
            or subject.endswith(".") and not (titles and re.search(r"(?:\b[^\W\d_]\.){2,}$", subject))):
        return None
    if c["category"] not in FORMS:
        return None
    prefix, intent = FORMS[c["category"]]
    return f"{prefix} {subject}?", intent


def assemble(profile, choices, rows, *, titles=False):
    ordered, keys = [], set()
    genre_ids = {}
    def add(c, wording_pair, why, parent=None):
        text, intent = wording_pair
        key = concept_key(text)
        if key in keys:
            return None
        keys.add(key)
        q = dict(id=question_id(text), question=text, intent=intent, category=c["category"],
                 claim_ids=[c["id"]], evidence_ids=list(c["ids"]), reason=why)
        if parent:
            q["requires_yes"] = parent
        if c["category"] == "artist" and c.get("artist_type"):
            q["artist_type"] = c["artist_type"]
            parents = [genre_ids[n] for n in choices[c["rank"]].get("genre_ranks", [])]
            if len(parents) > 1:
                q.pop("requires_yes", None)
                q["requires_any_yes"] = parents
            children = c.get("members", []) + c.get("biases", [])
            if children:
                original = [sol._resolve(rows, n) for n in children]
                if (c["artist_type"] != "group" or not set(children) <= set(c["primary"] + c["detail"])
                        or any(row["kind"] != "interest" for row in original)):
                    raise ValueError("Group details require linked interest claims")
        if c["category"] in ("city", "cuisine"):
            q["inherit_ids"] = [sol._resolve(rows, n)["id"] for n in c["detail"]]
        ordered.append(q)
        return q["id"]

    def place(n, parent=None):
        c = sol._resolve(profile, n)
        prompt = wording(c, titles=titles)
        if not prompt:
            raise ValueError("Invalid selected subject")
        root = add(c, prompt, choices[n]["why"], parent)
        if not root:
            return
        if c["category"] == "activity" and choices[n]["follow_up"]:
            add(c, (f"Do you enjoy {c['subject']}?", "activity_preference"),
                "Trying the activity leaves enjoyment open.", root)
        if c["category"] == "genre":
            genre_ids[n] = root
            for other in sorted(choices):
                if choices[other]["after_genre"] == n:
                    place(other, root)
    # Order by the strongest independent original claim. Put standalone artists
    # after genres even when no sufficiently close genre was found.
    for n in sorted(choices, key=lambda k: (profile[k-1]["category"]=="artist", k)):
        if not choices[n]["after_genre"]:
            place(n)
    delivery.visible_questions(ordered, {})
    delivery.linked_details(ordered, {q["id"]: "yes" for q in ordered})
    return ordered
