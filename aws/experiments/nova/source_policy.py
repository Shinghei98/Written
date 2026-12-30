"""Compile generic verification rules from public importer types alone.

This build step takes no snapshot, source choice, record or testimony. The
runtime can evaluate the resulting policy offline without any reader.
"""
from copy import deepcopy
import json
from pathlib import Path

from jsonschema import Draft202012Validator

from sol_anchors import _obj, _list, _S, _valid_question, SOL
from portfolio_review import check, digest, safe, key
from sol_observations import _ACTIONS, prep
from written_ontology import term_policy


CALENDAR = sorted(set.union(*(_ACTIONS[s] for s in prep.CALENDARS)))
PLACE = "place"
ACTIVITY = ("workout", "activity_hour", "activity_day")
SIGNALS = (*CALENDAR, PLACE, *ACTIVITY)
_CARD = _obj(subject=_S, question=_S, logic=_S, alternative=_S, why=_S)
_POLICY = _obj(**{k:_obj(verify=_list(_CARD), confirmed=_list(_CARD), stop=_S)
                  for k in SIGNALS})

_INSTRUCTIONS = """Create a reusable English interview policy for the public record
types in the schema. This is a design task. No individual, record or example
is supplied. Never request or assume any data values. Use no tools.

Write like a perceptive interviewer. Verify the single most valuable uncertain
premise of a record, in a short warm natural yes/no question. It should change
how we interpret that record. Keep it easy to answer on a phone. Do not state
what the system saw as a fact about the person. Each question concerns only
the referenced item. No identity, private details, diagnosis, health advice,
workplace, school, sensitive attribute, inferred habits or personal profile.
Avoid negatives, 'or', compounds, frequencies, and leading assumptions.
No numbers, invented objects, specific names or dates. Use neutral singular
wording that works for any person. Each sentence must stand alone.

For each field, verify contains at most one card, a direct check of what the
observation actually means. If a Yes would open a different important
uncertainty about this same observation, confirmed may contain one distinct
follow-up to ask ONLY after Yes. No follow-up merely for variety. No, Skip
and final votes end that line. A favourite is Yes with salience. For types
with no useful grounded question leave both lists empty. Always give a short
stop reason. Give each card a distinct short noun phrase subject, one question,
a short factual reason logic, a rival explanation alternative, and a one-line
why explaining the precise difference between a Yes and a No. Keep each
field under 140 characters. No markdown or placeholders except as below.

Calendar fields are importer action types. Only one identifiable episode is in
scope. There is no title or date. Do not assume attendance, completion,
organizer, purpose or interest. For a concrete type of plan, verify personal
involvement in that plan first. Do not ask about ambiguous generic entries.
For place, the person just chose an area in the app. Verify the role of
the selected area in their life. Say 'the area you selected' or similar.
No precise whereabouts, origins, addresses, or place names.
For workout, the import contains one or more workout logs. Verify attribution
of the latest workout, without assuming a sport or that a log was personal.
For activity_hour a complete time-of-day step histogram is available. The
top time band describes recorded steps only. Use the literal [window] in the
question as a time phrase such as 'in the afternoon'. The reporter's timezone
and coverage across dates are unknown. Verify whether the timing actually
fits the person's recollection of moving around before exploring purpose.
Only after confirmation consider a purpose specific to steps in that band.
A preference, exercise, mode of travel, time of waking or
sleep cannot be read from the counts. For activity_day, only daily step
counts are available. Verify their meaning without assuming deliberate
exercise, timing or a particular activity. No placeholders in other fields.
Neither steps nor one workout can prove a routine.

These are standalone cards immediately following a connection. The user
cannot see a log, a particular calendar entry or a numeric count. Name the
thing clearly. Avoid dangling references such as "this", "that", "the log"
or "on this occasion". Generic statuses and time blocks are not specific.
Several legs on the same itinerary are a single scheduled flight journey.
For a journey ask about the flight itinerary as one plan. It may include
duplicate entries. Avoid committing to any number of flights. A plan
can be old or future. Avoid assuming completion. Consider whether an
affirmative unlocks a useful purpose question about that same plan.
For the selected area, establish a specific role, such as current home base,
at area level only. Vague relevance, familiarity and "plays a part in your
life" do not help. For step summaries use ordinary language about steps,
walking and purpose. A time-of-day histogram summarizes many dates. Ask
about the overall pattern in that window, not a singular past event.
Use [window] in each applicable question. Keep the question precise enough
that two people could agree what a Yes verifies. If verification opens a
new distinction about the role or purpose of the same item, use confirmed
to resolve it. Aim to give the interviewer at least one genuinely adaptive
line when supported. A follow-up must ask a different fact. Never ask for
the actual location, destination, current whereabouts, a person's name,
travel dates or a cause for a medical condition. Do not ask someone to
estimate the majority of an unshown total. A No denies only the exact
question, never supplies a different explanation. Aim for conversational
questions under 15 words. Make each logic sentence a useful explanation
to the person of why the question is worth asking."""


def contract():
    return _INSTRUCTIONS + "\n\n" + term_policy.guidance(), deepcopy(_POLICY)


def signature():
    return digest([SOL, *contract()])


def compile_policy(reader):
    """Run once per version of the contract in a separate build environment."""
    result = reader(*contract())
    bundle = dict(model=SOL, contract=signature(), rules=result)
    validate(bundle)
    return bundle


def validate(bundle):
    check(set(bundle) == {"model", "contract", "rules"} and bundle["model"] == SOL
          and bundle["contract"] == signature(), "Stale interview policy")
    rules = bundle["rules"]
    check(Draft202012Validator(_POLICY).is_valid(rules), "Invalid interview policy")
    for field, rule in rules.items():
        check(0 <= len(rule["confirmed"]) <= len(rule["verify"]) <= 1)
        check(safe(rule["stop"], 500) and not set("[]").intersection(rule["stop"]))
        questions = set()
        for card in (*rule["verify"], *rule["confirmed"]):
            for name, value in card.items():
                check(safe(value, 140) and "[" not in value.replace("[window]", "")
                      and "]" not in value.replace("[window]", ""))
                check(value.count("[window]") == int(field == "activity_hour" and name == "question"))
            q = card["question"]
            check(q.endswith("?") and q.count("?") == 1 and key(q) not in questions)
            check(_valid_question(dict(card, relation="context")))
            questions.add(key(q))
    return rules


def load():
    """Use only the packaged build artifact. Never fetch a replacement."""
    artifact = Path(__file__).with_name("source_policy.generated.json")
    return validate(json.loads(artifact.read_text(encoding="utf-8")))
