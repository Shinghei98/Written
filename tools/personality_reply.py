"""Keep writing guidance and private excerpts out of Personality evidence."""
import json
import re
from dataclasses import dataclass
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
             for start, end in config["families"]], re.compile(config["separator"], re.I),
            re.compile(config["voiceStart"]))


def reply(text):
    families, separator, _ = _patterns()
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


@dataclass(frozen=True)
class WritingGuide:
    """Assistant-generated style observations and invented controls, never user quotes."""
    basis: str
    notes: str
    reaction: str
    invitation: str


_FIELD = re.compile(
    r"^[\s>*_#•-]*(voice basis|voice notes|reaction|invitation)[\s*_]*[—–:-][\s*_]*(.+)$", re.I)


def split_voice(body):
    """Read an optional guide after stripping prompt echoes, before joining paragraphs.

    The shared boundary also recognizes the private excerpt section on its
    own. Discard incomplete guides. Only the original private reply retains
    the excerpts, which are neither profile observations nor style examples.
    """
    start = _patterns()[2].search(body)
    if not start:
        return body, None
    report = body[:start.start()].rstrip()
    if not report:
        raise ValueError("Missing Personality report before writing guide")
    fields = {}
    for line in body[start.start():].splitlines():
        match = _FIELD.fullmatch(line)
        if not match:
            continue
        name, value = match.groups()
        name = name.lower()
        value = value.strip().strip("*_").strip()
        if name in fields or not value or len(value) > (1000 if name == "voice notes" else 300):
            return report, None
        fields[name] = value
    basis = fields.get("voice basis", "").strip(" .“”\"'").lower()
    if basis not in {"personal messages", "casual chats"} or len(fields) != 4:
        return report, None
    return report, WritingGuide(basis, fields["voice notes"], fields["reaction"], fields["invitation"])


def check_prepared(cards):
    """Never send or republish an old prepared ledger with instructions as evidence."""
    for row in cards:
        if row["action"] != "Unverified AI interpretation":
            continue
        context = row["context"]
        # A previous worker may already have collapsed the guide onto one line.
        if reply(context) != context or _patterns()[2].search(context):
            raise EchoedPrompt("Prepare Personality again to use only the assistant’s reply.")
