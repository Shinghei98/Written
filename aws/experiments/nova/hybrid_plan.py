"""One short verification interview, followed by independent full discovery."""
from copy import deepcopy

from jsonschema import Draft202012Validator

import breadth_plan as breadth
import consolidated_plan
import evidence_index
import hybrid_inventory
import pivotal_plan
import sol_anchors as core
from conditional_deck import Plan
from pivotal_rank import PivotalPlan
from portfolio_review import check, encode


# Keep the baseline outcome contract and the full discovery brief. Replace the
# duplicated ranking instructions, never search or edit the untrusted records.
INTERVIEW = """Choose the opener as if you had time for only one question.
What could you verify about this
person that would most change your understanding of them and what to ask next?
Choose a personally meaningful, specific premise explaining the strongest
pattern. Ask the simplest natural yes/no question that separates two plausible
readings. Check participation or a past attempt before achievement or routine.
A direct preference check can be best. A repeated description, shared word
or broad category alone says little about what this person voluntarily chose.
If that is all you have, keep the lead internally and omit the card.

Build a short conversation around that verification. On Yes check a newly
justified facet. On Favourite deepen it if useful. A requires child needs
an actual shared supporting row with its parent. Cite it in both, only if it
really supports both. Otherwise use a separately grounded independent card.
On No test the main rival if independently supported, before a niche detail.
A denial never confirms a rival. On Skip leave the family and change no claims.
Use on_yes (also Favourite) and on_no only to strengthen, weaken or suspend
other affected hypotheses. Stop when the remaining questions have low value.

"""

GROUPS = """A group consolidates a meaningful proposition without replacing its
constituents. One group per question in plan, optional important unasked groups
in inventory. target is a claim ID in the same section. members lists other
related claim IDs, possibly empty. Plan refers only to plan. why names the
personal distinction. rival names the strongest ordinary alternative. Keep
both very brief. A plan or purchase need not mean attendance or participation.
Check the common experience before individual details. An answer verifies
only the actual proposition. Count one event once.

scope personal means a chosen pursuit, taste, experience or affiliation.
Use instrumental for obligation, professional tools, coursework, administration
or incidental metadata. Retain these internally only. If work or study could
explain the pattern, use mixed only with a concrete sign of voluntary engagement
and set choice to that supporting row ID. Otherwise use instrumental. For other
scopes choice=0. No quota. A single check can stand alone.

"""


def prompt(state, records):
    base = consolidated_plan.prompt(state, records, inventory_guide=hybrid_inventory.INVENTORY)
    guide, marker, packet = pivotal_plan._packet(state, records, base)
    opening = consolidated_plan.adaptive.INTERVIEW.partition("plan.questions are distinct")[0]
    groups = consolidated_plan.MATCH.partition("For the inventory use concise subjects")[0]
    check(guide.count(opening) == guide.count(groups) == 1)
    guide = guide.replace("written-breadth-1", "written-hybrid-1", 1)
    guide = guide.replace(opening, INTERVIEW).replace(groups, GROUPS)
    return guide + evidence_index.GUIDE + "\n\n" + marker + encode(packet)


class HybridPlan(PivotalPlan):
    """Preserve a useful opener when it strictly preserves another terminal check."""
    def _select(self, state, picks, votes, reason):
        if not votes and len(picks) > 1 and state.limit > 1:
            redundant_starts = set()
            for n in picks:
                targets = set(self.rules[n]["next"].values())
                if len(targets) != 1:
                    continue
                target, = targets
                if target not in picks or set(self.rules[target]["next"].values()) != {-1}:
                    continue
                if self._priority(n) > self._priority(target):
                    continue
                first = Plan._select(self, state, [n], {}, reason)
                if not first.queue:
                    continue
                # A declared edge may be illegal after a denial or a skip.
                # Run the same interpreter the user will actually encounter.
                def keeps(choice):
                    child = self.advance(core._record(first, n, choice), n)._state
                    return child.queue and child.queue[0]["target"] == target
                if all(keeps(choice) for choice in core.CHOICES):
                    redundant_starts.add(target)
            picks = [n for n in picks if n not in redundant_starts]
        return super()._select(state, picks, votes, reason)


def generate(state, records, reader, authorize):
    spec = hybrid_inventory.schema(state.source_only, state.limit)
    check(authorize() is True)
    raw = reader(prompt(state, records), deepcopy(spec))
    check(authorize() is True and Draft202012Validator(spec).is_valid(raw))
    errors = {}
    restored = hybrid_inventory.decode(raw, errors, scoped=state.source_only)
    check(Draft202012Validator(breadth.schema(state.source_only, state.limit)).is_valid(restored))
    data = breadth.expand(restored, state.cards, errors)
    plan = HybridPlan(state, data, authorize)
    for n, message in errors.items():
        check(n not in plan._claims)
        plan.exclusions[n] = message
    return plan.open(state)
