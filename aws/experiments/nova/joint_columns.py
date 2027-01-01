"""Optional wire format for the joint prompt. No selection or claim inference."""
from itertools import groupby
import json


_LEADS = """Earlier leads are [source,subject,form,relation,status,support,
counterevidence,testimony,group scope or empty]."""
_GROUPS = """Earlier source_leads are [source,form,relation,status,group scope or empty,items].
Each item is [subject,support] or [subject,support,counterevidence,testimony].
Omitted lists are empty. Each item is a separate proposition."""
_ROWS = "Records are [id,source,action,date,content,event]."
_BLOCKS = """In records.evidence a single row is [id,source,action,date,content,event].
A block is [source,action,date,rows] with rows [id,content,event], or
[source,action,rows] with rows [id,date,content,event]. Shared fields apply
to each individual row. Cite only the original id."""


def _encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False,
                      separators=(",", ":"))


def _leads(leads):
    groups = {}
    for source, subject, form, relation, status, support, against, testimony, scope in leads:
        key = source, form, relation, status, scope
        item = [subject, support]
        if against != [] or testimony != []:
            item.extend([against, testimony])
        groups.setdefault(key, []).append(item)
    return [[*key, items] for key, items in groups.items()]


def _blocks(evidence):
    """Arrange only adjacent rows. Pick the shortest exact representation per run."""
    for (source, action), run in groupby(evidence, lambda row: (row[1], row[2])):
        rows = list(run)
        if len(rows) == 1:
            yield rows[0]
            continue
        mixed = [[source, action, [[n, date, content, event]
                                  for n, _, _, date, content, event in rows]]]
        dated = []
        for date, sequence in groupby(rows, lambda row: row[3]):
            same = list(sequence)
            if len(same) == 1:
                dated.append(same[0])
            else:
                dated.append([source, action, date, [[n, content, event]
                                                    for n, _, _, _, content, event in same]])
        yield from min((rows, dated, mixed), key=lambda option: len(_encode(option)))


def _expand(blocks):
    for entry in blocks:
        if len(entry) == 6:
            yield entry
        elif len(entry) == 4:
            source, action, date, rows = entry
            for n, content, event in rows:
                yield [n, source, action, date, content, event]
        else:
            source, action, rows = entry
            for n, date, content, event in rows:
                yield [n, source, action, date, content, event]


def unpack(packet):
    """Restore the original ledger order and every lead, including duplicates."""
    leads = []
    for source, form, relation, status, scope, items in packet["source_leads"]:
        for item in items:
            subject, support, against, testimony = [*item, [], []] if len(item) == 2 else item
            leads.append([source, subject, form, relation, status, support, against, testimony, scope])
    records = packet["records"]
    return dict(packet, source_leads=leads,
                records=dict(records, evidence=list(_expand(records["evidence"]))))


def _canonical(packet):
    return _encode(dict(packet, source_leads=sorted(packet["source_leads"], key=_encode)))


def pack(guide, packet):
    """Fail closed on guide drift or any round-trip difference except lead order."""
    if guide.count(_LEADS) != 1 or guide.count(_ROWS) != 1:
        raise ValueError("Expected the joint inventory prompt")
    records = packet["records"]
    compact = dict(packet, source_leads=_leads(packet["source_leads"]),
                   records=dict(records, evidence=list(_blocks(records["evidence"]))))
    if _canonical(unpack(compact)) != _canonical(packet):
        raise ValueError("Joint prompt did not round trip")
    return guide.replace(_LEADS, _GROUPS).replace(_ROWS, _BLOCKS), compact
