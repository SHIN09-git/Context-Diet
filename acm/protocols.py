"""Dispatch registered runs and budget a conditional hard-cap check without weakening A/B/C."""
from __future__ import annotations

import json
import random
import re

from . import rounds
from .base import DATA, ROOT, TRACES, REPORTS, check, digest, fingerprint, load, save
from .provider import Limit, quota, version
from .registry import stamp
from .study import Meter


def plan(name):
    return load(DATA/"limit.json") if name=="limit" else rounds.plan(name)


def limit_registry(snapshot):
    base=rounds.verify("v2",snapshot=snapshot)
    spec=plan("limit")
    slots=[]
    for i in range(1,4):
        s=dict(task="ledger",arm="E",variant=i,phase="primary")
        s["id"]=fingerprint(["limit",spec["seed"],s])[:16]
        slots.append(s)
    random.Random(spec["seed"]).shuffle(slots)
    sources=["acm/protocols.py","experiments/acm/limit.json","experiments/acm/v2.lock.json"]
    check(sum(spec["tasks"]["ledger"]["turns"]+1 for _ in slots)==spec["max_normal_sessions"],"cap reservation")
    return dict(protocol="limit",slots=slots,model=base["model"],inherits=base["sha256"],
                inputs={p:digest((ROOT/p).read_bytes()) for p in sources})


def freeze(name):
    if name!="limit":
        return rounds.freeze(name)
    lock=limit_registry(True)
    lock["created"]=stamp()
    lock["sha256"]=fingerprint(lock)
    with (DATA/"limit.lock.json").open("x",encoding="utf8",newline="\n") as f:
        json.dump(lock,f,ensure_ascii=False,indent=2)
        f.write("\n")
    return lock["sha256"]


def verify(name,snapshot=True):
    if name!="limit":
        return rounds.verify(name,snapshot=snapshot)
    lock=load(DATA/"limit.lock.json")
    check(lock["sha256"]==fingerprint({k:v for k,v in lock.items() if k!="sha256"}),"lock changed")
    for k,v in limit_registry(snapshot).items():
        check(lock[k]==v,"hard-cap protocol changed")
    return lock


def replay(card,slot,limits,*,root=None,name="v1"):
    return rounds.replay(card,slot,limits,root=root,name="v2" if name=="limit" else name)


def conditions(studies,windows):
    check(len(studies)==2,"two study records required")
    spec=plan("limit")
    reservations=[r for d in studies for r in d["meter"]["reservations"]]
    normal=sum(not r["extra"] for r in reservations)
    extra=len(reservations)-normal
    paused=sum(bool(x["view"]["overflow"]) for c in studies[1]["cards"] if c["subject"]["arm"]=="E"
               for x in c["steps"])
    reasons=[]
    if any(d["status"]!="ended" or d["missing"] for d in studies):
        reasons.append("incomplete_study")
    if not windows or any(w["used_percent"]>71 for w in windows):
        reasons.append("subscription_reserve")
    if paused:
        reasons.append("pressure_already_observed")
    if normal+spec["max_normal_sessions"]>764 or extra+spec["max_extra_sessions"]>17:
        reasons.append("reservation_insufficient")
    return dict(eligible=not reasons,reasons=reasons,measured_quota=windows,prior_regular=normal,
                prior_technical=extra,v2_directory_pauses=paused)


def run(name,run_id):
    if name!="limit":
        return rounds.run(name,run_id)
    from .archive import evidence,write_once,json_bytes
    check(re.fullmatch("[a-z0-9-]{1,36}",run_id),"bad run id")
    lock=verify(name)
    version()
    studies=[evidence(k) for k in ("v1","v2")]
    try:
        windows=quota()
    except Limit:
        windows=[]
    rule=conditions(studies,windows)
    rule.update(utc=stamp(),seal=lock["sha256"])
    root=TRACES/name/run_id
    root.mkdir(parents=True,exist_ok=True)
    write_once(root/"eligibility.json",json_bytes(rule))
    if run_id=="main":
        write_once(REPORTS/name/"eligibility.json",json_bytes(rule))
    if not rule["eligible"]:
        print("NOT ELIGIBLE",rule)
        return
    gate=root/"active"
    with gate.open("x") as f:
        f.write(stamp())
    try:
        meter=Meter(root,lock,plan(name))
        cards=rounds.block(meter,lock["slots"])
        save(root/"ended.json",dict(utc=stamp(),valid=len(cards),retests=[]))
        print("CLOSED",len(cards))
    except Limit as exc:
        save(root/"halted.json",dict(utc=stamp(),reason=str(exc)))
        raise
    finally:
        gate.unlink()
