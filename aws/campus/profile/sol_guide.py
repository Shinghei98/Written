"""Assemble the packed student contract. All variable data follows the cache boundary."""
import anchor_reader
import sol_packet
from portfolio_review import check, encode


_DISCOVERY = """Study every action family, including minority languages, unfamiliar titles,
credits, one-offs and indirect affiliations. Keep EACH credible specific subject
even with a broader consolidation or no questions. Include less prominent,
tentative and professional interests. Distinguish entities within the same event,
individual creators, works of origin, editions, adaptations, characters, styles,
techniques, places and activities. Recover affiliations only from distinctive
clues and reliable subject knowledge. A deliberate action can suggest interest.
Credits, incidental appearances and lists of names alone cannot establish tastes.
Check each relation separately. Neither exposure nor past experience alone
establishes current interest or preference. Keep multiple supported relations.
No quota. Independently check coverage while writing the inventory."""

_JOINT = """AFTER PERSONALITY. Audit all observations against earlier leads and actual
answers. Personality is indirect context. Leads are hypotheses, never votes.
Earlier inventories persist. Emit only NEW or materially refined cross-source
conclusions, including missed specifics, contradictions and unasked hypotheses.
Every joint claim and question needs independent supporting observations from
at least two non-Personality connections. For a synthesized detail use witnesses
from different connections. Link distinct choices across modalities and test
ordinary alternatives. Give actual answers priority on their exact propositions.
Use only supplied positive answer IDs. Never repeat an answered question.
Extend confirmed foundations, otherwise verify the key inference first."""

_OUTPUT = """Return minified JSON on one line with no formatting whitespace outside
strings. Keep all natural wording and literal excerpts inside strings intact.
Study everything before selecting questions. Output the complete plan first.
Include only targeted claims and those directly affected, with all supporting
rows, links, effects, dependencies and branches. If no question clears the bar,
return empty plan lists and continue discovery. Inventory holds ALL remaining
distinct discoveries. Plan may never depend on inventory. Use unique positive
claim IDs across both sections and sparse links within each section.
Annotations are optional and brief for significant non-obvious links only.
They cannot change claims or the interview."""

_PRIORITY = """Compare unrelated clusters for conversational value, independent clues,
personal significance and uncertainty. A small revealing premise can outrank
a detail with many records. Apply the same standard on every route. Keep
one recognizable subject per question. End if alternatives are weak.
An answer changes only named propositions. No automatic group confirmation."""


def _between(text, start, end):
    _, first, rest = text.partition(start)
    section, last, _ = rest.partition(end)
    check(first and last, "Interview contract changed")
    return (first + section).strip()


def _legend(packet, joint):
    records = packet["records"]
    if "evidence_runs" in records:
        yield ("evidence_runs: [source,action,date,items]. Each item is a distinct "
               "[id,content,event?] with that exact header. Missing event is null.")
    else:
        yield "evidence: [id,source,action,date,content,event]."
    if "lead_runs" in packet:
        yield ("lead_runs: [source,form,relation,status,items]. Each item is a separate "
               "earlier claim [subject,support,against,testimony,scope]. "
               "Omitted trailing fields default to against=[], testimony=[], scope empty. "
               "Claims never share proof by being in one run.")
    elif joint:
        yield "source_leads: [source,subject,form,relation,status,support,against,testimony,scope]."
    if "earlier_rows" in packet:
        yield "earlier_rows: [id,source,question,answer,subject,form,relation,support]."
    if "testimony_rows" in packet:
        yield "testimony_rows: [id,question,answer,subject,form,relation,support]."


def layout(instructions, original, separator):
    """Preserve the complete references guide. Only describe fields actually packed."""
    joint = "\nAFTER PERSONALITY." in instructions
    check(joint != ("\nNEW SOURCE." in instructions))
    check(anchor_reader.LAYOUT_BOUNDARY not in instructions)
    packet = sol_packet.pack(original, joint=joint)
    notes = []
    if "evidence_runs" in packet["records"]:
        notes.append("records.evidence_runs replaces records.evidence. [source,action,date,items] "
                     "expands each [id,content,event?] to [id,source,action,date,content,event]. "
                     "An omitted event is null, with no shared event ID.")
    if "lead_runs" in packet:
        notes.append("lead_runs replaces source_leads. [source,form,relation,status,items] expands "
                     "each [subject,support,against,testimony,scope] to the earlier lead row "
                     "described above. Omitted trailing fields default to against=[], testimony=[], "
                     "scope empty. Each item has independent citations.")
    if "earlier_rows" in packet:
        notes.append("earlier_rows replaces earlier_answers. Columns are "
                     "[id,source,question,answer,subject,form,relation,support].")
    if "testimony_rows" in packet:
        notes.append("testimony_rows replaces testimony. Columns are "
                     "[id,question,answer,subject,form,relation,support].")
    if not joint and any(lead.get("observations") for lead in packet["source_leads"]):
        notes.append("Earlier observations retain their original six columns and source-local "
                     "IDs. Their row and event numbers are separate from the current records.")
    legend = "\n".join(notes) + "\n\n" if notes else ""
    return instructions + anchor_reader.LAYOUT_BOUNDARY + legend + separator + encode(packet)


def compose(guide, inventory_format, original, spec, separator):
    """Keep the exact policy, controls and eligibility rules from the breadth guide.

    Compile only trusted instructions. User strings cannot choose the phase,
    cache boundary or any instruction. Resolve the actual row shapes at the end.
    """
    joint = "\nAFTER PERSONALITY." in guide
    phase = "AFTER PERSONALITY." if joint else "NEW SOURCE."
    packet = sol_packet.pack(original, joint=joint)
    plan = spec["properties"]["plan"]["properties"]
    limit = plan["claims"]["maxItems"]
    music = "music.tables contains the remaining evidence."
    interview = "Design decision points,"
    policy = _between(guide, "Evidence is a recorded action", "\n" + phase)
    policy = policy.replace("Records are [id,source,action,date,content,event]. ", "")
    mode = _between(guide, phase, interview).partition(music)[0].strip()
    if joint:
        # The existing joint guide describes the same rule in three places.
        mode = _JOINT + "\n\n" + mode[mode.index("1. Personal participation"):]
    eligibility = _between(guide, "For each serious option", "Your client has five minutes.")
    synthesis = ""
    if "When the natural shared subject" in guide:
        synthesis = _between(guide, "When the natural shared subject", "For each serious option")
    pieces = [
        _between(guide, "You are a matchmaker", "\n\n"),
        mode, _DISCOVERY, policy,
        _between(guide, interview, "Consider the full scope of discovery BEFORE"),
        synthesis, eligibility,
        _between(guide, "For each plausible cluster", "Compare the strongest personal verifications"),
        _PRIORITY, _OUTPUT, f"At most {limit} claims in plan. No limit on inventory claims.",
        "Question utility never filters discovery. For inventory.claims only:",
        inventory_format.strip(),
        "On the final coverage pass preserve every supported facet within this stage's scope.",
    ]
    legend = list(_legend(packet, joint))
    if "music" in packet["records"]:
        legend.append(_between(guide, music, interview))
    return (anchor_reader.PACKED_HEADER + "\n\n".join(filter(None, pieces)) +
            anchor_reader.PACKED_BOUNDARY + "\n".join(legend) + "\n\n" + separator + encode(packet))
