"""Use the iPhone importer's prompt boundaries when reading an older Personality import."""
import json
import re
from functools import cache
from pathlib import Path


RULES = Path(__file__).resolve().parents[1] / "Written/Resources/personality-reply-boundary.json"
PROMPT_ONLY = "Personality contains the instructions. Send the prompt and paste the assistant’s reply."


class PromptOnly(ValueError):
    """A different user-provided reply is required."""


class EchoedPrompt(ValueError):
    """The stored reply is usable once the obsolete ledger is prepared again."""


@cache
def _patterns():
    config = json.loads(RULES.read_text())
    def words(phrase):
        return r"[\W_]+".join(map(re.escape, phrase.split())) + r"\b"
    return ([(re.compile(config["prefix"] + words(start), re.I), re.compile(words(end), re.I))
             for start, end in config["families"]], re.compile(config["separator"], re.I))


def reply(text):
    families, separator = _patterns()
    while True:
        for start, end in families:
            opening = start.match(text)
            if opening:
                closing = end.search(text, opening.end())
                if not closing:
                    raise PromptOnly(PROMPT_ONLY)
                text = separator.sub("", text[closing.end():], count=1)
                if not any(ch.isalnum() for ch in text):
                    raise PromptOnly(PROMPT_ONLY)
                break
        else:
            return text


def check_prepared(cards):
    """Never send or republish an old prepared ledger with instructions as evidence."""
    for row in cards:
        if row["action"] == "Unverified AI interpretation" and reply(row["context"]) != row["context"]:
            raise EchoedPrompt("Prepare Personality again to use only the assistant’s reply.")
