"""Replay private review events against one immutable Written review packet."""

from __future__ import annotations

import re
from datetime import datetime

_BASE = {"event_id", "at", "action", "claim_id", "surface"}
_ANSWERS = {"yes": "true", "no": "false", "skip": "unknown", "correct": "true"}
_TOGGLES = {
    "hide": ("hidden", True),
    "restore": ("hidden", False),
    "pick": ("priority", True),
    "unpick": ("priority", False),
}
_TIME = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:Z|\+00:00)")


def _identifier(value: object) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > 512
    ):
        raise ValueError("Invalid review identifier")
    value.encode("utf-8")  # Reject unpaired surrogates before saving the log.
    return value


def _wording(item: dict, *, edited: bool = False) -> None:
    label = item.get("label")
    if not isinstance(label, str) or not label.strip() or (edited and len(label) > 500):
        raise ValueError("Invalid review label")
    label.encode("utf-8")
    if item.get("kind") not in ("interest", "experience"):
        raise ValueError("Invalid review kind")


def _validate_event(event: dict) -> None:
    if not isinstance(event, dict):
        raise TypeError("Expected a review event")
    action = event.get("action")
    if not isinstance(action, str) or action not in (
        *_ANSWERS,
        *_TOGGLES,
        "add",
        "shown",
    ):
        raise ValueError("Invalid review action")
    expected = _BASE.copy()
    if action != "add":
        expected.add("exposure_id")
        _identifier(event.get("exposure_id"))
    if action in ("shown", "add", "correct"):
        expected.update(("label", "kind"))
        _wording(event, edited=action != "shown")
    if action == "shown":
        expected.add("position")
        if type(event.get("position")) is not int or event["position"] < 1:
            raise ValueError("Invalid display position")
        if event["exposure_id"] != event.get("event_id"):
            raise ValueError("Exposure must name its own display event")
    if event.keys() != expected:
        raise ValueError("Unexpected or missing review event fields")
    _identifier(event["event_id"])
    claim_id = _identifier(event["claim_id"])
    if action == "add" and (not claim_id.startswith("U-") or len(claim_id) == 2):
        raise ValueError("User additions require a new U- identifier")
    if event["surface"] not in ("cards", "list") or (
        action in ("hide", "restore") and event["surface"] != "list"
    ):
        raise ValueError("Invalid surface for review action")
    if not isinstance(event["at"], str) or not _TIME.fullmatch(event["at"]):
        raise ValueError("Expected a UTC review timestamp")
    datetime.fromisoformat(event["at"])


def _unique(events: list[dict]) -> dict[str, dict]:
    if not isinstance(events, list):
        raise TypeError("Expected a list of review events")
    unique = {}
    for event in events:
        _validate_event(event)
        if unique.setdefault(event["event_id"], event.copy()) != event:
            raise ValueError("Review event ID reused with different content")
    return unique


def merge_events(
    existing: list[dict], incoming: list[dict], *, snapshot: bool = False
) -> list[dict]:
    """Keep append order and collapse identical retries without modifying either input.

    An exported snapshot must agree from the start. Incremental batches may
    start at any prior event or directly append new events.
    """
    history = _unique(existing)
    batch = _unique(incoming)
    old = list(history)
    new = list(batch)
    start = 0
    if not snapshot:
        start = old.index(new[0]) if new and new[0] in history else len(old)
    overlap = min(len(old) - start, len(new))
    if old[start : start + overlap] != new[:overlap]:
        raise ValueError("Review history diverged")
    for index, event_id in enumerate(new):
        if event_id in history and (
            index >= overlap or history[event_id] != batch[event_id]
        ):
            raise ValueError("Review event ID reused or out of order")
    history.update(batch)
    return list(history.values())


def _state(claim_id: str, item: dict, *, added: bool = False) -> dict:
    return {
        "claim_id": claim_id,
        "label": item["label"],
        "kind": item["kind"],
        "truth": "true" if added else "unknown",
        "review": "add" if added else "unseen",
        "hidden": False,
        "priority": False,
        "origin": "user" if added else "model",
        "version": 0,
    }


def replay(packet: dict, events: list[dict]) -> dict[str, dict]:
    """Derive current wording, verdict, visibility and priority from the ordered log."""
    if not isinstance(packet, dict) or packet.get("schema") != "written-review-v1":
        raise ValueError("Unknown review packet schema")
    if not isinstance(packet.get("claims"), list) or not isinstance(
        packet.get("queue"), list
    ):
        raise TypeError("Missing review claims or queue")
    states = {}
    for claim in packet["claims"]:
        if not isinstance(claim, dict):
            raise TypeError("Invalid review claim")
        key = _identifier(claim.get("id"))
        if key in states or key.startswith("U-"):
            raise ValueError("Duplicate or reserved claim ID")
        _wording(claim)
        states[key] = _state(key, claim)
    positions = {}
    for position, card in enumerate(packet["queue"], 1):
        if not isinstance(card, dict):
            raise TypeError("Invalid card")
        key = _identifier(card.get("id"))
        if key not in states or key in positions:
            raise ValueError("Card must reference a unique model claim")
        positions[key] = position

    # Array order determines causality, including same-millisecond UI events.
    # A version prevents old exposures reviving if an edit restores old text.
    exposures = {}
    answered = set()
    picks = 0
    for event in _unique(events).values():
        key, action = event["claim_id"], event["action"]
        if action == "add":
            if key in states:
                raise ValueError("Addition must have a new claim ID")
            states[key] = _state(key, event, added=True)
            continue
        if key not in states:
            raise ValueError("Unknown review claim")
        state = states[key]
        exposure = event["exposure_id"]
        display = (key, state["version"], event["surface"])
        if action == "shown":
            if event["label"] != state["label"] or event["kind"] != state["kind"]:
                raise ValueError("Displayed wording does not match current claim")
            if event["position"] > len(states) or (
                event["surface"] == "cards" and positions.get(key) != event["position"]
            ):
                raise ValueError("Invalid position for displayed claim")
            exposures[exposure] = display
            if state["review"] == "unseen":
                state["review"] = "shown"
            continue
        if exposures.get(exposure) != display:
            raise ValueError(
                "Action requires an exposure of this claim version on this surface"
            )
        if action in _ANSWERS:
            if exposure in answered:
                raise ValueError("Exposure already answered")
            answered.add(exposure)
            if action == "correct":
                if event["label"] == state["label"] and event["kind"] == state["kind"]:
                    raise ValueError("Correction must change the wording or kind")
                state.update(label=event["label"], kind=event["kind"], origin="user")
                state["version"] += 1
            state.update(truth=_ANSWERS[action], review=action)
            if action != "yes" and state["priority"]:
                state["priority"] = False
                picks -= 1
            continue
        field, value = _TOGGLES[action]
        if state[field] == value:
            raise ValueError("Review toggle already in requested state")
        if field == "priority":
            if value and (state["truth"] != "true" or picks >= 10):
                raise ValueError("Pick up to ten affirmed claims")
            picks += 1 if value else -1
        state[field] = value
    return states
