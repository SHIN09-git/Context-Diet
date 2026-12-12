"""Cross-study accounting and paired contrasts. No model, JavaScript or live source tree needed."""
from __future__ import annotations

import argparse
from collections import Counter
import json

from .archive import evidence, json_bytes, read_blob, safe, write_once
from .base import REPORTS, check, digest, load
from .evidence import cost
from .explorer import unpack,verify_document
from .portable import audit
from .protocols import conditions, verify
from .study import assert_call


def calibration():
    """Separate the live connectivity exercise from every scored comparison."""
    path=REPORTS/"calibration"/"ticket.json.gz"
    info=load(path.parent/"check.json")
    check(info["sha256"]==digest(path.read_bytes()),"pilot evidence changed")
    rows=read_blob(path)
    safe(rows)
    calls=[r["call"] for r in rows]
    check(len(rows)==4 and cost(calls)==info["usage"],"pilot cost mismatch")
    needle=digest("ticket63")[:12]
    for n,r in enumerate(rows,1):
        packet=r["packet"]
        answer=assert_call(r["call"],packet["prompt"],packet["schema"])
        check(r["answer"]==answer and r["exposure"]["turn"]==n and
              r["exposure"]["sha256"]==digest(packet["prompt"]),"pilot packet mismatch")
    shown=[needle in r["packet"]["prompt"] for r in rows]
    check(shown==info["literal_present"]==[True,False,False,True],"pilot visibility")
    summary=next(op for op in rows[0]["receipts"] if op["ok"] and op["op"]=="summarize")
    view=next(v for v in rows[1]["exposure"]["pages"] if v["ref"]==summary["ref"])
    check(view["mode"]=="summary" and digest(summary["text"])==view["sha256"] and
          summary["text"] in rows[1]["packet"]["prompt"],"pilot summary missing")
    check(any(op["ok"] and op["op"]=="search" and "halls@1" in op["matches"] for op in rows[2]["receipts"])
          and needle in rows[3]["answer"]["work"]["answer"],"pilot lookup")
    return calls


def totals(rows):
    """Include resources from failed trials when measuring the cost of one qualified result."""
    qualified=sum(int(r["qualified"]) for r in rows)
    worker=sum(r["worker"]["tokens"] for r in rows)
    reviews=sum(r["judge"]["tokens"] for r in rows)
    complete=worker+reviews
    relative=lambda x:x/qualified if qualified else None
    fields=[f for r in rows for f in r["fields"]]
    returned=[f for f in fields if f["returns"]]
    timely=[f for f in returned if any(e["turn"]==f["turn"] for e in f["returns"])]
    return dict(cards=len(rows),completed=sum(r["completed"] for r in rows),qualified=qualified,
        critical=sum(bool(r["critical"]) for r in rows),late_errors=sum(r["late_errors"] for r in rows),
        worker=worker,judge=reviews,total=complete,worker_per_qualified=relative(worker),
        total_per_qualified=relative(complete),actor_calls=sum(r["worker"]["count"] for r in rows),
        actor_seconds=round(sum(r["worker"]["seconds"] for r in rows),3),
        operations=dict(sum((Counter(r["transitions"]["outcomes"]) for r in rows),Counter())),
        exact_recoveries=sum(r["transitions"]["exact_restores"] for r in rows),
        recovery_requests=sum(r["transitions"]["restore_requests"] for r in rows),
        repeat_searches=sum(r["transitions"]["repeated_searches"] for r in rows),
        overflows=sum(r["activity"]["overflows"] for r in rows),
        fields=dict(submitted=len(fields),correct=sum(f["correct"] for f in fields),returned=len(returned),
                    correct_after_return=sum(f["correct"] for f in returned),on_submission=len(timely),
                    correct_on_submission=sum(f["correct"] for f in timely)))


def matched(rows,results):
    """Initial ranking is frozen. Sum the nominated nonautonomous controls across tasks as registered."""
    out={}
    for scope,include in (("primary",lambda x:x["phase"]=="primary"),("combined",lambda x:True)):
        tasks=results["decisions"]
        if not tasks or not all(scope in d for d in tasks.values()):
            continue
        base={t:d["primary"]["best"] for t,d in tasks.items()}
        pool=[r for r in rows if include(r) and r["task"] in tasks]
        selected=[r for r in pool if r["arm"]==base[r["task"]]]
        ref=totals(selected)
        policies={}
        for name in sorted({r["arm"] for r in pool}):
            group=[r for r in pool if r["arm"]==name]
            keys=lambda data:sorted((r["task"],r["variant"]) for r in data)
            check(keys(group)==keys(selected),"unmatched aggregate")
            arm=totals(group)
            arm.update(worker_ratio=arm["worker"]/ref["worker"],total_ratio=arm["total"]/ref["total"])
            policies[name]=arm
        out[scope]=dict(selected=base,control=ref,arms=policies)
    return out


def capacity(baseline,tight):
    earlier={r["variant"]:r for r in baseline if r["arm"]=="E" and r["phase"]=="primary"}
    compare=[]
    for r in sorted(tight,key=lambda r:r["variant"]):
        previous=earlier[r["variant"]]
        def case(x):
            return dict(id=x["id"],peak_bytes=x["activity"]["peak_bytes"],pauses=x["activity"]["overflows"],
                        completed=x["completed"],qualified=x["qualified"],critical=x["critical"],
                        late_errors=x["late_errors"],quality=x["quality"],worker=x["worker"]["tokens"],
                        total=x["whole_tokens"])
        compare.append(dict(variant=r["variant"],standard=case(previous),tight=case(r),
                            delta_quality=r["quality"]-previous["quality"]))
    return compare


def handoff(card,trial,prompts):
    """Trace correct literal fields seen only in the previous handoff at submission.

    This is a descriptive test, not a new score or proof of causal necessity.
    A literal duplicated in a draft or search hit is not exclusive to the handoff.
    """
    found=[]
    missing=0
    for f in trial["fields"]:
        if not f["correct"]:
            continue
        n=f["turn"]
        records=card["delivery"][str(f["wave"])]["rows"]
        value=next(row[f["field"]] for row in records if row["id"]==f["id"])
        check(digest(value)==f["original_sha256"],"literal mismatch")
        prompt=prompts[n-1]
        check((value in prompt)==f["present"],"different field exposure")
        missing+=value not in prompt
        if n==1:
            continue
        prev=card["steps"][n-2]
        if "memo" in prev["rejected"]:
            continue
        memo=json.loads(prev["call"]["answer_text"])["memo"]
        if value not in memo:
            continue
        segment="上次交接："+memo+"\n上次回执："
        check(prompt.count(segment)==1,"ambiguous handoff")
        exclusive=value not in prompt.replace(segment,"",1)
        found.append(dict(turn=n,wave=f["wave"],item=f["id"],field=f["field"],only_in_memo=exclusive))
    return dict(id=trial["id"],arm=trial["arm"],variant=trial["variant"],correct=sum(f["correct"] for f in trial["fields"]),
                correct_without_literal=missing,in_previous_memo=len(found),
                only_in_previous_memo=sum(x["only_in_memo"] for x in found),events=found)


def report():
    pilot=calibration()
    state=load(REPORTS/"limit"/"eligibility.json")
    check(state["seal"]==verify("limit",snapshot=False)["sha256"],"conditional check registration")
    studies={k:evidence(k) for k in ("v1","v2")}
    calculated=conditions(list(studies.values()),state["measured_quota"])
    check(calculated=={k:v for k,v in state.items() if k not in ("utc","seal")},"eligibility differs")
    if state["eligible"]:
        studies["limit"]=evidence("limit")
    else:
        check(not (REPORTS/"limit"/"checksums.json").exists(),"ineligible study has archived runs")
    controls={}
    summaries={}
    data={}
    calls=[]
    reservations=[]
    unknown=0
    for key,bundle in studies.items():
        result=audit(key)
        trials=load(REPORTS/key/"trials.json")
        data[key]=trials
        tracing=[]
        displayed=0
        if trials:
            html=(REPORTS/key/"index.html").read_bytes()
            displayed=verify_document(html,bundle,trials)
            for card,trial,shown in zip(bundle["cards"],trials,unpack(html)["rows"],strict=True):
                if trial["task"]=="ledger":
                    tracing.append(handoff(card,trial,[t["prompt"] for t in shown["turns"]]))
        if key!="limit":
            controls[key]=matched(trials,result)
        reservations.extend(bundle["meter"]["reservations"])
        measured=[r for r in bundle["observed"].values() if "thread" in r]
        calls.extend(measured)
        unknown+=result["unmeasured"]
        values=totals(trials)
        check(displayed==values["actor_calls"]+values["cards"],"missing requests in published viewer")
        extra=cost([x["call"] for x in bundle["extras"]])
        check(values["total"]+extra["tokens"]==cost(measured)["tokens"],"unassigned session cost")
        summaries[key]=dict(status=result["status"],results=values,displayed_packets=displayed,handoffs=tracing,
                            measured_extras=extra,elapsed_seconds=result["elapsed_seconds"],
                            missing=result["missing"],unmeasured=result["unmeasured"])
    ids=[s["thread"] for s in calls]+[r["thread_sha256"] for r in pilot]
    check(len(set(ids))==len(ids),"reused thread across pilot or studies")
    normal=sum(not r["extra"] for r in reservations)
    extra=len(reservations)-normal
    check(normal<=764 and extra<=17 and len(reservations)==len(calls)+unknown,"cumulative budget mismatch")
    return dict(registered=dict(regular=normal,technical=extra,unmeasured=unknown,measured=cost(calls)),
                calibration=cost(pilot),all_measured=cost(calls+pilot),studies=summaries,comparisons=controls,
                eligibility=state,capacity=capacity(data["v2"],data.get("limit",[])))


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--write",action="store_true",help="Create the summary once from already sealed evidence.")
    args=p.parse_args()
    result=report()
    path=REPORTS/"summary.json"
    if args.write:
        write_once(path,json_bytes(result))
    check(load(path)==result,"cross-study report differs")
    print("Reconciled",result["registered"]["measured"]["count"],"scored-study sessions and",
          result["calibration"]["count"],"separate calibration sessions.")


if __name__=="__main__":
    main()
