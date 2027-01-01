"""Compare two independently obtained hometown candidates for the private sticker only."""
from functools import cache
from pathlib import Path
from typing import NamedTuple
import re
import unicodedata

import origin_evidence
import run_sol_analysis as sol
from written_ontology.observation_rows import HOMETOWN_FIELD


_SCHEMA = sol._object(city=sol.STR, country=sol.STR, citations=sol._array(sol.INT))


class Origin(NamedTuple):
    city: str
    country: str


@cache
def _country_codes():
    # The Mac worker ships with the IANA time zone database. No city registry.
    return {line.split("\t", 1)[0] for line in Path("/usr/share/zoneinfo/iso3166.tab").read_text().splitlines()
            if line and not line.startswith("#")}


def assistant_pick(text):
    body = unicodedata.normalize("NFKC", text).replace("**", "")
    if len(re.findall(r"\bhometown\s*:", body, re.I)) != 1:
        return None
    match = HOMETOWN_FIELD.search(body)
    if not match:
        return None
    city, code, _ = match.groups()
    city = " ".join(city.split())
    if (not city or not city[0].isalpha() or code.upper() not in _country_codes()
            or any(unicodedata.category(c)[0] not in "LM" and c not in " .'-’" for c in city)
            or city.casefold() in {"city", "unknown", "unclear", "none", "undetermined"}):
        return None
    return origin_evidence.city_key(city), code.upper()


def agreed_city(evidence, before_send, *, reader=None) -> Origin | None:
    """Input comes from the scoped, exclusion-filtered review index, never history.

    Both stated and guessed fields come from another assistant. Neither is a
    user confirmation. Do not send its city, country, prose or any other hint to Sol.
    """
    reports = [r for r in evidence if r.get("source") in {"chatgpt", "claude", "gemini", "muse"}
               and r.get("action") == "Unverified AI interpretation"]
    if len(reports) != 1:
        return None
    try:
        candidate = assistant_pick(reports[0]["context"])
        if not candidate:
            return None
        inputs = [r for r in evidence if r.get("source") not in {"chatgpt", "claude", "gemini", "muse"}
                  and r.get("action") != "Unverified AI interpretation"]
        request = origin_evidence.prepare(inputs, set())
        if request is None:
            return None
        prompt = request.prompt
    except (OSError, KeyError, TypeError, AttributeError, ValueError):
        return None

    # Never suppress an account, consent, or source freshness failure. Only the
    # optional reader can fail without interrupting publication of a valid deck.
    before_send()
    try:
        answer = (reader if reader is not None else sol._run_codex)(
            prompt, _SCHEMA, (), model=sol.MODEL, timeout=45)
        if request.supported(answer) and (origin_evidence.city_key(answer["city"]), answer["country"]) == candidate:
            return Origin(" ".join(answer["city"].split()), answer["country"])
    except (sol.AnalysisError, OSError, ValueError, KeyError, TypeError, AttributeError):
        pass
    return None
