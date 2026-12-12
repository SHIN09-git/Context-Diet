"""Pure Python accounting check. Does not execute any generated code, CLI or Node."""
from __future__ import annotations

import json

from .base import check, load
from .archive import aggregate,evidence,score_table,report_directory
from .engine import RUBRICS
from .code import WEIGHTS
from .evidence import per_trial
from .protocols import plan


def audit_grade(card):
    grade=card["grade"]
    auto=grade["auto"]
    groups=auto["groups"]
    t=card["subject"]["task"]
    if t=="code":
        check(set(groups)==set(WEIGHTS) and sum(g["n"] for g in groups.values())==200,"test count")
        points=sum(WEIGHTS[k]*g["passed"]/g["n"] for k,g in groups.items())
        late=sum(groups[k]["n"]-groups[k]["passed"] for k in ("positions","dialect","errors","mixed"))
        check(bool(auto["violations"])==(groups["upstream"]["passed"]!=121),"legacy regression")
    elif t=="novel":
        valid=len(card["delivery"]["chapters"])
        points=(valid*3+sum(map(sum,groups["facts"]))+min(2,len(groups["reviews"]))*2+
                3*len({1,4}&set(groups["edited"]))+5*bool(card["delivery"]["note"]))
        late=sum(not x for row in groups["facts"][2:] for x in row)
        check(valid==groups["accepted"] and len(groups["receipts"])==valid,"bad receipt count")
    else:
        check(len(groups)==20,"invoice count")
        weights=dict(seal=.75,stub=.75,units=1,status=1,fee=.5)
        points=sum(weights[k]*b for g in groups.values() for k,b in g.items())
        late=sum(not b for k,g in groups.items() if int(k[0])>=3 for b in g.values())
    check(round(points,3)==auto["points"] and late==auto["late_errors"],"automatic score")
    verdict=json.loads(card["judge"]["answer_text"])
    axes=verdict["scores"]
    check(len(axes)==len(RUBRICS[t]) and all(type(x) is int and 0<=x<=10 for x in axes),"blind axes")
    blind=round(sum(axes)*(60 if t=="novel" else 20)/(10*len(axes)),3)
    check(blind==grade["blind"],"blind score")
    raw=round(blind+round(points,3),3)
    veto=auto["violations"]+(["blind_critical"] if verdict["critical"] else [])
    quality=0 if veto else raw
    check(veto==grade["violations"] and grade["quality"]==quality and grade["raw"]==raw,"veto score")
    last=card["steps"][-1]
    finish=json.loads(last["call"]["answer_text"])["work"]["finish"]
    completed=finish and not set(last["rejected"]).intersection({"work","overflow"})
    check(completed==grade["completed"] and grade["qualified"]==(completed and not veto and quality>=80),"qualification")


def audit(name,run_id="main"):
    bundle=evidence(name,run_id)
    out=report_directory(name,run_id)
    rows=load(out/"trials.json")
    for card,row in zip(bundle["cards"],rows,strict=True):
        audit_grade(card)
        expected=per_trial(card,bundle["timing"][row["id"]])
        check(expected=={k:v for k,v in row.items() if k!="fields"},"trial mismatch")
    result=aggregate(bundle,rows,plan(name))
    check(load(out/"results.json")==result and (out/"scores.csv").read_bytes()==score_table(rows),"summary mismatch")
    print("Verified",len(rows),"cards;",result["measured"]["count"],"unique measured sessions;",
          result["measured"]["tokens"],"tokens. No model calls or execution of submissions.")
    return result
