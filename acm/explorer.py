"""Build a self-contained browser trace from verified evidence. No external URLs or CDNs."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from .archive import compress,evidence,write_once
from .base import REPORTS, TRACES, LOCAL, check, load
from .actions import transitions
from .engine import judge_request
from .evidence import per_trial,field_observations
from .registry import plan,verify
from .study import replay


def records(name,preview=False):
    if preview:
        check(name=="v1","preview available for v1")
        root=TRACES/name/"main"
        cards=[load(p) for p in sorted(root.glob("*/card.json"))]
        timing={c["subject"]["id"]:load(root/c["subject"]["id"]/"timing.json") for c in cards}
    else:
        bundle=evidence(name)
        cards=bundle["cards"]
        timing=bundle["timing"]
    lock=verify(name)
    slots={s["id"]:s for s in lock["slots"]}
    limits=plan(name)["tasks"]
    data=[]
    for card in cards:
        sid=card["subject"]["id"]
        slot=slots[sid]
        rt,prompts=replay(card,slot,limits[slot["task"]])
        points=per_trial(card,timing[sid])
        fields=field_observations(card,rt,prompts)
        turns=[]
        for row,prompt in zip(card["steps"],prompts,strict=True):
            call=row["call"]
            turns.append(dict(view=row["view"],usage=call["usage"],seconds=call["seconds"],
                   prompt=prompt,output=json.loads(call["answer_text"]),feedback=row["feedback"],
                   effects=row["applied"],memory=row["memory"]))
        data.append(dict(summary=points,turns=turns,fields=fields,operations=transitions(card),
                         grade=card["grade"],review=json.loads(card["judge"]["answer_text"]),
                         judge_prompt=judge_request(rt.job)[0],delivery=card["delivery"]))
    return dict(name=name,seal=lock["sha256"],preview=preview,rows=data)


def document(data):
    html=Path(__file__).with_name("explorer.html").read_text("utf8")
    check(html.count("<!--EVIDENCE-->")==1,"invalid template")
    return html.replace("<!--EVIDENCE-->",base64.b64encode(compress(data)).decode()).encode()


def build(name,preview=False):
    data=records(name,preview)
    output=document(data)
    if preview:
        out=LOCAL/"output/playwright"
        out.mkdir(exist_ok=True,parents=True)
        (out/"index.html").write_bytes(output)
    else:
        out=REPORTS/name
        write_once(out/"index.html",output)
    print(out/"index.html",len(data["rows"]),"verified subjects",len(output),"bytes")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--protocol",default="v1")
    parser.add_argument("--preview",action="store_true")
    a=parser.parse_args()
    build(a.protocol,a.preview)
