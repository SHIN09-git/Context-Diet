"""Build a self-contained browser trace from verified evidence. No external URLs or CDNs."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

from .archive import compress,evidence,write_once,report_directory
from .base import TRACES, LOCAL, check, load
from .actions import transitions
from .engine import judge_request
from .evidence import per_trial,field_observations
from .protocols import plan,verify,replay


def membership(prompt,view,previous):
    """Project the catalogue in the actual packet, including never-loaded pages and search hits."""
    marker=f"请求总限{view['limit']}字节，!为固定。目录按原件UTF-8字节计，@1至所列版号均可查。\n"
    check(prompt.count(marker)==1,"missing catalogue header")
    lines=prompt.split(marker,1)[1].splitlines()[:view["items"]]
    check(len(lines)==view["items"],"bad inventory size")
    visible={p["ref"]:p["mode"] for p in view["pages"]}
    hits={ref for r in previous for ref in r.get("matches",[])}
    fields={}
    for line in lines:
        ref,kind,length,mode,*_=line.split()
        key,revision=ref.rsplit("@",1)
        type_=mode.rstrip("!")
        check(type_==visible.get(ref,"off"),"catalogue conflicts with delivery")
        fields[key]=[revision,type_,ref in hits,mode.endswith("!")]
    return fields


def records(name,preview=False,run_id="main"):
    if preview:
        check(name=="v1" and run_id=="main","preview available for v1 main")
        root=TRACES/name/"main"
        cards=[load(p) for p in sorted(root.glob("*/card.json"))]
        timing={c["subject"]["id"]:load(root/c["subject"]["id"]/"timing.json") for c in cards}
    else:
        bundle=evidence(name,run_id)
        cards=bundle["cards"]
        timing=bundle["timing"]
    lock=verify(name)
    slots={s["id"]:s for s in lock["slots"]}
    limits=plan(name)["tasks"]
    data=[]
    for card in cards:
        sid=card["subject"]["id"]
        slot=slots[sid]
        rt,prompts=replay(card,slot,limits[slot["task"]],name=name)
        points=per_trial(card,timing[sid])
        fields=field_observations(card,rt,prompts)
        turns=[]
        for row,prompt in zip(card["steps"],prompts,strict=True):
            call=row["call"]
            catalogue=membership(prompt,row["view"],turns[-1]["memory"] if turns else [])
            turns.append(dict(view=row["view"],usage=call["usage"],seconds=call["seconds"],
                   catalogue=catalogue,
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


def build(name,preview=False,run_id="main"):
    data=records(name,preview,run_id)
    check(data["rows"],"no scored samples to display")
    output=document(data)
    if preview:
        out=LOCAL/"output/playwright"
        out.mkdir(exist_ok=True,parents=True)
        (out/"index.html").write_bytes(output)
    else:
        out=report_directory(name,run_id)
        write_once(out/"index.html",output)
    print(out/"index.html",len(data["rows"]),"verified subjects",len(output),"bytes")


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--protocol",default="v1")
    parser.add_argument("--id",default="main")
    parser.add_argument("--preview",action="store_true")
    a=parser.parse_args()
    build(a.protocol,a.preview,a.id)
