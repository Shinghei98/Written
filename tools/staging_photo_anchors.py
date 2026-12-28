"""Compile simulated Sol links for the offline, on-device Photos exercise.

Only the hypothetical relationships are frozen. The phone determines which
targets have evidence in the current sample and discounts links after each tap.
Nobody's photos, model replies or answer history are embedded in this fixture.
"""
from written_ontology import anchor_selection as gain


def cue(title, claim, labels, context=""):
    # Multiple labels in the same family contribute one vote per photo.
    # Context, when specified, must appear in that same image.
    return dict(title=title, text=claim, labels=labels.split(), context=context.split())


KITCHEN = "kitchen kitchen_room kitchen_countertop kitchen_oven stove pot_cooking cookware steamer_cookware"
TARGETS = {
    "guitar": cue("Guitar", "I play guitar.", "guitar"),
    "piano": cue("Piano", "I play the piano.", "piano"),
    "violin": cue("Violin", "I play the violin.", "violin"),
    "drums": cue("Drums", "I play drums.", "drum bongo_drum"),
    "concerts": cue("Concerts", "I go to concerts.", "concert"),
    "theater": cue("Theater", "I go to plays or musicals.", "theater"),
    "ballet": cue("Ballet", "I go to ballet performances.", "ballet ballet_dancer"),
    "orchestra": cue("Orchestra", "I go to orchestral performances.", "orchestra"),
    "hiking": cue("Trails", "I go hiking.", "hiking trail"),
    "climbing": cue("Climbing", "I go rock climbing.", "rock_climbing"),
    "camping": cue("Camping", "I go camping.", "camping tent"),
    "cycling": cue("Cycling", "I go cycling.", "bicycle cycling"),
    "skiing": cue("Skiing", "I ski.", "skiing ski_equipment ski_boot"),
    "snowboarding": cue("Snowboarding", "I snowboard.", "snowboard snowboarding"),
    "paddling": cue("Paddling", "I go kayaking or canoeing.", "kayak canoe"),
    "surfing": cue("Surfing", "I go surfing.", "surfing surfboard"),
    "sailing": cue("Sailing", "I go sailing.", "sailboat"),
    "waterfalls": cue("Waterfalls", "I seek out waterfalls.", "waterfall"),
    "lakes": cue("Lakes", "I seek out lakeside walks.", "lake"),
    "mountains": cue("Mountains", "I seek out mountain viewpoints.", "mountain canyon"),
    "coast": cue("Beaches", "I like taking walks on the beach.", "beach"),
    "chess": cue("Chess", "I play chess.", "chess"),
    "backgammon": cue("Backgammon", "I play backgammon.", "backgammon"),
    "cards": cue("Card games", "I play cards.", "poker play_card"),
    "museum": cue("Museums", "I visit museums.", "museum"),
    "castles": cue("Castles", "I visit castles and ruins.", "castle ruins"),
    "monuments": cue("Monuments", "I visit historical monuments.", "monument"),
    "painting": cue("Paintings", "I like looking at paintings.", "painting"),
    "sculpture": cue("Sculpture", "I seek out sculptures.", "statue"),
    "street_art": cue("Street art", "I look for street art.", "graffiti"),
    "bread": cue("Bread", "I bake bread.", "bread white_bread", KITCHEN),
    "pastry": cue("Pastries", "I make pastries.", "pastry croissant", KITCHEN),
    "dessert": cue("Desserts", "I bake cakes or cookies.", "cake cake_regular cookie cupcake", KITCHEN),
    "pasta": cue("Pasta", "I cook pasta.", "pasta spaghetti", KITCHEN),
    "soup": cue("Soup", "I make soup.", "soup", KITCHEN),
    "veg": cue("Vegetables", "I prepare vegetable dishes.", "vegetable salad", KITCHEN),
    "seafood": cue("Seafood", "I cook seafood.", "seafood", KITCHEN),
    "sushi": cue("Sushi", "I go out for sushi.", "sushi", "restaurant"),
    "ramen": cue("Ramen", "I go out for ramen.", "ramen", "restaurant"),
    "pizza": cue("Pizza", "I go out for pizza.", "pizza", "restaurant"),
    "curry": cue("Curry", "I go out for curry.", "curry", "restaurant"),
    "sweets": cue("Desserts", "I go out to try desserts.", "dessert pastry", "restaurant"),
    "walks": cue("Dog walks", "I walk a dog.", "dog canine", "leash"),
    "dog_park": cue("Dogs in parks", "I take a dog to the park.", "dog canine", "park"),
    "fetch": cue("Dogs playing", "I play fetch with a dog.", "dog canine", "frisbee ball"),
    "tennis": cue("Tennis", "I play tennis.", "tennis"),
    "basketball": cue("Basketball", "I play basketball.", "basketball"),
    "volleyball": cue("Volleyball", "I play volleyball.", "volleyball"),
    "soccer": cue("Soccer", "I play soccer.", "soccer"),
    "badminton": cue("Badminton", "I play badminton.", "badminton"),
    "orchids": cue("Orchids", "I care for orchids.", "orchid"),
    "bonsai": cue("Bonsai", "I care for bonsai trees.", "bonsai"),
    "herbs": cue("Herbs", "I grow herbs.", "herb rosemary", "garden plant"),
    "roses": cue("Roses", "I grow roses.", "rose", "garden plant"),
}

# Each candidate addresses an ambiguity shared by several activities, such
# as being the cook versus photographing somebody else's food. Numbers are
# illustrative P(target | yes) and P(target | no), never measured confidence.
QUESTIONS = [
    ("music", "Making music", "I play a musical instrument.", 64, 2, "guitar piano violin drums"),
    ("shows", "Live shows", "I make time to see live performances.", 70, 10, "concerts theater ballet orchestra"),
    ("outdoors", "Outdoor activities", "I plan trips around outdoor activities.", 71, 18,
     "hiking climbing camping cycling skiing snowboarding paddling surfing sailing"),
    ("mountain_sports", "Winter sports", "I go on trips to ski or snowboard.", 70, 3, "skiing snowboarding"),
    ("water", "Water sports", "I like getting out on the water myself.", 65, 4, "paddling surfing sailing"),
    ("scenery", "Scenic walks", "I pick walking routes for the scenery.", 67, 13,
     "hiking waterfalls lakes mountains coast"),
    ("games", "Tabletop games", "I play tabletop games with other people.", 66, 5, "chess backgammon cards"),
    ("sightseeing", "Sightseeing", "I make a point of visiting historic sites when I travel.", 67, 12,
     "castles monuments museum"),
    ("art", "Visual art", "I seek out art when I explore a city.", 69, 12, "museum painting sculpture street_art"),
    ("cook", "Home cooking", "I’m usually the one cooking the meals I photograph.", 72, 4,
     "pasta soup veg seafood bread pastry dessert"),
    ("bake", "Baking", "I bake from scratch.", 69, 3, "bread pastry dessert"),
    ("dining", "Dining out", "I like trying new restaurants.", 71, 18, "sushi ramen pizza curry sweets"),
    ("dogs", "Dog care", "I regularly take care of a dog.", 75, 5, "walks dog_park fetch"),
    ("sports", "Playing sports", "I play sports with friends.", 64, 8,
     "tennis basketball volleyball soccer badminton"),
    ("plants", "Gardening", "I grow plants myself.", 65, 5, "orchids bonsai herbs roses"),
]


def compile_review():
    ids, estimates, cards = [], [], []
    for key, topic, text, yes, no, targets in QUESTIONS:
        qid = "scan_" + key
        ids.append(qid)
        links = [dict(claim=t, yes=yes, no=no) for t in targets.split()]
        estimates.append(dict(id=qid, p=50, links=links))
        cards.append(dict(id=qid, topic=topic, text=text))
    plan = gain.build_plan(ids, {key: 1 for key in TARGETS}, estimates)
    for card in cards:
        card["links"] = plan[card["id"]]
    return dict(targets=TARGETS, questions=cards, minimum=gain.MIN_GAIN)
