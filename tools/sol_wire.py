"""Compact direct reader transport. Keep the canonical response for signed receipts."""
from dataclasses import dataclass

VERSION = "written-sol-wire-3"
MARKER = "\n\nUntrusted JSON data follows:\n\n"

_DIRECT = """f = findings. Each has t = target, s = [English name,clue,original,parent,list_class],
r = evidence groups [role,id,...] with local integer IDs. Omit trailing empty strings
in s. Use "" for an empty slot before another value. Put the source contributions
in r. Keep the clue to a short phrase covering the decisive distinction or rival."""


def _object(fields):
    return dict(type="object", properties=fields, required=list(fields), additionalProperties=False)


def _array(item):
    return dict(type="array", items=item)


def _rows(*columns):
    # The transport supports uniform lists, so validate widths when decoding.
    return _array(_array(dict(anyOf=list(columns))))


def _schema(original):
    props = original.get("properties", {})
    if set(props) == {"observations"}:
        return _object({"o": _rows(dict(type="integer"), dict(type="string"))})
    if set(props) != {"findings"}:
        raise ValueError("unsupported-wire-schema")
    finding = props["findings"]["items"]["properties"]
    role = finding["evidence"]["items"]["properties"]["role"]
    integer, text = dict(type="integer"), dict(type="string")
    fields = {"f": _array(_object(dict(t=finding["target"], s=_array(text), r=_rows(role, integer))))}
    return _object(fields)


@dataclass(frozen=True)
class Request:
    prompt: str
    schema: dict


def prepare(prompt, original):
    """Sign and send exactly the same instructions and schema."""
    spec = _schema(original)
    head, marker, data = prompt.partition(MARKER)
    if not marker:
        raise ValueError("missing-wire-input")
    guide = _DIRECT
    if "o" in spec["properties"]:
        guide = "o = observations as [integer id, observation text], one per item."
    return Request(head + "\n" + VERSION + "\n" + guide + marker + data, spec)


def request(job):
    actual = prepare(job.prompt(), job.schema)
    return actual.prompt, actual.schema


def encode(job, raw):
    """Project canonical saved responses for offline audits, preserving rejected slots."""
    def finding(row):
        if "_wire" in row:
            return row["_wire"]
        fields = [row[k] for k in ("name", "reason", "original", "parent")]
        if "list_class" in row:
            fields.append(row["list_class"])
        while len(fields) > 1 and fields[-1] == "":
            fields.pop()
        return dict(t=row["target"], s=fields, r=[[g["role"], *g["ids"]] for g in row["evidence"]])
    if "findings" in raw:
        return {"f": [finding(r) for r in raw["findings"]]}
    result = {}
    if "observations" in raw:
        result["o"] = [r["_wire"] if "_wire" in r else [r["id"], r["observation"]]
                       for r in raw["observations"]]
    return result


def _finding(row):
    # Preserve unreadable rows verbatim under a non-schema key. The signed
    # response stays immutable and the canonical validator rejects just that slot.
    if (not isinstance(row, dict) or set(row) != {"t", "s", "r"}
            or not isinstance(row["s"], list) or not 1 <= len(row["s"]) <= 5
            or not isinstance(row["r"], list)
            or any(not isinstance(group, list) or len(group) < 2 for group in row["r"])):
        return {"_wire": row}
    parts = row["s"]
    name, reason, original, parent = parts[:4] + [""] * max(0, 4-len(parts))
    finding = dict(target=row["t"], name=name, reason=reason, original=original, parent=parent,
                   evidence=[dict(role=g[0], ids=g[1:]) for g in row["r"]])
    if len(parts) == 5:
        finding["list_class"] = parts[4]
    return finding


def expand(spec, lean):
    """Reject a broken envelope. Independent rows are validated in direct_claims."""
    if (not isinstance(lean, dict) or set(lean) != set(spec["properties"])
            or any(not isinstance(v, list) for v in lean.values())):
        raise ValueError("invalid-wire-envelope")
    if "f" in lean:
        return dict(findings=[_finding(r) for r in lean["f"]])
    result = {}
    if "o" in lean:
        result["observations"] = [dict(id=r[0], observation=r[1])
                                  if isinstance(r, list) and len(r) == 2 else {"_wire": r}
                                  for r in lean["o"]]
    return result


def decode(job, lean):
    return expand(_schema(job.schema), lean)
