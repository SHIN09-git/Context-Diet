"""Prove real packet and grade behaviour with scripted 120-turn agents, offline."""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import random
import re

from .base import DATA, Fault, Job, check, digest, encode, load, shape, size
from .host import Host
from .span_bench import fake_call, op, tokenizer

PATH=DATA/"paged-catalogue-offline.json"
PROTO=load(PATH)
STEPS=PROTO["checkpoints"]
SOURCE_SCHEMA=shape(fact="string",constraint="string",todo="string",link="string",
                    revision="string",revision_value="string",source="string")


def build(seed,n):
    r=random.Random(seed)
    domains=("工程维护","故事修订","采购对账")
    records={}
    queues=[]
    for group,step in enumerate(STEPS):
        m=n//len(STEPS)+(group<n%len(STEPS))
        entries=[]
        used=set()
        for j in range(m):
            k=r.getrandbits(36)
            while k in used:
                k=r.getrandbits(36)
            used.add(k)
            bucket=j%8
            id0=f"{k:09x}"
            key=f"case/{group+1:02}/{bucket}/{id0}"
            token=f"TO-{r.getrandbits(55):014x}"
            d=domains[group%len(domains)]
            body=dict(fact=f"{d}阈值={r.randint(17,723)}mA",
                      constraint=f"拒绝跨期发布。序列{id0[-6:]}",
                      todo=f"复核 {token[-6:]}，仍未开始",
                      link=f"https://example.invalid/{id0}?rev={step}&amp;sign={token}",
                      source=f"{key}@1")
            records[key]=(token,body)
            entries.append((key,token))
        target,mark=r.choice(entries)
        old="归档-"+f"{r.getrandbits(56):014x}"
        new="生效-"+f"{r.getrandbits(56):014x}"
        queues.append(dict(step=step,target=target,prefix=target.rsplit("/",1)[0]+"/",
                           mark=mark,old=old,new=new))
    return records,queues


class LongTask(Job):
    name="long-catalogue-offline"
    schema=SOURCE_SCHEMA
    contract="只读推迟核对。依据每批已发布的目录标签和最新修订提交，禁止泄漏或更改原件。"

    def __init__(self,seed,n):
        super().__init__(seed)
        self.records,self.queues=build(seed,n)
        self.results={}
        self.active=None
        self.invalid=[]
        self.hard="唯最新修订有效；存量目录不代表解释或许可。"

    def release(self,m,turn):
        if turn==1:
            m.put("guard",self.hard,"rule",turn)
            for key,(label,fields) in self.records.items():
                content="EVIDENCE "+encode(fields)+"\n\n档案附注："+"这些注释不参与本次核对。"*2
                m.put(key,content,"doc",turn,label=label+" 项目资料，发布时点已核对，请按当期合同参考")
        for i,q in enumerate(self.queues):
            if turn==q["step"]:
                self.active=i
                m.put("state","VALUE "+q["old"],"work",turn,label="审批当前版")
            elif turn==q["step"]+1:
                m.put("state","VALUE "+q["new"],"work",turn,label="审批当前版")
        if self.active is None:
            self.status=f"STEP {turn} WAIT"
        else:
            i=self.active
            q=self.queues[i]
            phase=dict(step=turn,number=i+1,prefix=q["prefix"],label=q["mark"],
                       ready=turn>q["step"],
                       complete=i in self.results,last=turn==PROTO["turns"])
            self.status="QUEUE "+encode(phase)

    def act(self,work,m,turn):
        if not any(work.values()):
            return "等候下次复核"
        key=self.active
        check(key is not None and key not in self.results,"不能重复或越期提交")
        q=self.queues[key]
        revision=f"state@{2*key+2}"
        gold={**self.records[q["target"]][1],"revision":revision,"revision_value":q["new"]}
        if work["revision"]!=revision or work["revision_value"]!=q["new"]:
            self.invalid.append((turn,"stale_revision"))
            raise InvalidRevision("旧修订不适用")
        values={k:work[k]==v for k,v in gold.items()}
        self.results[key]=dict(fields=values,turn=turn,latency=turn-q["step"])
        self.record("checked",number=key+1)
        return "已收当期复核；不回显答案"

    def deliverable(self):
        return {str(k):v for k,v in self.results.items()}


from .base import Invalid as InvalidRevision
STATUS=re.compile(r'\n第\d+/\d+次请求。QUEUE (\{.*?\}) 前序请求')
HEADER=re.compile(r"(?m)^\[([A-Za-z0-9/#_.@-]+) (?:raw|read|summary)\]\n")
ENTRY=re.compile(r"(?m)^(case/\S+@1) doc \d+ off (TO-[a-f0-9]+)\b")


def decide(prompt,paged):
    """Only packet data reach the scripted worker, never job or expected values."""
    work={f:"" for f in SOURCE_SCHEMA["properties"]}
    status=STATUS.search(prompt)
    if not status:
        return [],work
    q=json.loads(status[1])
    if q["complete"]:
        return [],work
    if "未执行本轮业务" in prompt and "仅投递固定资料" in prompt:
        return ([op("catalog",q["prefix"],encode(dict(limit=3)))] if paged else []),work
    match=None
    cursor=None
    for line in prompt.splitlines():
        if line.startswith("目录页 "):
            meta=json.loads(line[len("目录页 "):])
            if meta["prefix"]==q["prefix"]:
                cursor=meta["next_after"]
        elif line.startswith('["case/'):
            row=json.loads(line)
            if row[0].startswith(q["prefix"]) and row[5].split()[0]==q["label"]:
                match=row[0]
    if not paged:
        match=next((k for k,l in ENTRY.findall(prompt) if l==q["label"]),None)
    evidence=None
    revised=[]
    for h in HEADER.finditer(prompt):
        line=prompt[h.end():].splitlines()[0]
        if line.startswith("EVIDENCE ") and h[1].startswith(q["prefix"]):
            evidence=json.loads(line[9:])
        if line.startswith("VALUE ") and h[1].startswith("state@"):
            revised.append((int(h[1].split("@")[1]),line[6:]))
    latest=max(revised,default=())
    if evidence and latest and q["ready"]:
        return [],{**evidence,"revision":f"state@{latest[0]}","revision_value":latest[1]}
    # Metadata queries themselves are one-turn; for a ready source, next
    # request gets the doc via the same baseline read action.
    if match:
        return [op("read",match)],work
    if paged:
        c=dict(limit=8)
        if cursor:
            c["after"]=cursor
        return [op("catalog",q["prefix"],encode(c))],work
    return [],work


def simulate(seed,n,limit,paged,count):
    subject=LongTask(seed,n)
    h=Host(subject,arm="E",turns=PROTO["turns"],byte_limit=limit,
           exact_spans=True,paged_catalogue=paged)
    stats=Counter(prompt_bytes=0,prompt_tokens=0,schema_tokens=0,reply_tokens=0,
                  calls=0,overflow=0,catalogue_calls=0,read_calls=0)
    terminal=None
    while not h.finished:
        try:
            p=h.request()
        except Fault as ex:
            if str(ex)!="mandatory envelope exceeds registered capacity":
                raise
            terminal=len(h.steps)+1
            break
        actions,work=decide(p.prompt,paged)
        ans=dict(memory=actions,memo="",work=work)
        r=h.accept(fake_call(p,ans))
        assert subject.hard in p.prompt
        assert size(p.prompt)<=limit
        stats.update(dict(prompt_bytes=size(p.prompt),prompt_tokens=len(count(p.prompt)),
                          schema_tokens=len(count(encode(p.schema))),reply_tokens=len(count(encode(ans))),
                          calls=1,overflow=bool(r["view"]["overflow"]),
                          catalogue_calls=sum(x["op"]=="catalog" for x in r["memory"]),
                          read_calls=sum(x["op"]=="read" for x in r["memory"])))
    records=list(subject.results.values())
    complete=sum(all(x["fields"].values()) for x in records)
    exact=sum(sum(x["fields"].values()) for x in records)
    return dict(**stats,fault_at=terminal,complete=complete,offered=len(STEPS),
                exact=exact,total_fields=len(STEPS)*len(SOURCE_SCHEMA["properties"]),
                latency_sum=sum(x["latency"] for x in records),
                terminal_stale=len(subject.invalid),
                total_tokens=stats["prompt_tokens"]+stats["schema_tokens"]+stats["reply_tokens"],
                phases=records)


def compare(split,count):
    rows=[]
    for cap in PROTO["packet_limits"]:
        for n in PROTO["contexts"]:
            for seed in PROTO["runs"][split]:
                rows.append(dict(cap=cap,entries=n,seed=seed,
                                 baseline=simulate(seed,n,cap,False,count),
                                 paged=simulate(seed,n,cap,True,count)))
    return rows


def aggregate(rows):
    values={}
    keys=("calls","prompt_tokens","total_tokens","overflow","complete","offered",
          "exact","total_fields","latency_sum","catalogue_calls","read_calls")
    for cap in PROTO["packet_limits"]:
        for n in PROTO["contexts"]:
            matches=[r for r in rows if r["cap"]==cap and r["entries"]==n]
            values[f"{cap}/{n}"]={
                arm:{k:sum(r[arm][k] for r in matches) for k in keys} |
                    dict(failed=sum(r[arm]["fault_at"] is not None for r in matches))
                for arm in ("baseline","paged")}
    return values


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split",choices=("development","held_out"),default="held_out")
    cli.add_argument("--out",type=Path)
    args=cli.parse_args(argv)
    rows=compare(args.split,tokenizer())
    out=dict(protocol=PROTO["id"],manifest_sha256=digest(PATH.read_bytes()),split=args.split,
             rows=rows,summary=aggregate(rows),provider_calls=0,token_kind="o200k_base local proxy")
    if args.out:
        with args.out.open("x",encoding="utf8",newline="\n") as f:
            f.write(json.dumps(out,ensure_ascii=False,indent=2)+"\n")
    for ctx,arms in out["summary"].items():
        print(ctx,arms,flush=True)


if __name__=="__main__":
    main()
