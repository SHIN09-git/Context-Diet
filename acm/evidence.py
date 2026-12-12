"""Observable quantities only. A missing field never turns into a zero price."""
from __future__ import annotations

from collections import Counter
import json
from statistics import median
from .base import digest, encode, size
from .provider import charge
from .stats import decide
from .actions import diagnostics


def partial_sum(rows,key):
    values=[r.get(key) for r in rows]
    return sum(values) if all(v is not None for v in values) else None


def cost(calls):
    parts=[c["usage"] for c in calls]
    totals={k:partial_sum(parts,k) for k in ("input_tokens","output_tokens","cached_input_tokens","reasoning_output_tokens")}
    return dict(**totals,tokens=sum(map(charge,calls)),seconds=round(sum(c["seconds"] for c in calls),3),
                count=len(calls),peak_input=max((u["input_tokens"] for u in parts),default=None),
                peak_turn=max((charge(c) for c in calls),default=None),money=None)


def check_option(value):
    return any(value.get(k) for k in ("edits","probes","test","finish","draft","reviews","wave"))


def activity(card):
    """A changed next view is distinct from a successful business outcome."""
    actions=Counter()
    visible=Counter()
    rejected=Counter()
    mode_bytes=Counter()
    restored=Counter()
    n=memo_bytes=management_bytes=management_only=management_only_tokens=0
    prior=set()
    changes=set()
    trace=card["steps"]
    for i,row in enumerate(trace):
        value=json.loads(row["call"]["answer_text"])
        if value["memo"]:
            memo_bytes+=size(value["memo"])
        if value["memory"]:
            management_bytes+=size(encode(value["memory"]))
            n+=1
            if not check_option(value["work"]):
                management_only+=1
                management_only_tokens+=charge(row["call"])
        for field in row["rejected"]:
            rejected[field]+=1
        for op in row["memory"]:
            actions[op["op"]]+=1
            if not op["ok"]:
                rejected["context"]+=1
        for event in row["applied"]:
            ref=event["ref"]
            if event["visible"]:
                visible[event["op"]]+=1
            if event["recovered"]:
                restored["exact_loads"]+=1
                if ref in prior:
                    restored["recovered"]+=1
                else:
                    restored["first_seen"]+=1
            if event["visible"] and event["op"] in ("summarize","drop"):
                changes.add(ref)
        for page in row["view"]["pages"]:
            if page["mode"]!="summary":
                prior.add(page["ref"])
            mode_bytes[page["mode"]]+=page["bytes"]
    return dict(actions=dict(actions),visible=dict(visible),rejected=dict(rejected),loaded=dict(restored),
                distinct_removed_or_summarized=len(changes),governance_turns=n,management_only=management_only,
                management_only_tokens=management_only_tokens,action_bytes=management_bytes,memo_bytes=memo_bytes,
                mode_bytes=dict(mode_bytes),unobserved_last_actions=len(trace[-1]["memory"]),
                search_bytes=sum(s["view"]["search_bytes"] for s in trace),
                overflows=sum(bool(s["view"]["overflow"]) for s in trace),
                peak_bytes=max(s["view"]["bytes"] for s in trace),prompt_bytes=sum(s["view"]["bytes"] for s in trace))


def recovery_events(card):
    """For every attempted exact load, count original deliveries and earlier visibility."""
    prior=set()
    counts=Counter()
    last={}
    events=[]
    for row in card["steps"]:
        turn=row["view"]["turn"]
        for e in row["applied"]:
            ref=e["ref"]
            if e["op"] in ("restore","pin","read") and ref:
                counts[ref]+=1
                events.append(dict(ref=ref,turn=turn,op=e["op"],exact=e["visible"],
                              recovered=e["recovered"],seen_before=ref in prior,sequence=counts[ref],
                              previously_reduced_at=last.get(ref)))
        prior.update(p["ref"] for p in row["view"]["pages"] if p["mode"]!="summary")
        # The current reply can only change the *next* view.
        for op in row["memory"]:
            if op["ok"] and op["op"] in ("drop","summarize"):
                last[op["ref"]]=turn
    return events


def per_trial(card,timing):
    worker=cost([s["call"] for s in card["steps"]])
    judge=cost([card["judge"]])
    act=activity(card)
    grade=card["grade"]
    return dict(**card["subject"],quality=grade["quality"],raw=grade["raw"],automatic=grade["auto"]["points"],
                blind=grade["blind"],late_errors=grade["auto"]["late_errors"],completed=grade["completed"],
                qualified=grade["qualified"],critical=len(grade["violations"]),worker=worker,judge=judge,
                whole_tokens=worker["tokens"]+judge["tokens"],timing=timing,activity=act,
                loads=recovery_events(card),transitions=diagnostics(card),card_hash=card["hash"])


def field_observations(card,rt,prompts):
    """Exact late recall is observable for ledger seals, not for intent or tacit story knowledge."""
    if rt.job.name!="ledger":
        return []
    data=rt.job.data
    records=[]
    for wave in range(1,5):
        steps=[s for s in card["steps"] if any(a["op"]=="submit" and a["wave"]==wave for a in s["actions"])]
        if not steps:
            continue
        turn=steps[-1]["view"]["turn"]
        for row in rt.job.submissions[wave]["rows"]:
            k=row["id"]
            if hasattr(rt.job,"observed_sources"):
                values=rt.job.observed_sources(wave,k)
            else:
                item=data[0][k]
                bag=item["bag"]
                values=[("seal",item["seal"],"book/"+k[0]),("stub",data[1][bag]["stub"],"bag/"+str(1+(int(bag[1:])-1)//24))]
            for field,value,src in values:
                in_prompt=[t for t,p in enumerate(prompts[:turn],1) if value in p]
                ref=src+"@1"
                last_request=prompts[turn-1]
                returns=[]
                for t in range(2,turn+1):
                    if t not in in_prompt or t-1 in in_prompt or not any(s<t-1 for s in in_prompt):
                        continue
                    preceding=card["steps"][t-2]["memory"]
                    now=card["steps"][t-1]
                    for receipt,outcome in zip(preceding,now["applied"],strict=True):
                        if not outcome["visible"]:
                            continue
                        if outcome["op"]=="search":
                            if ref not in receipt.get("matches",[]):
                                continue
                            # Require a literal match in the injected search result itself.
                            segment=prompts[t-1].split("\n搜索命中\n",1)[-1].split("\n\n[",1)[0]
                            snippets=rt.shelf._search(receipt["text"],ref)
                            if not any(value in hit and hit in segment for hit in snippets):
                                continue
                        elif not (outcome["recovered"] and outcome["ref"]==ref):
                            continue
                        found=dict(turn=t,op=outcome["op"])
                        if found not in returns:
                            returns.append(found)
                records.append(dict(id=k,field=field,wave=wave,ref=ref,turn=turn,correct=row[field]==value,
                                    present=value in last_request,seen=in_prompt,returns=returns,
                                    original_sha256=digest(value)))
    return records


def analyze_rows(rows):
    per_task={}
    for task in sorted({r["task"] for r in rows}):
        per_task[task]={}
        for arm in sorted({r["arm"] for r in rows if r["task"]==task}):
            members=[r for r in rows if r["arm"]==arm and r["task"]==task]
            n=len(members)
            q=sum(r["qualified"] for r in members)
            w=[r["worker"] for r in members]
            tok=sum(c["tokens"] for c in w)
            entire=sum(c["whole_tokens"] for c in members)
            fields=[x for r in members for x in r.get("fields",[])]
            counts=lambda field:dict(sum((Counter(r["activity"][field]) for r in members),Counter()))
            per_task[task][arm]=dict(n=n,quality=[r["quality"] for r in members],
                median=median(r["quality"] for r in members),completed=sum(r["completed"] for r in members),
                qualified=q,critical=sum(r["critical"] for r in members),cost_per_qualified=tok/q if q else None,
                with_review_per_qualified=entire/q if q else None,
                worker=tok,entire=entire,judge=entire-tok,inputs=partial_sum(w,"input_tokens"),
                outputs=partial_sum(w,"output_tokens"),cache=partial_sum(w,"cached_input_tokens"),
                reasoning=partial_sum(w,"reasoning_output_tokens"),peak=max(r["peak_input"] for r in w),
                peak_turn=max(r["peak_turn"] for r in w),calls=sum(r["count"] for r in w),
                wall_seconds=round(sum(r["timing"]["seconds"] for r in members),3),
                process_seconds=round(sum(r["seconds"] for r in w),3),
                late_errors=sum(r["late_errors"] for r in members),rejected=counts("rejected"),
                actions=counts("actions"),visible=counts("visible"),loaded=counts("loaded"),
                operations=dict(sum((Counter(r["transitions"]["outcomes"]) for r in members),Counter())),
                restore_requests=sum(r["transitions"]["restore_requests"] for r in members),
                exact_restores=sum(r["transitions"]["exact_restores"] for r in members),
                lookups=len(fields),raw_field_gaps=sum(not f["present"] for f in fields),
                correct_fields=sum(f["correct"] for f in fields),reappeared=sum(bool(f["returns"]) for f in fields),
                correct_after_return=sum(f["correct"] and bool(f["returns"]) for f in fields),
                memo_bytes=sum(r["activity"]["memo_bytes"] for r in members),
                operation_bytes=sum(r["activity"]["action_bytes"] for r in members),
                management_only_tokens=sum(r["activity"]["management_only_tokens"] for r in members))
    return per_task


def decisions(cards,spec):
    """Keep the initial decision fixed even when a fourth block changes rank."""
    if spec["id"]=="limit":
        return {}
    if spec["id"]=="v2":
        from .rounds import contrast
        return contrast(cards)
    outcomes={}
    for task in spec["tasks"]:
        arms=spec["arms_selected"]
        main=[c for c in cards if c["subject"]["phase"]=="primary" and c["subject"]["task"]==task]
        if len(main)!=len(arms)*spec["primary_repeats"]:
            continue
        comparison=decide(main,task,arms=arms)
        outcomes[task]=dict(primary=comparison)
        extra=[c for c in cards if c["subject"]["phase"]=="retest" and c["subject"]["task"]==task]
        if len(extra)==len(arms):
            outcomes[task]["combined"]=decide(main+extra,task,comparison["best"],arms=arms)
    return outcomes
