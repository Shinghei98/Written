"""Shared criteria for whether an observation deserves a personal claim."""

VERSION = "claim-legitimacy-v2"

PLACE_POLICY = """Use only Visited and Lived in for the person's relationship to a place.
Keep hometown, school, job, family ties, trip purpose and wishes as cited context.
Keep dates, durations and frequency when supported. Group one outing once. A trip
plan, booking, layover or nearby destination alone cannot establish a completed visit.
Lived in requires an explicit personal statement. Repeated visits cannot establish
residence. Distinguish current and former residence only as reported at the time
of the statement. Leave timing unknown when unclear. Never expose a home address."""

# Keep this independent of discovery, account data, swipe outcomes and examples.
# The same criteria apply in verification, preview generation, final consolidation
# and blinded review of a previous deck.
POLICY = """First decide if the proposed claim would tell us something meaningful
about this person even if it were true. Separately assess evidence for that claim.
Only afterwards decide if asking is necessary. A False answer can resolve a useful
question. A predictable True answer can still be about a meaningless detail.

1. Identify what someone would choose, discuss, seek out or remember doing. Could a
person describe the interest naturally without recounting the record? A common generic
staple, scenery, object, visible motif or artificially combined attributes usually
describe the record. Require signs of choosing the feature itself. Work tasks and
necessary purchases need a clue of voluntary interest beyond getting the job done.
2. Test both neighbors in specificity. Move up when the modifier only names a setting,
format, expert subtask or isolated item's detail. Move down when the category says
almost nothing about preference. Stop at a recognizable subject with an independent
audience, pursuit, taste or story. A niche can qualify on one diagnostic choice.
An invented microcategory needs more than a single example or repetition in one
setting. Never replace an unsupported label with a speculative umbrella.
3. Pick the right relationship. Distinguish enjoying a result, following a creator,
collecting, practicing, trying once and visiting. A track can support its credited
creator. A tool or instruction can support possible participation. Neither proves
use, ongoing pursuit or enjoyment. A photo can be received, saved or taken by someone
else. Seeing a person or landmark does not establish who was there or went inside.
Preserve a memorable possible one-off without turning it into a continuing preference.
4. Compare answer value across the deck. Lead with a meaningful parent. Consolidate
wording variants and contextual refinements that add no useful independent choice.
Preserve separately selectable creators, practices, destinations and niches when they
add a real distinction. Do not copy a preference answer to a participation claim.
Keep details and source bindings as evidence when the card is removed. Reframing a
claim requires fresh support for its new meaning. Never infer the user's answer.""" + "\n\n" + PLACE_POLICY
