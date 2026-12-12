"""Action-level diagnostics. No new scoring decisions are made here."""
from __future__ import annotations

from collections import Counter
import csv
import io
import json
from .base import check, digest, encode, size


def transitions(card):
    """Distinguish visibility, state transitions, never-seen loads and redundant requests."""
    seen=set()
    previous_queries=Counter()
    steps=card["steps"]
    changes=[]
    for i,step in enumerate(steps):
        view=step["view"]
        before={p["ref"]:p for p in view["pages"]}
        seen.update(k for k,p in before.items() if p["mode"]!="summary")
        next_step=steps[i+1] if i+1<len(steps) else None
        after={p["ref"]:p for p in next_step["view"]["pages"]} if next_step else {}
        newer={ref.split("@")[0] for ref in after}
        effects=next_step["applied"] if next_step else [None]*len(step["memory"])
        for operation,effect in zip(step["memory"],effects,strict=True):
            op=operation["op"]
            ref=operation.get("ref")
            key=ref.split("@")[0] if ref else operation["key"]
            old=before.get(ref,{})
            new=after.get(ref,{})
            query=(op,key,operation["text"])
            previous_queries[query]+=1
            record=dict(subject=card["subject"]["id"],turn=i+1,op=op,key=key,ref=ref,ok=operation["ok"],
                        before=old.get("mode","absent"),after=new.get("mode","absent") if next_step else None,
                        verified=bool(effect and effect["visible"]),seen=ref in seen,repeat=previous_queries[query]>1,
                        hits=operation.get("hits"),old_bytes=old.get("bytes",0),new_bytes=new.get("bytes",0))
            if not operation["ok"]:
                kind="rejected"
            elif not next_step:
                kind="no_next_turn"
            elif next_step["view"]["overflow"]:
                kind="capacity_interruption"
            elif op=="search":
                kind="hit" if record["verified"] else "miss"
            elif op=="drop" and key in newer and not new:
                kind="new_version"
            elif op=="drop" and not old:
                kind="already_hidden"
            elif not record["verified"]:
                kind="unconfirmed"
            elif op in {"read","restore","pin"}:
                check(new["sha256"]==operation["source"],"non-exact full-text load")
                if old.get("mode") in ("read","raw"):
                    kind="already_visible"
                elif ref in seen:
                    kind="restored"
                else:
                    kind="first_load"
            elif op=="drop":
                kind="removed"
            elif op=="summarize":
                check(new["sha256"]==digest(operation["text"]),"summary mismatch")
                kind="summarized"
            elif op=="first":
                kind="moved" if ref in before and next(iter(before))!=ref else "ordered"
            else:
                kind="state_set"
            record["result"]=kind
            changes.append(record)
    return changes


def diagnostics(card):
    events=transitions(card)
    outcomes=Counter(e["result"] for e in events)
    loads=[e for e in events if e["ok"] and e["seen"] and e["op"] in ("read","restore","pin")
           and e["before"] not in ("raw","read") and e["after"] is not None]
    displaced=sum(e["old_bytes"]-e["new_bytes"] for e in events if e["result"] in ("summarized","removed"))
    return dict(outcomes=dict(outcomes),exact_restores=sum(e["result"]=="restored" for e in loads),
                restore_requests=len(loads),repeated_searches=sum(e["op"]=="search" and e["repeat"] for e in events),
                confirmed_displaced_body_bytes=displaced)


def session_rows(card):
    for step in card["steps"]:
        data=step["call"]
        answer=json.loads(data["answer_text"])
        view=step["view"]
        yield dict(subject=card["subject"]["id"],role="actor",turn=view["turn"],thread=data["thread_sha256"],
                   prompt_sha256=view["sha256"],prompt_bytes=view["bytes"],answer_bytes=data["answer_bytes"],
                   seconds=data["seconds"],**data["usage"],active=len(view["pages"]),available=view["items"],
                   summaries=sum(p["mode"]=="summary" for p in view["pages"]),search_bytes=view["search_bytes"],
                   operations=len(answer["memory"]),handoff_bytes=size(answer["memo"]),
                   action_bytes=size(encode(answer["memory"])) if answer["memory"] else 0,
                   rejected=len(step["rejected"])+sum(not r["ok"] for r in step["memory"]))
    judge=card["judge"]
    yield dict(subject=card["subject"]["id"],role="review",turn=1,thread=judge["thread_sha256"],
               prompt_sha256=judge["prompt_sha256"],answer_bytes=judge["answer_bytes"],
               seconds=judge["seconds"],**judge["usage"])


def table(rows):
    stream=io.StringIO()
    if rows:
        fields=list(dict.fromkeys(k for row in rows for k in row))
        writer=csv.DictWriter(stream,fieldnames=fields,lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    return stream.getvalue().encode()
