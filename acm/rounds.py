"""Select a sealed study without altering the original v1 runtime or evaluator."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor,as_completed
import json
from pathlib import Path
import re
import sys
import time

from . import registry, study
from .base import DATA,ROOT,REPORTS,TRACES,Invalid,Fault,check,digest,fingerprint,load,save
from .dispatch import Directory,Dispatch,Indexed
from .engine import Runtime,judge_request
from .provider import Limit,version
from .stats import decide


def plan(name):
    if name=="v1":
        return registry.plan(name)
    check(name=="v2","unknown protocol")
    return load(DATA/"v2.json")


def registration(snapshot=True):
    v1=registry.verify("v1",snapshot=snapshot)
    spec=plan("v2")
    slots=registry.allocate(spec)
    check(len(slots)==20 and len({s["id"] for s in slots})==20,"unbalanced schedule")
    check(sum(spec["tasks"][s["task"]]["turns"]+1 for s in slots)==spec["max_normal_sessions"],"bad budget")
    scope=["acm/rounds.py","acm/dispatch.py","experiments/acm/dispatch.json","experiments/acm/v2.json",
           "tests/support/dispatch_reference.py","experiments/acm/v1.lock.json"]
    return dict(protocol="v2",inherits=v1["sha256"],slots=slots,model=v1["model"],
                inputs={k:digest((ROOT/k).read_bytes()) for k in scope})


def freeze(name):
    if name=="v1":
        return registry.freeze(name)
    check(name=="v2","unknown protocol")
    version()
    path=DATA/"v2.lock.json"
    check(not path.exists(),"existing registration")
    lock=registration()
    lock.update(created=registry.stamp(),python=sys.version.split()[0])
    lock["sha256"]=fingerprint(lock)
    with path.open("x",encoding="utf8",newline="\n") as f:
        json.dump(lock,f,ensure_ascii=False,indent=2)
        f.write("\n")
    return lock["sha256"]


def verify(name,snapshot=True):
    if name=="v1":
        return registry.verify(name,snapshot=snapshot)
    check(name=="v2","unknown protocol")
    lock=load(DATA/"v2.lock.json")
    check(lock["sha256"]==fingerprint({k:v for k,v in lock.items() if k!="sha256"}),"bad registration")
    expected=registration(snapshot=snapshot)
    for k,v in expected.items():
        check(lock[k]==v,"protocol changed: "+k)
    return lock


class DispatchTrial(Runtime):
    """Same schema, receipts, budget enforcement and last-step scoring as the first study."""
    def __init__(self,subject,limits):
        arm=subject["arm"]
        base={**subject,"arm":"D" if arm=="E" else arm}
        super().__init__(base,limits)
        self.subject=subject.copy()
        self.parent=fingerprint([subject,limits])
        if arm=="E":
            self.shelf=Directory()
        elif arm=="C":
            self.shelf=Indexed()
        self.job=Dispatch(subject["variant"])
        check(self.schema["properties"]["work"]==self.job.schema,"work contract drift")


def contrast(cards):
    """Compare D and E with the identical A/B/C comparator, never with the better of D/E."""
    outcomes={}
    for label in ("D","E"):
        main=[]
        extra=[]
        for c in cards:
            s=c["subject"]
            if s["arm"] not in ("A","B","C",label):
                continue
            view={**c,"subject":{**s,"arm":"D" if s["arm"]==label else s["arm"]}}
            (main if s["phase"]=="primary" else extra).append(view)
        if len(main)!=12:
            return {}
        primary=decide(main,"ledger")
        outcomes[label]={"primary":primary}
        if len(extra)==4:
            outcomes[label]["combined"]=decide(main+extra,"ledger",primary["best"])
        if label=="E":
            for part in outcomes[label].values():
                part["groups"]["E"]=part["groups"].pop("D")
    check(outcomes["D"]["primary"]["best"]==outcomes["E"]["primary"]["best"],"comparator drift")
    result=outcomes["E"]
    result["full_start"]=outcomes["D"]
    result["primary"]["retest"]=sorted(set(result["primary"]["retest"]+outcomes["D"]["primary"]["retest"]))
    return {"ledger":result}


def replay(card,slot,limits,*,root=None,name="v1"):
    if name=="v1":
        return study.replay(card,slot,limits,root=root)
    check(name=="v2" and slot==card["subject"] and limits==card["limits"],"allocation mismatch")
    rt=DispatchTrial(slot,limits)
    prompts=[]
    for i,step in enumerate(card["steps"],1):
        prompt,schema=rt.request()
        call=step["call"]
        reply=study.assert_call(call,prompt,schema)
        if root:
            check(study.read_final(root/slot["id"]/f"turn-{i:02}",prompt,schema)[1]==call,"raw step")
        check(rt.accept(reply,call)==step,"step mismatch")
        prompts.append(prompt)
    prompt,schema=judge_request(rt.job)
    study.assert_call(card["judge"],prompt,schema)
    if root:
        check(study.read_final(root/slot["id"]/"judge",prompt,schema)[1]==card["judge"],"raw judge")
    check(rt.card(card["judge"])==card,"grade mismatch")
    return rt,prompts


def subject(meter,slot):
    root=meter.root/slot["id"]
    limits=meter.spec["tasks"][slot["task"]]
    if (root/"card.json").is_file():
        return load(root/"card.json")
    if (root/"failure.json").exists():
        return None
    begin=time.monotonic()
    if not (root/"allocation.json").exists():
        save(root/"allocation.json",dict(started=registry.stamp(),subject=slot))
    try:
        rt=DispatchTrial(slot,limits)
        while not rt.finished:
            turn=len(rt.steps)+1
            folder=root/f"turn-{turn:02}"
            prompt,schema=rt.request()
            reply,call=study.metered(meter,folder,prompt,schema)
            save(folder/"result.json",rt.accept(reply,call))
            print("dispatch",slot["arm"],slot["variant"],turn,study.charge(call),flush=True)
        save(root/"sources.json",rt.shelf.raw())
        save(root/"submission.json",rt.job.deliverable())
        if any(re.search(r"(?:策略|实验组|condition|arm)[ =：:]*[ABCDE](?:组|\b)",entry["note"])
               for entry in rt.job.submissions.values()):
            meter.stop()
            raise Fault("possible blinding leak")
        prompt,schema=judge_request(rt.job)
        _,judge=study.metered(meter,root/"judge",prompt,schema,rt.job)
        card=rt.card(judge)
        save(root/"timing.json",dict(ended=registry.stamp(),seconds=round(time.monotonic()-begin,3)))
        save(root/"card.json",card)
        print("DONE",slot["arm"],slot["variant"],card["grade"]["quality"],flush=True)
        return card
    except Limit:
        meter.stop()
        raise
    except Exception as e:
        text=str(e)[:280] if type(e) in (Fault,Invalid) else type(e).__name__
        save(root/"failure.json",dict(ended=registry.stamp(),error=text))
        print("MISSING",slot["arm"],slot["variant"],text,flush=True)
        if any(k in text for k in ("boundary","built-in","blinding")):
            meter.stop()
        return None


def block(meter,slots):
    results=[]
    with ThreadPoolExecutor(max_workers=meter.spec["concurrency"]) as pool:
        work=[pool.submit(subject,meter,s) for s in slots]
        for f in as_completed(work):
            try:
                result=f.result()
                if result:
                    results.append(result)
            except Exception:
                meter.stop()
                for item in work:
                    item.cancel()
                raise
    return results


def run(name,run_id):
    if name=="v1":
        return study.study(name,run_id)
    check(name=="v2" and re.fullmatch("[a-z0-9-]{1,36}",run_id),"invalid run")
    lock=verify(name)
    spec=plan(name)
    version()
    check(load(REPORTS/"v1"/"results.json")["status"]=="ended","finish v1 before running v2")
    root=TRACES/name/run_id
    root.mkdir(parents=True,exist_ok=True)
    gate=root/"active"
    with gate.open("x") as f:
        f.write(registry.stamp())
    try:
        check(not (root/"ended.json").exists() and not (root/"halted.json").exists(),"run closed")
        meter=study.Meter(root,lock,spec)
        cards=[]
        for i in range(1,4):
            cards+=block(meter,[s for s in lock["slots"] if s["variant"]==i])
        decisions=contrast(cards)
        save(root/"primary.json",decisions)
        retests=[s for s in lock["slots"] if s["phase"]=="retest" and
                 decisions.get("ledger",{}).get("primary",{}).get("retest")]
        cards+=block(meter,retests)
        save(root/"ended.json",dict(utc=registry.stamp(),valid=len(cards),retests=[s["id"] for s in retests]))
        print("CLOSED",len(cards),flush=True)
    except Limit as e:
        save(root/"halted.json",dict(utc=registry.stamp(),reason=str(e)))
        raise
    finally:
        gate.unlink()
