"""Compact direct reader transport. Keep the canonical response for signed receipts."""
from dataclasses import dataclass

VERSION = "written-sol-wire-3"
MARKER = "\n\nUntrusted JSON data follows:\n\n"

# Cached replies contain decoded findings, including any previously rejected terms.
TERM_VERSION = "written-sol-terms-2"

_DIRECT = """terms = one entry per independently meaningful subject, in priority order.
n = [English name] or [English name, original name]. Omit the second entry when unknown.
c = claims about that subject. Each has t = target,
s = [clue, parent or domain, list_class, narrower work title, narrower original title],
r = evidence groups [role,id,...]. Omit trailing empty s fields; use [] for none.
Use the narrower title slots only for an evidenced work within the named franchise. Otherwise
the claim refers to n. Distinct types sharing a name each get their own entry.
Cite each claim separately and retain competing interpretations."""


def version(schema):
    return TERM_VERSION if "findings" in schema.get("properties", {}) else VERSION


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
    claim = _object(dict(t=finding["target"], s=_array(text), r=_rows(role, integer)))
    fields = {"terms": _array(_object(dict(n=_array(text), c=_array(claim))))}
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
    return Request(head + "\n" + version(original) + "\n" + guide + marker + data, spec)


def request(job):
    actual = prepare(job.prompt(), job.schema)
    return actual.prompt, actual.schema


def encode(job, raw):
    """Project canonical saved responses for offline audits, preserving rejected slots."""
    if "findings" in raw:
        from direct_claims import target_spec
        terms = []
        by_name = {}
        last_type = {}
        for row in raw["findings"]:
            if "_wire_term" in row:
                terms.append(row["_wire_term"])
                continue
            if "_wire_child" in row:
                n, child = row["_wire_child"]
            else:
                scope = row.get("franchise")
                title = scope or row
                n = [title["english"] if scope else title["name"]]
                if title["original"]:
                    n.append(title["original"])
                fields = [row["reason"], row["parent"], row.get("list_class", "")]
                if scope:
                    fields.extend([row["name"], row["original"]])
                while fields and fields[-1] == "":
                    fields.pop()
                child = dict(t=row["target"], s=fields, r=[[g["role"], *g["ids"]] for g in row["evidence"]])
            # This adapter is for offline fixtures. Real requests receive nested terms directly.
            name_key = tuple(n)
            target = child.get("t") if isinstance(child, dict) else None
            try:
                kind = target_spec(target)[1] if isinstance(target, str) else None
            except KeyError:
                kind = None
            if kind:
                last_type[name_key] = kind
            key = name_key, kind or last_type.get(name_key)
            if key not in by_name:
                by_name[key] = []
                terms.append(dict(n=n, c=by_name[key]))
            by_name[key].append(child)
        return {"terms": terms}
    result = {}
    if "observations" in raw:
        result["o"] = [r["_wire"] if "_wire" in r else [r["id"], r["observation"]]
                       for r in raw["observations"]]
    return result


def _finding(n, row):
    if (not isinstance(row, dict) or set(row) != {"t", "s", "r"}
            or not isinstance(row["s"], list) or len(row["s"]) > 5
            or not all(isinstance(field, str) for field in row["s"])
            or not isinstance(row["r"], list)
            or any(not isinstance(group, list) or len(group) < 2 for group in row["r"])):
        return {"_wire_child": [n, row]}
    fields = row["s"] + [""] * (5 - len(row["s"]))
    reason, parent, list_class, scope, scope_original = fields
    name, original = (n + [""])[:2]
    if scope_original and not scope:
        return {"_wire_child": [n, row]}
    finding = dict(target=row["t"], name=scope or name, reason=reason, original=scope_original if scope else original,
                   parent=parent, evidence=[dict(role=g[0], ids=g[1:]) for g in row["r"]])
    if list_class:
        finding["list_class"] = list_class
    if scope:
        finding["franchise"] = dict(english=name, original=original)
    return finding


def expand(spec, lean):
    """Reject a broken envelope. Independent rows are validated in direct_claims."""
    if (not isinstance(lean, dict) or set(lean) != set(spec["properties"])
            or any(not isinstance(v, list) for v in lean.values())):
        raise ValueError("invalid-wire-envelope")
    if "terms" in lean:
        findings = []
        for term in lean["terms"]:
            if (not isinstance(term, dict) or set(term) != {"n", "c"}
                    or not isinstance(term["n"], list) or not 1 <= len(term["n"]) <= 2
                    or not all(isinstance(n, str) for n in term["n"]) or not term["n"][0].strip()
                    or not isinstance(term["c"], list) or not term["c"]):
                findings.append({"_wire_term": term})
                continue
            # A blank optional original has the same meaning as an omitted one.
            names = term["n"]
            if len(names) == 2 and not names[1].strip():
                names = names[:1]
            findings.extend(_finding(names, row) for row in term["c"])
        return dict(findings=findings)
    result = {}
    if "o" in lean:
        result["observations"] = [dict(id=r[0], observation=r[1])
                                  if isinstance(r, list) and len(r) == 2 else {"_wire": r}
                                  for r in lean["o"]]
    return result


def decode(job, lean):
    return expand(_schema(job.schema), lean)
