"""Lossless, order-preserving packing for the student interview's input only."""
from itertools import groupby
from operator import itemgetter

import local_counter
from portfolio_review import check, encode


_ANSWERS = {
    "earlier_answers": ("earlier_rows", ("id", "source", "question", "answer", "subject",
                                         "form", "relation", "support")),
    "testimony": ("testimony_rows", ("id", "question", "answer", "subject", "form",
                                     "relation", "support")),
}


def _prefer_shorter(target, old, new, candidate):
    """Measure both alternatives with the worker's pinned local vocabulary."""
    check(new not in target)
    if not target[old]:
        return

    def size(key, value):
        return local_counter.count(encode({key: value}).encode())

    if size(new, candidate) < size(old, target[old]):
        target[new] = candidate
        del target[old]


def _evidence_runs(rows):
    # A run only shares metadata. Each observation keeps its ID and own event.
    for header, group in groupby(rows, key=itemgetter(1, 2, 3)):
        items = []
        for row_id, _, _, _, content, event in group:
            items.append([row_id, content] if event is None else [row_id, content, event])
        yield [*header, items]


def _lead_runs(rows):
    for header, group in groupby(rows, key=itemgetter(0, 2, 3, 4)):
        items = []
        for _, subject, _, _, _, support, against, testimony, scope in group:
            item = [subject, support, against, testimony, scope]
            # Trim from the right only. Interior placeholders bind later fields.
            for default in ("", [], []):
                if item[-1] != default:
                    break
                item.pop()
            items.append(item)
        yield [*header, items]


def pack(packet, *, joint: bool):
    """Pack only known shapes, retaining the original when a run is costlier."""
    records = dict(packet["records"])
    result = dict(packet, records=records)
    check("lead_runs" not in packet)
    _prefer_shorter(records, "evidence", "evidence_runs", list(_evidence_runs(records["evidence"])))
    if joint:
        _prefer_shorter(result, "source_leads", "lead_runs", list(_lead_runs(packet["source_leads"])))
    for key, (name, columns) in _ANSWERS.items():
        check(name not in result)
        rows = packet.get(key)
        if rows and all(isinstance(row, dict) and row.keys() == set(columns) for row in rows):
            _prefer_shorter(result, key, name, [[row[c] for c in columns] for row in rows])
    # Canonical JSON distinguishes numeric and boolean values as well as list order.
    check(encode(unpack(result)) == encode(packet), "Student packet changed during compression")
    return result


def unpack(packet):
    """Restore the original evidence, leads and answers before resolving IDs."""
    records = dict(packet["records"])
    result = dict(packet, records=records)
    if "evidence_runs" in records:
        check("evidence" not in records)
        evidence = []
        for source, action, date, rows in records.pop("evidence_runs"):
            check(isinstance(rows, list) and rows)
            for row in rows:
                check(isinstance(row, list) and 2 <= len(row) <= 3)
                event = row[2] if len(row) == 3 else None
                evidence.append([row[0], source, action, date, row[1], event])
        records["evidence"] = evidence
    if "lead_runs" in result:
        check("source_leads" not in result)
        leads = []
        for source, form, relation, status, rows in result.pop("lead_runs"):
            check(isinstance(rows, list) and rows)
            for row in rows:
                check(isinstance(row, list) and 2 <= len(row) <= 5)
                against, testimony, scope = row[2:] + [[], [], ""][len(row)-2:]
                leads.append([source, row[0], form, relation, status, row[1], against, testimony, scope])
        result["source_leads"] = leads
    for key, (name, columns) in _ANSWERS.items():
        if name in result:
            check(key not in result)
            answers = []
            for row in result.pop(name):
                check(isinstance(row, list) and len(row) == len(columns))
                answers.append(dict(zip(columns, row, strict=True)))
            result[key] = answers
    return result
