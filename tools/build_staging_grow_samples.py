"""Compile the frozen fictional Grow walkthrough. No account, model or network.

Run with Python 3.12 and --check to compare with the iPhone bundle. The inputs
are simulated literal extracts and tentative findings, not a provider transcript.
Only the selector is shared with the worker. Nothing here issues a live receipt.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "semantic" / "src"))
sys.path.insert(0, str(ROOT))
from written_ontology import anchor_selection as gain
from tools.staging_photo_anchors import compile_review

OUTPUT = ROOT / "WrittenStaging" / "GrowSamples.json"

# Each record carries a fictional observation, a literal Luna extract, and a
# pair of unverified Sol propositions. The third inference is never shown or
# asserted. It represents the uncertainty the two answers could help resolve.
SOURCES = [
    ("apple_calendar", "Apple Calendar", "Events",
     "Saturday mornings · Trail run · 4 events", "Trail run",
     "running", "I run on trails.", "I run with a group.", "running_meetups"),
    ("google_calendar", "Google Calendar", "Events",
     "Thursday evenings · Pottery studio · 3 events", "Pottery studio",
     "pottery", "I make pottery.", "I throw pots on a wheel.", "ceramics_practice"),
    ("outlook_calendar", "Outlook Calendar", "Events",
     "Friday lunch · Campus choir rehearsal · 6 events", "Campus choir rehearsal",
     "choir", "I sing in a choir.", "I’ve performed with a choir.", "choral_concerts"),
    ("apple_music", "Apple Music", "Media",
     "Device library · Broadway cast recordings · 42 plays", "Broadway cast recordings",
     "musicals", "I enjoy musicals.", "I sing along to show tunes.", "musical_theater_karaoke"),
    ("apple_podcasts", "Apple Podcasts", "Media",
     "Saved episodes · The hidden history of city streets · 5 episodes",
     "The hidden history of city streets",
     "history", "I like learning about the history of cities.",
     "I look up the history of places I visit.", "historical_walking_tours"),
    ("youtube", "YouTube", "Media",
     "Liked videos · Sourdough starter rescue and shaping a loaf", "Sourdough starter rescue",
     "bread", "I bake bread.", "I keep a sourdough starter.", "sourdough_baking"),
    ("crunchyroll", "Crunchyroll", "Media",
     "Watch history · Seven episodes of a volleyball anime", "volleyball anime",
     "anime", "I like sports anime.", "I watch sports anime with friends.", "anime_watch_parties"),
    ("prime_video", "Prime Video", "Media",
     "Watch history · Three detective films on consecutive Fridays", "detective films",
     "mysteries", "I enjoy detective movies.", "I try to solve the mystery before the ending.",
     "movie_sleuthing"),
    ("amazon", "Amazon", "Lifestyle",
     "Order history · Folding chess set with magnetic pieces", "Folding chess set",
     "chess", "I play chess.", "I’ve played chess in a club.", "organized_chess"),
    ("duolingo", "Duolingo", "Interests",
     "Course progress · Korean · 21-day streak", "Korean",
     "korean", "I’m learning Korean.", "I practice Korean with other people.", "language_exchange"),
    ("steam", "Steam", "Games",
     "Recently played · Cooperative puzzle games · 12 hours", "Cooperative puzzle games",
     "puzzles", "I like co-op puzzle games.", "I play co-op games with a regular teammate.",
     "cooperative_game_nights"),
    ("twitch", "Twitch", "Games",
     "Following · Three speedrunning channels", "speedrunning",
     "speedruns", "I watch speedruns.", "I follow speedrunning records.", "record_attempt_streams"),
    ("chewy", "Chewy", "Pets",
     "Saved pet profile · Pembroke Welsh corgi · Red and white", "Pembroke Welsh corgi",
     "corgi", "I have a corgi.", "I’ve taught a dog tricks.", "corgi_training"),
    ("petco", "Petco", "Pets",
     "Order history · Freshwater aquarium plants and water test strips", "Freshwater aquarium plants",
     "aquarium", "I look after a freshwater aquarium.", "I design underwater landscapes.",
     "planted_tank_care"),
]

PHOTO = dict(evidence="Selected photo · A red and white corgi by a river",
             claim="A red and white corgi by a river")
# A fixed set of authorized descriptions. Durations model sequential work;
# no photo library, timestamps, real images or live model calls are needed.
PHOTOS = [
    dict(**PHOTO, durationMs=400,
         card=dict(id="photo_dogs", text="I enjoy photographing dogs.")),
    dict(evidence="Selected photo · Street market with fruit stalls", claim="Street market",
         durationMs=350, card=dict(id="photo_markets", text="I like exploring street markets.")),
    dict(evidence="Selected photo · Yarn and a half-knitted scarf", claim="half-knitted scarf",
         durationMs=550, card=dict(id="photo_knit", text="I knit.")),
    dict(evidence="Selected photo · A colorful mural by a bridge", claim="A colorful mural",
         durationMs=300, card=dict(id="photo_murals", text="I look for street art on my walks.")),
]
PERSONALITY = dict(
    evidence="I grew up in Tokyo. On trips I collect café recommendations, "
             "then wander down side streets with friends until we find something unexpected.",
    claim="I grew up in Tokyo.",
)

# Fixed Sol candidates from the whole sample. Never infer corgi ownership
# from a picture, or chess participation from a purchase. The device filters
# by positive answers and explicit vetoes before taking at most eight.
# Each row includes one other unresolved hypothesis, used only for ranking.
GLOBAL = [
    ("game_nights", "I bring friends together for game nights.",
     ("amazon_chess", "steam_puzzles"), "hosting_games"),
    ("gifts", "I like making gifts for friends.",
     ("google_calendar_pottery", "youtube_bread"), "handmade_gifts"),
    ("chess_travel", "I pack a chess set when I travel.", "amazon_chess", "travel_games"),
    ("dog_walks", "I pick walking routes my corgi will enjoy.", "chewy_corgi", "dog_friendly_trips"),
    ("trail_travel", "I look for running trails when I visit a new city.",
     "apple_calendar_running", "running_holidays"),
    ("local_ceramics", "I bring back handmade ceramics from trips.",
     "google_calendar_pottery", "artisan_markets"),
    ("live_music", "I like finding local concerts when I travel.",
     "outlook_calendar_choir", "live_performances"),
    ("stage", "I’ve planned a trip around seeing a musical.", "apple_music_musicals", "theater_trips"),
    ("tours", "I like taking walking tours of historic neighborhoods.",
     "apple_podcasts_history", "neighborhood_history"),
    ("bakeries", "I bring ideas home from bakeries I visit.", "youtube_bread", "new_bread_recipes"),
    ("animation", "I like visiting places I recognize from anime.",
     "crunchyroll_anime", "animation_locations"),
    ("film_night", "I pick the movie for mystery nights with friends.",
     "prime_video_mysteries", "group_film_nights"),
    ("language", "I’d like to use Korean on my next trip.", "duolingo_korean", "language_travel"),
    ("escape_rooms", "I like doing escape rooms with friends.", "steam_puzzles", "group_puzzles"),
    ("gaming_events", "I watch speedrunning marathons with friends.",
     "twitch_speedruns", "shared_live_streams"),
    ("aquascapes", "I visit aquariums for ideas for my own tank.",
     "petco_aquarium", "aquatic_design"),
    ("river", "I gravitate toward riverside walks.", "photos", "waterfront_excursions"),
    ("markets", "I try local markets before restaurants on a trip.", "photo_markets", "travel_food"),
    ("cafes", "I keep a map of cafés I want to try.", None, "cafe_hopping"),
    ("detours", "I’m usually the one suggesting a detour.", None, "spontaneous_plans"),
]


def estimate(qid, *links):
    return dict(id=qid, p=50, links=[dict(claim=target, yes=y, no=n) for target, y, n in links])


def connection(source, name, group, evidence, claim, tag, statement, detail, related):
    root = f"{source}_{tag}"
    follow = root + "_detail"
    # A No largely resolves both related hypotheses. A Yes leaves enough
    # uncertainty for a follow-up. Skip contributes no evidence either way.
    plan = gain.build_plan([root, follow], {follow: 1, related: 1}, [
        estimate(root, (follow, 65, 1), (related, 74, 6)),
        estimate(follow, (related, 90, 16)),
    ])
    cards = [dict(id=root, text=statement), dict(id=follow, text=detail)]
    if root == "chewy_corgi":
        cards[0]["pet"] = True
    return dict(id=source, name=name, group=group, evidence=evidence, claim=claim,
                cards=cards, tree=gain.tree(plan))


def global_candidates():
    candidates = {}
    estimates = []
    weights = {}
    for key, text, trigger, target in GLOBAL:
        qid = "global_" + key
        # For broad claims, one positive connection is enough to ask. A
        # correction about chess, for example, need not veto games on Steam.
        requires = list(trigger) if isinstance(trigger, tuple) else ([trigger] if trigger else [])
        blocked = requires if len(requires) == 1 else []
        candidates[qid] = dict(id=qid, text=text, requires=requires, blockedBy=blocked)
        weights[target] = 1
        # With distinct targets, filtering this order at runtime is equivalent
        # to ranking the eligible subset. Reserve ties for curated input order.
        estimates.append(estimate(qid, (target, 86, 14) if trigger else (target, 76, 24)))
    plan = gain.build_plan(list(candidates), weights, estimates)
    return [candidates[key] for key in gain.shortlist(plan, limit=len(candidates))]


def samples():
    return {"sources": [connection(*sample) for sample in SOURCES], "photoReview": compile_review(),
            "photo": PHOTO, "photos": PHOTOS, "personality": PERSONALITY, "global": global_candidates()}


def render():
    return json.dumps(samples(), ensure_ascii=False, indent=2) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != render():
            raise SystemExit("Regenerate GrowSamples.json with tools/build_staging_grow_samples.py")
        print("Frozen Grow samples agree with the anchor selector.")
    else:
        OUTPUT.write_text(render(), encoding="utf-8")
