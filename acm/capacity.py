"""Offline input-size diagnostic. No inference, replacement answers, grades or token estimates."""
from __future__ import annotations

import argparse
from copy import deepcopy
import json

from .archive import evidence, json_bytes, write_once
from .base import REPORTS, check, digest, load, size
from .engine import view_result
from .passages import DirectoryReader
from .rounds import DispatchTrial, replay
from .study import assert_call


def alternative(after, before, step, original, queries):
    """Only change one retrieval delivery. Keep the prior recorded usage and business facts."""
    check(not step["actions"] and before.raw()==after.shelf.raw(),"requires a read-only step")
    branch=deepcopy(after)
    branch.shelf=before
    requested=json.loads(step["call"]["answer_text"])["memory"]
    for i in queries:
        requested[i]["op"]="read"
        requested[i]["key"]+="#p"
    receipts=branch.shelf.change(requested)
    check(all(op["ok"] for op in receipts),"unexpected or ambiguous lookup")
    # The study's one-line business response is unchanged. Only the receipt text
    # for the replaced actions changes. There is no fabricated provider event.
    feedback=step["feedback"]
    for i in queries:
        old=step["memory"][i]
        label=f"search {old['key']} {old['hits']}"
        check(label in feedback,"missing search receipt")
        feedback=feedback.replace(label,f"read {receipts[i]['key']} ok",1)
    branch.feedback=feedback
    trial_prompt,_=branch.request()
    view=branch.view
    effects=view_result(receipts,view)
    checks=[]
    for i in queries:
        receipt=receipts[i]
        page=before.pages[receipt["parent"]]
        start,end=receipt["byte_range"]
        raw=page.text.encode("utf8")
        body=raw[start:end].decode("utf8")
        check(receipt["parent_sha256"]==digest(raw) and receipt["source"]==digest(body),
              "excerpt does not match version")
        check(requested[i]["text"] in body,"literal not found")
        if effects[i]["visible"]:
            check(body in trial_prompt,"missing verbatim passage")
        checks.append(dict(key=page.ref,query=requested[i]["text"],byte_range=[start,end],
                           sha256=digest(body),original_includes_block=body in original,
                           alternative_delivered=effects[i]["visible"]))
    return dict(original_bytes=size(original),alternative_bytes=size(trial_prompt),
                overflow=view["overflow"],limit=view["limit"],checks=checks)


def analyze():
    examples=[]
    unscoped=0
    for card in sorted(evidence("limit")["cards"],key=lambda c:c["subject"]["variant"]):
        subject=card["subject"]
        limits=card["limits"]
        _,prompts=replay(card,subject,limits,name="v2")
        rt=DispatchTrial(subject,limits)
        rt.shelf=DirectoryReader()
        for i,step in enumerate(card["steps"]):
            prompt,schema=rt.request()
            check(prompt==prompts[i],"ordinary reads changed")
            answer=assert_call(step["call"],prompt,schema)
            searches={j:op for j,op in enumerate(step["memory"]) if op["op"]=="search"}
            scoped=[j for j,op in searches.items() if op["key"]]
            unscoped+=len(searches)-len(scoped)
            if scoped:
                before=deepcopy(rt.shelf)
            check(rt.accept(answer,step["call"])==step,"recorded actions changed")
            if scoped:
                change=alternative(rt,before,step,prompts[i+1],scoped)
                examples.append(dict(id=subject["id"],variant=subject["variant"],arrival=i+2,**change))
    return dict(mode="offline_one_step_only",unscoped=unscoped,examples=examples)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write",action="store_true")
    args=parser.parse_args()
    data=analyze()
    file=REPORTS/"limit"/"passages.json"
    if args.write:
        write_once(file,json_bytes(data))
    check(data==load(file),"passage diagnostic differs")
    print("仅比较请求字节和原文覆盖。未调用模型，不计分。未指定分册的检索",data["unscoped"])
    for row in data["examples"]:
        items=row["checks"]
        print("变体",row["variant"],"请求",row["arrival"],"字节",row["original_bytes"],
              "→",row["alternative_bytes"],"完整原段",sum(x["original_includes_block"] for x in items),
              "→",sum(x["alternative_delivered"] for x in items),"/",len(items))


if __name__=="__main__":
    main()
