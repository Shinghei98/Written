"""Aggregate frozen, independently reviewed source comparisons. No provider calls."""
from collections import Counter
from html import escape
import argparse
import os
from pathlib import Path
from statistics import median
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from consolidation_run import DEST,read,check,encode,adaptive,put
from discovery_report import write_private
from consolidation_review import prepare
from adaptive_compare import branches


def clean(value):
    return escape(" ".join(str(value).split()),quote=False).replace("|","&#124;").replace("[","&#91;")


def quality():
    prepare()
    pairs=read(DEST/"pairs.json")
    key=read(DEST/"pair-key.json")["key"]
    samples=read(DEST/"retention.json")
    items=pairs["items"]
    check(len(key)==len(items))
    voters=[read(DEST/f"judge-{i}.json") for i in (1,2)]
    check(all(len(v)==len(items) for v in voters))
    labels={s["source"]:s["name"] for s in read(adaptive.DEST/"partial-report.json")["stages"]}
    verdicts={}
    for i,item in enumerate(items):
        src=item["source"]
        verdicts[src]=[]
        for v in voters:
            j=v[i]
            check(j["source"]==src and isinstance(j["reason"],str) and j["reason"].strip())
            choice={}
            for k in ("opening","overall"):
                label=j[k]
                check(label in ("A","B","tie"))
                choice[k]="Tie" if label=="tie" else ("New" if label==key[i] else "Previous")
            verdicts[src].append(dict(**choice,reason=j["reason"]))
    lines=["# Private comparison of interview usefulness","",
           "Two independent AI reviewers saw anonymous pairs with sides randomized by source. "
           "They saw the questions, short explanations and alternatives. They had no prices, timing, "
           "version labels, raw import or answer key. This is a qualitative assessment of these decks. "
           "Only actual client replies can validate the personal conclusions.","",
           "## Review criteria","",clean(pairs["rubric"]),"",
           "## Previous adaptive trial and new consolidated trial","",
           "| Connection | Opening 1 | Opening 2 | Full deck 1 | Full deck 2 |",
           "|---|---|---|---|---|"]
    counts={}
    for src,(a,b) in verdicts.items():
        lines.append(f'| {clean(labels[src])} | {a["opening"]} | {b["opening"]} | '
                     f'{a["overall"]} | {b["overall"]} |')
    lines.extend(["","### Where reviewers agreed",""])
    for category in ("opening","overall"):
        count=Counter(a[category] if a[category]==b[category] else "Split" for a,b in verdicts.values())
        counts[category]=dict(count)
        lines.append(f'- **{category.title()}** · {count["New"]} new, {count["Previous"]} previous, '
                     f'{count["Tie"]} tied, {count["Split"]} split decisions.')
    lines.extend(["","## Source judgments",""])
    for (src,judges),letter in zip(verdicts.items(),key,strict=True):
        lines.extend(["### "+clean(labels[src]),"",
                      ("A is the new interview. B is the previous interview." if letter=="A"
                       else "A is the previous interview. B is the new interview."),""])
        for i,v in enumerate(judges,1):
            lines.append(f'- **Reviewer {i}** · {clean(v["reason"])}')
        lines.append("")
    write_private(DEST/"Usefulness.md","\n".join(lines))
    prev={(src,c[0]):c for src,group in samples["previous"].items() for c in group}
    new={(src,c[0]):c for src,group in samples["current"].items() for c in group}
    seen=set()
    assigned=set()
    rows=[]
    recovered=Counter()
    by_source={src:Counter() for src in labels}
    for result in read(DEST/"retention-check.json"):
        src=result["source"]
        old_key=(src,result["previous"])
        new_key=(src,result["current"])
        rating=result["rating"]
        check(old_key in prev and old_key not in seen and rating in {"same","related","missing"})
        seen.add(old_key)
        a=prev[old_key]
        if rating=="missing":
            check(new_key[1]==0)
            match="—"
        else:
            b=new[new_key]
            if rating=="same":
                check(new_key not in assigned and a[2]==b[2])
                assigned.add(new_key)
            match=f"#{b[0]} {clean(b[1])} ({clean(b[2])})"
        recovered[rating]+=1
        by_source[src][rating]+=1
        rows.append(f"| {clean(labels[src])} | #{a[0]} {clean(a[1])} ({clean(a[2])}) | {match} | {rating} |")
    check(seen==set(prev))
    text=["# Sampled claim recovery","",
          "A local AI reviewer compared a reproducible random sample of prior retained claims "
          "with the current retained inventory of the same source. The sample was drawn "
          "from the previous population before the new results were available. The reviewer "
          "saw subjects, relations and citation IDs. No group names, questions or model scores "
          "were supplied. Same requires the same proposition and relation, allowing renamed "
          "subjects. Each current claim can recover only one earlier claim. Related is a different "
          "claim about the same subject or a broader or narrower interpretation. Missing means "
          "the reviewer found no equivalent. This measures agreement between runs, not truth.","",
          f'**{recovered["same"]} of {len(rows)}** had an equivalent. Another {recovered["related"]} '
          f'were related and {recovered["missing"]} were missing. The sample follows the size of '
          'the prior inventories and is dominated by high-volume connections.',"",
          "| Source | Sample | Same | Related | Missing |","|---|---:|---:|---:|---:|",
          *[f'| {clean(labels[src])} | {sum(counts.values())} | {counts["same"]} | '
            f'{counts["related"]} | {counts["missing"]} |'
            for src,counts in by_source.items() if counts],"",
          "A source without a sampled claim has no row here. Small per-source samples cannot establish source-level recall.","",
          "| Source | Earlier claim | New claim | Review |","|---|---|---|---|",*rows]
    write_private(DEST/"Recall.md","\n".join(text)+"\n")
    counts["sample"]=dict(recovered)
    return counts


def summary():
    current=read(DEST/"report.json")["stages"]
    original=read(adaptive.DEST/"partial-report.json")
    paired=read(DEST/"comparison/comparison.json")
    metrics=read(DEST/"metrics.json")
    global_comparison=read(DEST/"discovery/comparison.json")
    check(len(current)==len(paired["stages"])+1 and metrics["finished"])
    check(current[-1]["source"]=="combined")
    lines=["# Private interview results","",
           "One Sol request per stage. Each call used the same screened observations as the "
           "previous run, with the new interview’s earlier simulated Yes answers. "
           "All four choices run locally. Only the selected history enters the next request. "
           "The last trial had no valid joint response. Paired figures include completed connections only.","",
           "## Matched connections","",
           "| Connection | Retained old → new | Groups | Deck ready old → new | Full request old → new | Estimated cost old → new |",
           "|---|---:|---:|---:|---:|---:|"]
    for s,p in zip(current[:-1],paired["stages"],strict=True):
        check(p["source"]==s["source"])
        a,b=p["previous"],p["new"]
        r=p["retained"]
        lines.append(f'| {clean(s["name"])} | {r["previous"]} → {r["new"]} | {len(s["groups"])} | '
                     f'{a["ready_seconds"]:.1f} → {b["ready_seconds"]:.1f} s | '
                     f'{a["seconds"]:.1f} → {b["seconds"]:.1f} s | '
                     f'${a["cost"]:.4f} → ${b["cost"]:.4f} |')
    totals=paired["totals"]
    a,b=totals["previous"],totals["new"]
    r=totals["retained"]
    active=[s for s in paired["stages"]
            if s["previous"]["distinct_questions"] and s["new"]["distinct_questions"]]
    time_note=[]
    if active:
        old,new=(median(s[side]["ready_seconds"] for s in active) for side in ("previous","new"))
        time_note=[f'On the {len(active)} connections with a nonempty deck in both trials, median '
                   f'readiness went from {old:.1f} to {new:.1f} seconds. The all-source median '
                   'includes decisions to ask nothing.',""]
    lines.extend([f'| **Total** | {r["previous"]} → {r["new"]} | {sum(len(x["groups"]) for x in current[:-1])} | '
                  f'{a["ready_seconds"]:.1f} → {b["ready_seconds"]:.1f} s | {a["seconds"]:.1f} → {b["seconds"]:.1f} s | '
                  f'${a["cost"]:.4f} → ${b["cost"]:.4f} |',"",
                  f'Median source readiness changed from {a["median_source_ready_seconds"]:.1f} to '
                  f'{b["median_source_ready_seconds"]:.1f} seconds. Ready includes validation and local installation '
                  "of a complete deck. The remainder of the request includes inventory generation. "
                  "The next stage needs the completed inventory. These clocks include the provider round trip "
                  "and exclude phone rendering and phone-to-worker networking.","",
                  *time_note,
                  f'{r["exact"]} of {r["previous"]} earlier retained claims have the same normalized subject and '
                  f'relation within the same source. {r["shared_rows"]} of {r["previous_rows"]} distinct earlier '
                  "cited observations were reused. Both counts omit the incomplete earlier final stage. "
                  "The separate Recall report compares meaning on a sample.","",
                  "## Branching on the matched connections","",
                  "| Measure | Previous | New |","|---|---:|---:|",
                  *[f'| {title} | {a[k]} | {b[k]} |' for title,k in (
                      ("Distinct questions","distinct_questions"),("Sources without a card","abstentions"),
                      ("Answer paths","paths"))],
                  *[f'| {title} | {a["reachable"][k]} | {b["reachable"][k]} |' for title,k in (
                      ("Cards with a continuation","eligible"),("Yes and No lead to different destinations","different"),
                      ("Of those, only one answer ends the stage","one_ends"))],"",
                  "The other differing destinations lead to two different questions. Shared routes can "
                  "still change claim status. Favourite records salience. Skip adds no testimony.","",
                  "## Personality and total usage",""])
    final=current[-1]
    groups=[g for s in current for g in s["groups"]]
    waiting=sum(g["status"]=="conditional" for g in groups)
    lines.extend([f'{len(groups)} consolidated propositions span the whole run. '
                  f'Conditional on an alternative path · {waiting}. The retained inventory includes '
                  f'{sum(s["retained"] for s in current)} claims on the simulated path, including '
                  f'{final["retained"]} at Personality. The group targets overlap that inventory. '
                  'Do not add the two totals together.',""])
    old=original["incomplete"]
    past=global_comparison["stages"][-1]
    lines.extend([f'The earlier adaptive Personality request ended without a plan after approximately '
                  f'{old["seconds"]:.1f} seconds and cost an estimated ${old["cost"]:.4f}. '
                  f'The new one took {final["ready_seconds"]:.1f} seconds to deliver its graph and '
                  f'{final["seconds"]:.1f} seconds in full, for ${final["cost"]:.4f}. '
                  f'The last complete discovery trial took {past["previous"]["seconds"]:.1f} seconds '
                  f'for Personality and cost ${past["previous"]["cost"]:.4f} for that stage.',"",
                  f'Total estimated Sol charges for the new run were **${metrics["cost"]:.4f}**. '
                  f'The previous attempt used ${a["cost"]+old["cost"]:.4f}, including its failed stage. '
                  f'The last complete discovery run used ${global_comparison["totals"]["previous"]["cost"]:.4f}. '
                  'All estimates exclude the earlier photo analysis, infrastructure and later profile processing.',"",
                  "## First question and all four continuations",""])
    if (DEST/"audit.json").exists():
        audit=read(DEST/"audit.json")
        check(audit["finished"] and audit["cost"]==metrics["cost"] and
              [s["source"] for s in audit["stages"]]==[s["source"] for s in current])
        blocked=[(stage["name"],record["worker_reservation"]) for stage,record in
                 zip(current,audit["stages"],strict=True) if not record["worker_reservation"]["allowed"]]
        lines[-2:-2]=["### Can the ordinary worker reserve this run?","",
                      "The private simulation used a separate, authorized spending limit. An offline "
                      "check serialized the same requests for the standard worker. It reserves the "
                      "conservative input byte bound and the entire output allowance before sending a request. "
                      "That amount includes prior spend. It is distinct from measured token cost.","",
                      *([f'- **{clean(name)}** would be blocked. The worker would reserve '
                         f'${g["reserved_total"]:.4f} in total, above its $2 limit.'
                         for name,g in blocked] or ["Every stage passed the worker reservation check."]),"",
                      "The local experiment measured early deck delivery. The existing worker handler waits "
                      "for the full response before installation. No phone timings were measured.",""]
    def title(s,k):
        return clean(next(n["question"] for n in s["wire"]["nodes"] if n["id"]==k)) if k else "End"
    def count(n,unit):
        return f'{n} {unit}' + ('' if n==1 else 's')
    for s in current:
        y=branches(s["wire"])
        lines.extend(["### "+clean(s["name"]),"",
                      " · ".join([count(len(s["groups"]),"consolidated claim"),
                                  count(s["retained"],"retained claim"),
                                  count(y["distinct_questions"],"distinct question"),
                                  count(y["paths"],"path")]),""])
        root=s["wire"]["root"]
        if not root:
            lines.extend(["No playable question.",""])
            continue
        node=next(n for n in s["wire"]["nodes"] if n["id"]==root)
        lines.extend(["**"+clean(node["question"])+"**",""])
        for choice in ("yes","no","skip","favourite"):
            lines.append(f'- {choice.title()} → {title(s,node["next"][choice])}')
        lines.append("")
    write_private(DEST/"Summary.md","\n".join(lines))


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--review",action="store_true")
    args=parser.parse_args()
    os.umask(0o077)
    if args.review:
        result=quality()
        put("quality.json",result,True)
        print(encode(result))
    else:
        summary()
