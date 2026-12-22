"""Registry vocabulary. The ontology handbook defines the ten term types."""

from collections.abc import Mapping, Sequence
from types import MappingProxyType


VERSION = "1.1"
DOMAINS = (
    "Music", "Film & television", "Digital media", "Literature", "Games",
    "Visual arts", "Performing arts", "Sports", "Fitness & wellness", "Food & drink",
    "Travel & geography", "Nature & outdoors", "Animals & pets", "Fashion & beauty",
    "Design & architecture", "Crafts & collecting", "Science & mathematics",
    "Technology & engineering", "History & archaeology", "Philosophy & religion",
    "Society & politics", "Business & finance", "Languages & cultures",
    "Vehicles & transportation", "Home & gardening", "Education & career",
    "Social life & community", "Lifestyle & routines",
)

NONMUSIC_DOMAINS = tuple(d for d in DOMAINS if d != "Music")


MUSIC_ROLES = frozenset({"Singer", "Rapper", "Composer", "Songwriter", "Lyricist", "Music producer",
                        "Conductor", "DJ", "Instrumentalist"})


def card_identity_supported(kind, domains, *, roles=(), subtypes=()):
    """A music identity remains evidence-only even when it has other roles or domains."""
    if kind not in {"person", "group"}:
        return True
    return (any(d in NONMUSIC_DOMAINS for d in domains) and "Music" not in domains
            and MUSIC_ROLES.isdisjoint(roles) and "Musical group" not in subtypes)


# Person roles and Activity parents are separate from subtypes.
SUBTYPES = MappingProxyType({
    "person": (),
    "group": ("Musical group", "Performing ensemble", "Comedy troupe",
              "Creative partnership", "Competitive team", "Movement/School",
              "Public family/Dynasty"),
    "organization": ("Company", "Brand", "Platform", "Academic institution",
                     "Public institution", "Political party", "Nonprofit organization"),
    "work": ("Musical composition", "Album", "Narrative work", "Nonfiction work",
             "Entertainment program", "Interactive work"),
    "activity": (),
    "concept": ("Genre", "Style", "Discipline", "Culture", "Subculture", "Language",
                "Cuisine", "Religion", "Cause"),
    "object": ("Asset", "Animal", "Plant", "Food", "Beverage", "Musical instrument",
               "Physical tool/equipment", "Digital tool", "Clothing", "Footwear",
               "Accessories", "Electronic device", "Vehicle"),
    "place": ("Country", "Region", "City", "Natural destination", "Attraction",
              "Establishment"),
    "event": ("Festival", "Convention", "Competition"),
    "character": (),
})
TYPES = tuple(SUBTYPES)

# Parent terms organize activities. They do not constrain discovery or imply a card.
ACTIVITY_PARENTS = (
    "Snow sports", "Cue sports", "Martial arts", "Strength training", "Track and field",
    "Gymnastics", "Climbing", "Equestrian sports", "Motorsports", "Wildlife watching",
    "Playing musical instruments", "Singing", "Dancing", "Acting", "Music creation",
    "Music production", "Comedy performance", "Drawing", "Painting", "Photography",
    "Woodworking", "Jewelry making", "Video gaming", "Board gaming", "Model building",
    "Collecting", "Cooking", "Baking", "Coffee preparation", "Gardening", "Home improvement",
    "Reading", "Writing", "Language learning", "Programming", "Hosting",
)

SPECIALIZATIONS = MappingProxyType({
    "Company": "Industry", "Brand": "Industry", "Platform": "Industry",
    "Academic institution": "Academic field", "Public institution": "Institutional field",
    "Political party": None, "Nonprofit organization": "Cause or field",
    "Musical composition": "Genre", "Album": None, "Narrative work": "Genre",
    "Nonfiction work": "Subject", "Entertainment program": "Subject",
    "Interactive work": "Mobile or console",
})

_BY_CEILING = {
    "Genre": ("Singer", "Rapper", "Composer", "Songwriter", "Lyricist", "Music producer",
              "Conductor", "DJ", "Director", "Screenwriter", "Film/TV producer", "Showrunner",
              "Playwright", "Manga/Comic creator"),
    "Instrument": ("Instrumentalist",),
    "Medium": ("Actor", "Voice actor", "Animator", "Visual artist"),
    "Program category": ("Host/Presenter",),
    "Dance genre": ("Choreographer", "Dancer"),
    "Subject": ("Content creator", "Streamer", "Commentator", "Critic/Reviewer",
                "Educator", "Influencer", "Podcaster", "Journalist"),
    "Literary genre": ("Author",),
    "Tradition": ("Poet", "Religious/Spiritual figure"),
    "Illustration category": ("Illustrator",),
    "Language": ("Translator",),
    "Mobile or console": ("Game designer", "Game director", "Game developer"),
    "Sport or activity": ("Athlete", "Coach", "Fitness instructor", "Referee/Official"),
    "Format": ("Comedian",),
    "Art category": ("Art curator",),
    "Culinary specialty": ("Chef/Baker",),
    "Beverage": ("Bartender/Sommelier",),
    "Industry": ("Entrepreneur", "Executive", "Investor/Analyst/Consultant"),
    "Academic discipline": ("Researcher/Scholar",),
    "School": ("Philosopher",),
    "Technology field": ("Inventor",),
    "Engineering discipline": ("Engineer",),
    "Medical specialty": ("Medical professional",),
    "Jurisdiction": ("Politician/Diplomat",),
    "Kingdom or dynasty": ("Monarch/Royal figure",),
    "Historical conflict": ("Military leader",),
    "Cause": ("Activist", "Philanthropist"),
    "Legal field": ("Legal professional",),
    "Design discipline": ("Designer",),
    "Styling area": ("Stylist",),
    "Exploration activity": ("Explorer/Adventurer",),
    "Craft": ("Artisan/Craftsperson",),
    "Era, fallback only": ("Historical figure",),
    None: ("Cinematographer", "TV personality", "Film editor", "Literary editor",
           "Game producer", "Magician", "Performance artist", "Model", "Socialite"),
}
ROLES = MappingProxyType({
    role: ceiling for ceiling, names in _BY_CEILING.items() for role in names
})

RELATIONSHIPS = ("interest", "dislike", "familiarity", "intention", "experience")
INTERNAL = ("familiarity", "intention")
DIMENSIONS = ("specificity", "independence", "commitment", "persistence", "diversity", "rival")
LEVELS = ("unknown", "low", "medium", "high")
ACTIONS = MappingProxyType({
    "work": ("read", "watched", "played", "listened_to"),
    "activity": ("tried",),  # One attempt or years of practice, with detail in evidence.
    "place": ("visited", "lived_in"),
    "event": ("attended", "participated"),
})
LINKS = (
    "is_a_type_of", "is_part_of", "is_a_member_of", "credited_to", "performed_by",
    "appears_in", "classified_as", "about", "geographic_cultural_link", "located_in",
    "uses", "specializes_in",
)
CREDITS = ("composer", "author", "director", "designer", "manufacturer", "producer",
           "publisher", "distributor", "host", "songwriter", "lyricist", "screenwriter",
           "illustrator", "translator", "editor", "creator")


def registry() -> dict:
    """Return a detached, JSON-compatible copy of the shared rules."""
    return {
        "version": VERSION,
        "types": list(TYPES),
        "domains": list(DOMAINS),
        "subtypes": {k: list(v) for k, v in SUBTYPES.items()},
        "subtype_specializations": dict(SPECIALIZATIONS),
        "activity_parents": list(ACTIVITY_PARENTS),
        "roles": dict(ROLES),
        "relationships": {
            name: {"types": list(ACTIONS if name == "experience" else TYPES),
                   "internal": name in INTERNAL}
            for name in RELATIONSHIPS
        },
        "actions": {k: list(v) for k, v in ACTIONS.items()},
        "links": list(LINKS),
        "link_roles": {
            "credited_to": list(CREDITS),
            "geographic_cultural_link": ["origin", "cultural_association"],
            "appears_in": ["original_soundtrack", "pre_existing_music"],
        },
        "evidence_dimensions": list(DIMENSIONS),
        "levels": list(LEVELS),
        "temporal_status": ["current", "former", "unknown"],
        "interest_attributes": ["favorite"],
        "private_exceptions": {"pet_ownership": {"type": "object", "subtype": "Animal"}},
    }


def _check_labels(values: Sequence[str], field: str) -> None:
    if (not isinstance(values, Sequence) or isinstance(values, (str, bytes, bytearray))
            or any(not isinstance(v, str) or not v or v.strip() != v for v in values)):
        raise ValueError(f"Expected a sequence of nonblank labels for {field}")
    if len({v.casefold() for v in values}) != len(values):
        raise ValueError(f"Duplicate label in {field}")


def validate_term(
    kind: str, domains: Sequence[str], subtypes: Sequence[str],
    roles: Mapping[str, Sequence[str]],
) -> None:
    """Validate structure. Unresolved facets may stay empty pending contextual review."""
    if not isinstance(kind, str) or kind not in TYPES:
        raise ValueError("Unknown term type")
    _check_labels(domains, "domains")
    _check_labels(subtypes, "subtypes")
    if not set(domains).issubset(DOMAINS):
        raise ValueError("Unknown domain")
    if not set(subtypes).issubset(SUBTYPES[kind]):
        raise ValueError(f"Invalid {kind} subtype")
    if kind == "object" and len(subtypes) > 1:
        raise ValueError("An object can have at most one primary subtype")
    if not isinstance(roles, Mapping) or (roles and kind != "person"):
        raise ValueError("Only Person terms accept a role mapping")
    for role, values in roles.items():
        if role not in ROLES:
            raise ValueError("Unknown Person role")
        _check_labels(values, role)
        if values and ROLES[role] is None:
            raise ValueError(f"{role} has no specialization")
        if ROLES[role] == "Mobile or console" and any(
            value.casefold() not in {"mobile", "console"} for value in values
        ):
            raise ValueError("Game role specialization must be mobile or console")
