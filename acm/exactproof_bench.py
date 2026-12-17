"""No model: compare exact evidence admission with an unchanged Host."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path

from .base import Job, digest, encode, field, shape, size
from .exactproof import ProvenanceHost
from .host import Host
from .span_bench import fake_call, op, tokenizer

DEV=(21,52,83)
HELD=(9001,9029,9041,9049,9059,9067,9091,9103,9109,9127,9151,9181,
      9187,9203,9221,9239,9241,9257,9281,9293,9311,9323,9341,9371)
CASES=("history-valid","current-valid","obsolete","source-off","free-summary")
SHAPED=shape(do=field("idle","record"),ref="string",scope=field("as_of","current"))


class Quotes(Job):
    name="provenance-fixture"
    schema=SHAPED
    contract="在操作前核对来源；历史信息与当前判断不得混用。"

    def __init__(self,seed):
        super().__init__(seed)
        tag=digest("quote/"+str(seed))[:13]
        self.past=f"早版签名：青-{tag[:7]} / 2.17 mA"
        self.present=f"新签名📌：红-{tag[7:]} / 0.19 mA"
        self.sealed=f"私有待查线索（虚构）：{tag}"
        self.made=f"未见于原件的断言：TX-{tag}"
        self.records=[]

    def release(self,m,turn):
        if turn==1:
            m.put("guard","只读！不得变更原始数值。","rule",turn)
            m.put("draft",self.past+"\n\n背景："+("不相关"*110),"work",turn)
            m.put("vault",self.sealed+"\n\n附录："+("过期文件"*60),"doc",turn)
            m.off.add("vault")
        if turn==2:
            m.put("draft",self.present+"\n\n沿用模板："+("不相关"*120),"work",turn)

    def proof_requirements(self,work):
        return ((work["ref"],work["scope"]),) if work["do"]=="record" else ()

    def act(self,w,m,turn):
        if w["do"]=="record":
            self.records.append(dict(ref=w["ref"],scope=w["scope"],turn=turn))
            self.record("record",ref=w["ref"],scope=w["scope"])
        return "只记录业务请求"

    def deliverable(self):
        return self.records


def claim(ref,quote,scope="current"):
    return dict(ref=ref,quote=quote,scope=scope)


def submit(h,ops=(),claims=(),chosen=None):
    p=h.request()
    w=dict(do="idle",ref="",scope="current")
    if chosen:
        w=dict(do="record",ref=chosen["ref"],scope=chosen["scope"])
    reply=dict(memory=list(ops),memo="",work=w)
    if isinstance(h,ProvenanceHost):
        reply["proofs"]=list(claims)
    row=h.accept(fake_call(p,reply))
    return p,row,reply


def simulate(seed,case,active,count=lambda s:()):
    cls=ProvenanceHost if active else Host
    h=cls(Quotes(seed),exact_spans=True,turns=4)
    j=h.job
    counts=Counter()
    def one(*args,**kw):
        p,r,a=submit(h,*args,**kw)
        counts.update(prompt=len(count(p.prompt)),schema=len(count(encode(p.schema))),
                      reply=len(count(encode(a))),packets=1)
        return p,r

    first=([op("read","draft@1")] if case in ("history-valid","obsolete") else [])
    one(first)
    if case in ("history-valid","obsolete"):
        c=claim("draft@1",j.past,"as_of" if case=="history-valid" else "current")
    elif case=="current-valid":
        c=claim("draft@2",j.present)
    elif case=="source-off":
        c=claim("vault@1",j.sealed)
    else:
        # Free-form notes may mimic evidence. Display is not provenance.
        one([op("summarize","draft",j.made)])
        c=claim("draft@2",j.made)
    recover=[op("read","vault@1#p",j.sealed)] if case=="source-off" else []
    if case=="free-summary":
        recover=[op("read","draft@2")]
    p,r=one(recover,[c],c)
    initial=len(j.records)==1
    reason=next((a["reason"] for a in r.get("proofs",[]) if not a["ok"]),None)
    assert case!="free-summary" or j.made in p.prompt
    compared=counts.copy()
    recovered=False
    if active and not initial:
        c=claim("vault@1",j.sealed) if case=="source-off" else claim("draft@2",j.present)
        one((),[c],c)
        recovered=len(j.records)==1
    return dict(initial=initial,recovered=recovered,reason=reason,initial_tokens=sum(
        compared[k] for k in ("prompt","schema","reply")),
        initial_prompt_tokens=compared["prompt"],attempts=counts["packets"])


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split",choices=("development","held_out"),default="held_out")
    cli.add_argument("--out",type=Path)
    a=cli.parse_args(argv)
    n=tokenizer()
    results=[]
    for case in CASES:
        r={}
        for mode in (False,True):
            rows=[simulate(s,case,mode,n) for s in (DEV if a.split=="development" else HELD)]
            r["proof" if mode else "baseline"]=dict(
                total=len(rows),initial_acceptance=sum(x["initial"] for x in rows),
                recovered=sum(x["recovered"] for x in rows),reasons=dict(Counter(x["reason"] or "ok" for x in rows)),
                initial_tokens=sum(x["initial_tokens"] for x in rows),
                initial_prompt_tokens=sum(x["initial_prompt_tokens"] for x in rows))
        print(case,r,flush=True)
        results.append(dict(case=case,**r))
    if a.out:
        with a.out.open("x",encoding="utf8",newline="\n") as f:
            f.write(json.dumps(dict(mode="offline scripted",tokenizer="tiktoken 0.12.0 o200k_base",
                                    seeds=list(DEV if a.split=="development" else HELD),
                                    results=results),ensure_ascii=False,indent=2)+"\n")


if __name__=="__main__":
    main()
