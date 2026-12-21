"""Surface-only inflection and casing after locking the card inventory."""
import re
import concept_replay as cr

def permitted(old, new, category):
    if (not new.isprintable() or len(old.split()) != len(new.split())
            or not new.endswith("?") or new[:1] != old[:1]):
        return False
    if old.casefold() == new.casefold():
        return True
    a, b = old.split(), new.split()
    if (category != "occasion" or len(a) < 5 or a[:3] != b[:3]
            or [s.casefold() for s in a[4:]] != [s.casefold() for s in b[4:]]):
        return False
    # Allow a single vowel alternation, or an inflectional suffix. Fail closed.
    first, verb = a[3].lower(), b[3].lower()
    return (first.isalpha() and verb.isalpha() and first[:1] == verb[:1] and
            ((len(first) == len(verb) and re.sub("[aeiou]", "_", first) ==
              re.sub("[aeiou]", "_", verb)) or verb in {first+"n", first+"en", first+"ed"}))


def display_questions(deck, report):
    """Use frozen wording verbatim. No model revisits a signed deck."""
    text = {q["id"]: q["question"] for q in deck}
    cr.write(report/"display.json", text)
    return text
