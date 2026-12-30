"""Local geographic projection from trusted calendar-import observations.

The caller supplies a public city index and an approved public place recognizer.
Only named places recoverable from the right importer field may cross the
boundary. No address, titles, links, dates, owner data or calendar labels.
"""
from collections import defaultdict
import re
import unicodedata

from origin_evidence import _name
from portfolio_review import check, safe
import prepare_internal_recall as prep
from written_ontology.calendar_semantics import _controlled_activity_semantics
from written_ontology.v1.diagnosticity import cancelled


def _key(value):
    value = unicodedata.normalize("NFKD", value).casefold()
    return " ".join("".join(c for c in value if not unicodedata.combining(c)).split())


def _inside(place, text):
    return re.search(r"(?<!\w)" + re.escape(_key(place)) + r"(?!\w)", _key(text)) is not None


class CityIndex:
    """Resolve populated places against public data already present on the host."""
    def __init__(self, cities, countries):
        self.countries = {_key(c["name"]): c["iso"] for c in countries}
        self.countries.update({_key(code):code for code in self.countries.values()})
        self.cities = defaultdict(set)
        for city in cities:
            label = _name(city["name"])
            if label:
                self.cities[_key(label)].add(city["countrycode"])

    def city(self, label, country=None):
        clean = _name(label)
        codes = self.cities.get(_key(clean), ())
        return clean if codes and (not country or country in codes) and safe(clean,64) else ""

    def selected(self, extra):
        supplied = extra.get("country") or ""
        country = self.countries.get(_key(supplied))
        if supplied and not country:
            return ""
        direct = self.city(extra.get("city"),country)
        if direct:
            return direct
        # Geocoders can put a district in locality and a city-qualified
        # municipality in administrativeArea. Never promote a bare region.
        for candidate in municipal_names(extra.get("region")):
            if country and self.city(candidate,country):
                return candidate
        return ""

    def booking_city(self, address):
        parts = [part.strip() for part in address.split(",")]
        # Resolve a structured city, region, country suffix. Don't search a
        # building name, street or the whole description for a familiar word.
        if len(parts) < 4 or not all(parts[-4:]):
            return "", None
        country = self.countries.get(_key(parts[-1]))
        if not country:
            return "", None
        return self.city(parts[-3], country), country


def municipal_names(region):
    name = _name(region)
    match = re.fullmatch(r"(?:City of (.+)|(.+) City)", name, flags=re.I)
    return tuple(x for x in match.groups() if x) if match else ()


def travel_cards(source, screened, imported, index, *, public_places):
    """One connection. Caller must bind the screened rows to the same import.

    public_places(title) returns only approved public attractions, never a
    general proper-noun list. Booking-specific activity and place share one
    witness. A journey terminal is a possible destination, not a confirmed trip.
    """
    check(source in prep.CALENDARS)
    originals = {}
    veto = set()
    for r in imported:
        if r["source"] != source:
            continue
        check(r["id"] not in originals)
        originals[r["id"]] = r
        if cancelled(r["action"]) and r.get("event"):
            veto.add(r["event"])
    result = []
    for row in screened:
        check(row["source"] == source)
        r = originals[row["id"]]
        check(row["action"] == r["action"] and row.get("event") == r.get("event"))
        if r.get("event") in veto or cancelled(r["action"]):
            continue
        text = r["context"]
        if not r.get("event") or not r.get("date") or any(
                v in text for v in ("Shared calendar", "Invitation,", "Tentative")):
            continue
        if r["action"] in ("Scheduled flight leg", "Scheduled flight journey"):
            if text.count(" · Journey terminal=") != 1:
                continue
            terminal = index.city(text.rpartition(" · Journey terminal=")[2])
            if not terminal:
                continue
            context = "Journey terminal: " + terminal
        elif r["action"] == "Booking recorded":
            fields = text.split(" · ")
            title = fields[0]
            locations = [s.partition("=")[2] for s in fields[1:] if s.startswith("Place=")]
            area, _ = index.booking_city(locations[0]) if len(locations)==1 else ("",None)
            _, category = _controlled_activity_semantics(title)
            # The general importer allows substrings and an interpretive
            # fallback. Require the actual subject here or stay neutral.
            subject = category.split()[0]
            exact = _inside(category, title) or (
                _inside(subject, title) and _controlled_activity_semantics(subject)[1] == category)
            if category == "Booked leisure activity" or not exact:
                category = r["action"]
            names = {}
            # A personal name can also be a city. Never match arbitrary
            # title tokens against the city index as a proxy for a stop.
            for value in public_places(title):
                label = _name(value)
                if label and safe(label,64) and _inside(label,title):
                    names[_key(label)] = label
            if not names and not area:
                continue
            parts = [category]
            if area:
                parts.append("Event locality: " + area)
            if names:
                largest = [v for v in names.values() if not any(
                    v != w and _inside(v, w) for w in names.values())]
                parts.append("Places named together: " + ", ".join(largest))
            context = ". ".join(parts)
        else:
            continue
        check(safe(context,500))
        result.append(dict(row,context=context,date=None))
    return result
