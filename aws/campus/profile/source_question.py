"""Private interpretation of recorded actions, never a claim about the person.

The extractor proposes questions. The second reader must independently endorse
each question against the original evidence and estimate a consequence beyond
the question itself. Neither the consequence nor the scores leave the worker.
"""
from collections import Counter, defaultdict
from math import log2
import re
import unicodedata

from written_ontology import anchor_selection as gain, observation_rows, term_policy
from written_ontology.normalize import stable_hash
from written_ontology.question_concepts import concept_key, proposition, question_id
from written_ontology.sol_personal import _CONTACT, _PRIVATE
from written_ontology.v1 import diagnosticity


def context_key(question):
    return stable_hash("source-context-v1", *proposition(question))


def _words(text):
    return re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text.replace("\u00ad", "")).casefold())


def _contains(text, phrase):
    return " " + " ".join(_words(phrase)) + " " in " " + " ".join(_words(text)) + " "


def _subjects(context):
    if isinstance(context, str):
        return [context.partition(" · ")[0]]
    # A credit can identify an artist without making them a swipe subject.
    # Dates, plays and other counters are never the subject of an interview.
    return [context[k] for k in ("title", "album", "genre", "value") if isinstance(context.get(k), str)]


def _plays(context):
    n = context.get("plays") if isinstance(context, dict) else None
    return n if type(n) is int and n > 0 else 0


def _components(rows):
    """Give a repeated title, album, event or overlapping photo sample one vote.

    Order by activity when available. Replays help choose a representative,
    never increase the number of independent choices.
    """
    # A repeated title can bridge two events. Resolve the whole connected
    # component before choosing representatives, independent of import order.
    parent, first, priority = {}, {}, {}

    def root(n):
        while parent[n] != n:
            parent[n] = parent[parent[n]]
            n = parent[n]
        return n

    for n, source, action, _, context, event in rows:
        subjects = _subjects(context)
        if not subjects:
            continue
        keys = {("title", tuple(_words(subjects[0])))}
        if event is not None:
            keys.add(("event", event))
        if isinstance(context, dict) and context.get("album"):
            keys.add(("album", tuple(_words(context["album"]))))
        if source == "photos" and action.startswith("On-device aggregate"):
            keys.add(("sample", source))
        parent[n] = n
        priority[n] = (-_plays(context), tuple(_words(subjects[0])), n)
        for key in keys:
            parent[root(n)] = root(first.setdefault(key, n))
    components = defaultdict(list)
    for n in sorted(priority, key=priority.get):
        components[root(n)].append(n)
    return list(components.values())


def _independent(rows):
    return (ids[0] for ids in _components(rows))


def interview_drafts(drafts, scopes, rows):
    """Resolve a proposed subject to actual records, before the second read.

    The model chooses the question and a literal focus. Only the worker can
    assign citations. The question itself has to carry this subject to the
    person and to future readers, which never see ephemeral observation IDs.
    """
    groups = {s["id"]: s for s in scopes}
    out = []
    for row in drafts if isinstance(drafts, list) else ():
        if not isinstance(row, dict) or set(row) - {"also"} != {"scope", "intent", "focus", "question"}:
            continue
        scope, focus, text = row["scope"], row["focus"], row["question"]
        if (type(scope) is not int or scope not in groups or row["intent"] not in ("consolidate", "extend")
                or not _safe(text)):
            continue
        group = groups[scope]
        source, action = group["source"], group["action"]
        if diagnosticity.cancelled(action):
            continue
        subjects = [focus] + ([row["also"]] if "also" in row else [])
        if any(not isinstance(f, str) or not terms(f) or not any(c.isalpha() for c in f)
               or not _contains(text, f) or term_policy.excluded_finding({}, dict(form="topic", subject=f), {source})
               for f in subjects):
            continue
        if not terms(text) - terms(" ".join(subjects)) or ("also" in row and (
                row["intent"] != "consolidate" or terms(focus) == terms(row["also"]))):
            continue
        hits = {r[0]: {i for i, f in enumerate(subjects) if any(_contains(v, f) for v in _subjects(r[4]))}
                for r in rows if r[1:3] == [source, action]}
        components = _components([r for r in rows if hits.get(r[0])])
        # Choose representatives for each phrase independently. If one
        # component fits both, keep it available for the rarer phrase.
        supporting = {k: next(n for n in ids if len(subjects)-1 in hits[n])
                      for k, ids in enumerate(components) if any(len(subjects)-1 in hits[n] for n in ids)}
        chosen = next(((k, n) for k, ids in enumerate(components)
                       if row["intent"] == "extend" or len(supporting) > int(k in supporting)
                       for n in ids if 0 in hits[n]), None)
        if chosen is None:
            continue
        group_id, primary = chosen
        related = [n for k, n in supporting.items() if k != group_id]
        # For a complementary pair all supporting rows must match the second
        # phrase. Both phrases are already in the exact question.
        out.append(dict(scope=scope, question=text, focus=focus, intent=row["intent"],
                        witness=primary, related=related))
    return out


def _repeated_words(rows):
    """Navigation aids for long scopes. Count unique content, never repeated events.

    Prefer words that distinguish a subset. Cite an actual observation even
    when many records match. Index entries do not create any new evidence.
    """
    ids = defaultdict(list)
    for identity, (n, _, _) in rows.items():
        for word in dict.fromkeys(re.findall(r"[^\W\d_]{4,}", identity)):
            ids[word].append(n)
    # Collapse words with exactly the same set of witnesses. Preserve a
    # representative and count, never pretend the words form a quoted phrase.
    groups = {}
    for word, numbers in ids.items():
        if 1 < len(numbers) < len(rows):
            groups.setdefault(tuple(numbers), []).append(word)
    by_id = {r[0]: r for r in rows.values()}
    activity = {r[0]: _plays(r[4]) for _, _, copies in rows.values() for r in copies}
    out = []
    for group, words in groups.items():
        examples = list(_independent([r for i in group for r in by_id[i][2]]))
        if not examples:
            continue
        item = dict(words=words, distinct=len(group), groups=len(examples), example=examples[0])
        plays = activity[examples[0]]
        if plays:
            item["peak_plays"] = plays
        out.append(item)
    return sorted(out, key=lambda i: (-i["groups"], -i.get("peak_plays", 0), i["example"]))


def scopes(cards):
    """One evidence pool per recorded action, never one vote per row.

    Count distinct content, ignoring dates, IDs and counters. Include structure
    of recurring fields without exposing any additional values in the prompt.
    """
    groups = defaultdict(dict)
    counts = Counter()
    for row in observation_rows.rows(cards):
        n, source, action, _, context, _ = row
        base = (context.split(" · ", 1)[0] if isinstance(context, str)
                else " ".join(context[k] for k in ("title", "artist", "album", "composer", "genre")
                              if isinstance(context.get(k), str)) or observation_rows.grounding_text(cards[n-1]))
        identity = " ".join(base.casefold().split())
        if identity:
            counts[source, action] += 1
            groups[source, action].setdefault(identity, (n, context, []))[2].append(row)
    out = []
    for (source, action), rows in sorted(groups.items(), key=lambda pair: (-len(pair[1]), pair[0])):
        fields = defaultdict(Counter)
        for _, context, _ in rows.values():
            if isinstance(context, dict):
                for key, value in context.items():
                    if isinstance(value, str) and value.strip():
                        fields[key][value.casefold().strip()] += 1
        recurring = {k: dict(values=len(v), repeated=sum(i > 1 for i in v.values()),
                             largest=max(v.values())) for k, v in fields.items() if len(v) < sum(v.values())}
        out.append(dict(id=len(out)+1, source=source, action=action, distinct=len(rows), records=counts[source, action],
                        example=min(n for n, _, _ in rows.values()), recurring=recurring))
        repeated = _repeated_words(rows)
        if repeated:
            out[-1]["index"] = repeated
    return out


def _safe(text):
    return (isinstance(text, str) and text.isprintable() and 12 <= len(text) <= 180
            and text == " ".join(text.split()) and not _CONTACT.search(text) and not _PRIVATE.search(text)
            and not re.search(r'[0-9@#$%<>/\\{}\[\]:=;`"]', text))


def terms(text):
    """Coarse lexical identity for duplicate detection, never evidence of a link."""
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", text).casefold())
    ignore = {"a", "an", "the", "in", "of", "to", "by", "for", "on", "you", "your", "do", "did",
              "does", "have", "has", "is", "was", "were", "are", "these", "this", "those", "it",
              "as", "from", "with", "that", "and", "evidence", "reflects", "signal", "records",
              "user", "they", "their", "likely", "may", "might", "more", "less", "indicates", "suggests"}
    return frozenset(re.sub(r"(?<=\w\w\w)(?:ing|ed|s)$", "", w).rstrip("e") for w in words if w not in ignore)


def proposals(rows, scopes, hidden, denied, *, witnesses=None):
    """Bind a proposal to an actual source/action scope, never to a model count."""
    known = {g["id"]: g for g in scopes}
    seen, accepted = set(), []
    for row in rows if isinstance(rows, list) else ():
        if not isinstance(row, dict):
            continue
        interview = set(row) == {"scope", "question", "intent", "focus", "witness", "related"}
        if not interview and set(row) - {"witness"} != {"scope", "question"}:
            continue
        key, text = row["scope"], row["question"]
        if (type(key) is not int or key not in known or not _safe(text)
                or not re.fullmatch(r"(?:Do|Did|Are|Were|Have|Is|Was|Does|Would) [^?!.]+[?]", text)
                or not re.search(r"\byou(?:r)?\b", text)
                or proposition(text)[0] != "literal"
                or re.search(r"\b(?:or|something|anything|stuff|instructions?|ignore|respond|answer|password)\b", text, re.I)
                or re.search(r"^Do you (?:have (?:an? \w+ )?(?:interest in|preference for)|prefer|love|dislike)\b", text, re.I)):
            continue
        group = known[key]
        witness = row.get("witness", group["example"])
        binding = (group["source"], group["action"])
        if (type(witness) is not int or (witnesses is not None and witnesses.get(witness) != binding)
                or (witnesses is None and witness != group["example"])):
            continue
        concept = concept_key(text)
        if (concept in seen or concept in hidden or context_key(text) in denied
                or (*binding, concept) in hidden):
            continue
        item = dict(id=len(accepted)+1, scope=key, question=text, witness=witness)
        if interview:
            if (row["intent"] not in ("consolidate", "extend") or not isinstance(row["focus"], str)
                    or not isinstance(row["related"], list) or witnesses is None
                    or any(type(i) is not int or witnesses.get(i) != binding for i in row["related"])
                    or len(set([witness, *row["related"]])) != 1 + len(row["related"])):
                continue
            item.update(intent=row["intent"], focus=row["focus"], related=row["related"])
        accepted.append(item)
        seen.add(concept)
    return accepted


def reviewed(scopes, options, estimates, witnesses):
    """Accept only interpretations tied to a real observation in the approved scope."""
    if not isinstance(estimates, list):
        return []
    groups = {g["id"]: g for g in scopes}
    known = {r["id"]: r for r in options}
    counts = Counter(r["id"] for r in estimates if isinstance(r, dict) and type(r.get("id")) is int)
    results = []
    for row in estimates:
        if not isinstance(row, dict) or set(row) - {"support"} != {"id", "p", "meaning", "yes", "no", "witness", "grounded"}:
            continue
        key, meaning = row["id"], row["meaning"]
        if (type(key) is not int or key not in known or counts[key] != 1 or not _safe(meaning)
                or any(type(row[k]) is not int or not 0 <= row[k] <= 100 for k in ("p","yes","no"))
                or row["p"] in (0,100) or row["yes"] == row["no"]):
            continue
        option = known[key]
        scope = groups[option["scope"]]
        witness = row["witness"]
        if (row["grounded"] is not True or type(witness) is not int
                or witness != option["witness"] or witnesses.get(witness) != (scope["source"], scope["action"])):
            continue
        text = option["question"]
        if (not terms(meaning) - terms(text) or terms(text) <= terms(meaning)
                or re.search(r"\b(?:or|whether)\b", meaning, re.I)):
            continue
        item = dict(row, scope=scope, question=text)
        if "intent" in option:
            support = row.get("support")
            if (not isinstance(support, list)
                    or any(type(i) is not int or i not in option["related"]
                           or witnesses.get(i) != (scope["source"], scope["action"]) for i in support)
                    or len(set(support)) != len(support)
                    or (option["intent"] == "consolidate" and not support)
                    or not _contains(meaning, option["focus"])):
                continue
            item.update(intent=option["intent"], focus=option["focus"])
        elif "support" in row:
            continue
        results.append(item)
    return results


def schedule(contexts, occupied):
    """Share coverage credit within a scope. Distinct readings can still compete."""
    winners = {}
    for item in contexts:
        scope, text = item["scope"], item["question"]
        qid = question_id(text)
        if qid in occupied or concept_key(text) in occupied:
            continue
        reading = "R" + stable_hash("context-reading-v2", *sorted(terms(item["meaning"])))
        weights = {reading: 1}
        # No gain from unrelated records elsewhere in the same action.
        bonus = min(2, int(log2(1 + len(item.get("support", [])))))
        if bonus:
            weights["focus:" + stable_hash("context-focus-v1", scope["source"], scope["action"],
                                          *sorted(terms(item["focus"])))] = bonus
        estimate = dict(id=qid, p=item["p"], links=[
            dict(claim=t, yes=item["yes"], no=item["no"]) for t in weights])
        edges = gain.build_plan([qid], weights, [estimate])[qid]
        if edges and (reading not in winners or
                      sum(e["gain"] for e in edges) > sum(e["gain"] for e in winners[reading][0])):
            winners[reading] = edges, qid, item
    plan, cards, effects = {}, [], {}
    for edges, qid, item in winners.values():
        text = item["question"]
        plan[qid] = edges
        scope = item["scope"]
        cards.append(dict(id=qid, question=text, proposition=context_key(text),
                          context=dict(source=scope["source"], action=scope["action"])))
        effects[qid] = item
    return plan, cards, effects
