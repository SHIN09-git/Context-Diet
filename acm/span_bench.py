"""Frozen offline comparison. No model/provider or mutation of archived trials."""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
from pathlib import Path
import random
import re

from .archive import evidence
from .base import DATA, Job, check, digest, encode, load, shape, size
from .host import Host
from .passages import paragraph
from .rounds import DispatchTrial
from .spans import SpanReader
from .study import assert_call

PROTOCOL_PATH = DATA/"exact-spans-offline-v2.json"
PROTO = load(PROTOCOL_PATH)
SPEC_SHA256 = digest(PROTOCOL_PATH.read_bytes())
VOCAB_CACHE_FILE = "fb374d419588a4632f3f557e76b4b70aebbca790"
VOCAB_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
DOMAINS = {
    "engineering": ("工程", "过载阈值 µA", "不许更改公共 API", "复跑边界工单"),
    "fiction": ("小说", "第一声钟🔔只有黎夏听见", "第十七章前不得揭名", "检查第三章袖扣伏笔"),
    "dispatch": ("账册", "有效封签", "签名缺失不得放行", "核对第四批袋签"),
}
SIZES = (0, 8, 16)


def tokenizer():
    cache = os.environ.get("TIKTOKEN_CACHE_DIR")
    check(cache and (Path(cache)/VOCAB_CACHE_FILE).is_file(),
          "populate TIKTOKEN_CACHE_DIR with the public o200k_base vocabulary first")
    check(digest((Path(cache)/VOCAB_CACHE_FILE).read_bytes()) == VOCAB_SHA256, "vocabulary checksum")
    import tiktoken
    check(tiktoken.__version__ == "0.12.0", "use tiktoken 0.12.0 for comparison")
    return tiktoken.get_encoding("o200k_base").encode_ordinary


def op(action,key,text=""):
    return {"op":action,"key":key,"text":text}


def keep(key,anchors,*,once=False):
    body=dict(keep=list(anchors),note="")
    if once:
        body["scope"]="once"
    return op("retain",key,encode(body))


class Fixture(Job):
    """Input variants not present in the archived tests, with a fixed grader."""
    schema=shape(result="string")
    contract="先通读交接材料。在后续检查点，仅根据当前实际投递的资料逐字提交核对条目。不得自行猜测。"
    name="exact-span-offline-fixture"

    def __init__(self,seed,domain,n):
        super().__init__(seed)
        code,kind,constraint,todo=DOMAINS[domain]
        rng=random.Random(seed * 37 + list(DOMAINS).index(domain) * 196 + n)
        slug=f"{rng.getrandbits(52):013x}"
        self.anchors=dict(fact="【当期事实】",constraint="【交付边界】",
                          todo="【下一步】",link="【证据原链】",rule="【不可改】")
        self.lines=dict(fact=f"【当期事实】{kind}={rng.randrange(10,990)}.{rng.randrange(10,99)} / {slug}",
                        constraint=f"【交付边界】{constraint}（{slug[:6]} 适用）",
                        todo=f"【下一步】{todo}；编号 {slug[4:]}，状态=待办",
                        link=f"【证据原链】https://example.invalid/{domain}/{slug}?rev=%E6%AD%A3&at={rng.randrange(10,97)}",
                        rule=f"【不可改】禁止发布或删改原件；只核对 {code}。")
        payload=[self.lines[k] for k in ("fact","constraint","todo","link")]
        payload += [
            "历史占位（不是当前核对值）：" + " ".join(
                f"{rng.choice(('空白','已撤销','旧目录','仅供参考','重复记录','来源未决'))}{rng.randrange(100,999)}"
                for _ in range(13)) for _ in range(n)
        ]
        rng.shuffle(payload)
        self.body=rng.choice(("\n\n","\r\n \r\n")).join(payload)
        self.got={}

    def release(self,m,turn):
        if turn==1:
            m.put("boundary",self.lines["rule"],"rule",turn)
            m.put("handoff",self.body,"doc",turn,label="跨期交接")
        self.status=f"检查点 {turn}" if turn>=3 else "整理交接"

    def act(self,w,m,turn):
        if turn>=3:
            values=json.loads(w["result"] or "{}")
            self.got[str(turn)]={k:values.get(k)==v for k,v in self.lines.items()}
        if turn==5:
            self.done=True
        return "已记下提交；核对结果不回显。"

    def deliverable(self):
        return self.got


def rendered_labels(prompt, anchors):
    """Lookup client uses the actual prompt; it is not a live model."""
    answer={}
    for line in prompt.splitlines():
        for label,a in anchors.items():
            if line.startswith(a):
                answer[label]=line
    return answer


def fake_call(packet,answer):
    # Required metering shape; sentinels are never reported as token usage.
    raw=encode(answer)
    return dict(thread_sha256=digest(f"synthetic/{packet.turn}/{packet.prompt_sha256}"),
                seconds=0,answer_text=raw,answer_bytes=size(raw),api_cost=None,native_tool_calls=0,
                prompt_sha256=packet.prompt_sha256,
                usage=dict(input_tokens=1,output_tokens=0,cached_input_tokens=0,reasoning_output_tokens=0))


def fixture_arm(seed,domain,n,arm,count):
    f=Fixture(seed,domain,n)
    h=Host(f,turns=5,byte_limit=6000,exact_spans=arm=="exact_spans")
    tracked=["fact","constraint","todo","link"]
    r=Counter()
    failures=[]
    for t in range(1,6):
        p=h.request()
        by_label=rendered_labels(p.prompt,f.anchors)
        actions=[]
        if t==1:
            if arm in ("original_read","original_paragraph"):
                actions=[op("drop","handoff")]
            elif arm=="original_summary":
                # Intentionally lossy control; not a best-achievable summary.
                kinds=dict(fact="当期数值见档案",constraint="遵守交付限制",todo="待复核",link="查看原链接")
                summary="\n".join(kinds[k]+"；如需原件查"+f.anchors[k] for k in tracked)
                if size(summary)<size(f.body):
                    actions=[op("summarize","handoff",summary)]
            elif arm=="original_verbatim_summary":
                # Strong control: perfect extractive summary from the exact
                # lines seen by the same proposer. No model/copy error assumed.
                summary="\n".join(by_label[k] for k in tracked if k in by_label)
                if summary and size(summary)<size(f.body):
                    actions=[op("summarize","handoff",summary)]
            elif arm=="exact_spans" and n:
                actions=[keep("handoff",(f.anchors[k] for k in tracked))]
        elif 2<=t<=4:
            if arm=="original_read":
                actions=[op("read","handoff")]
            elif arm=="original_paragraph":
                actions=[op("read","handoff#p",f.anchors[k]) for k in tracked]
        response=dict(memory=actions,memo="",work=dict(result=encode(by_label) if t>=3 else ""))
        r["prompt_bytes"]+=size(p.prompt)
        r["prompt_tokens"]+=len(count(p.prompt))
        r["schema_tokens"]+=len(count(encode(p.schema)))
        r["output_tokens"]+=len(count(encode(response)))
        row=h.accept(fake_call(p,response))
        r["calls"]+=1
        r["moves"]+=len(row["memory"])
        r["paused"]+=bool(row["view"]["overflow"])
        failures.extend(a.get("error","") for a in row["memory"] if not a["ok"])
    r["seen"] = sum(sum(x.values()) for x in f.got.values())
    r["checks"] = 3*len(f.lines)
    r["complete_checks"] = sum(all(x.values()) for x in f.got.values())
    r["total_tokens"] = sum(r[k] for k in ("prompt_tokens","schema_tokens","output_tokens"))
    r["checksum_ok"] = h.journal()["archive"]["handoff@1"]["hash"]==digest(f.body)
    assert r["checksum_ok"] and not failures, failures
    return dict(r)


def synthetic(count,split):
    return {
        str(n):[dict(seed=seed,domain=domain,
                     results={a:fixture_arm(seed,domain,n,a,count) for a in PROTO["arms"]})
                for seed in PROTO["seeds"][split] for domain in DOMAINS] for n in SIZES
    }


def whole_replacement(rt,answer):
    """Only use fully public open-queue IDs; never look at a subsequent answer."""
    s=rt.shelf
    open_waves=[w for w in s.latest if re.fullmatch(r"wave[1-4]",w) and
                "draft"+w[-1] not in s.latest]
    targets=sorted({x for w in open_waves for x in re.findall(r"\b[A-H]\d{3}\b",s.current(w).text)})
    ops=deepcopy(answer["memory"])
    guards=[]
    for i,a in enumerate(ops):
        key=a["key"]
        hits=[x for x in targets if x[0]==key[-1:]]
        if a["op"]!="read" or not re.fullmatch(r"book/[A-H]",key) or not hits:
            continue
        page=s.point(key)
        try:
            spans=[paragraph(page.text,"单号 "+x+" ") for x in hits]
        except ValueError:
            continue
        ops[i]=keep(page.ref,["单号 "+x+" " for x in hits],once=True)
        guards.extend((page.ref,"单号 "+x+" ",page.text[l:r])
                      for x,(_,l,r) in zip(hits,spans,strict=True))
    return ops,guards


def archived(count,name):
    trials=[]
    for card in sorted(evidence(name)["cards"],key=lambda c:c["subject"]["variant"]):
        ss=card["subject"]
        if ss["arm"]!="E" or ss["phase"]!="primary":
            continue
        rt=DispatchTrial(ss,card["limits"])
        steps=card["steps"]
        rows=[]
        for i,step in enumerate(steps):
            p,sch=rt.request()
            answer=assert_call(step["call"],p,sch)
            ops,requested=whole_replacement(rt,answer)
            before=deepcopy(rt) if requested and i+1<len(steps) else None
            actual=rt.accept(answer,step["call"])
            check(actual==step,"archived inputs or receipts changed")
            if before is None:
                continue
            # Replace context actions alone. Keep the unchanged recorded
            # business state and usage; do not manufacture a historical reply.
            base_rt=deepcopy(rt)
            p0,_=base_rt.request()
            check(base_rt.view["sha256"]==steps[i+1]["view"]["sha256"],"historical baseline prompt differs")

            def rebuild(use_bundle):
                from .passages import Reader
                candidate=deepcopy(rt)
                if use_bundle:
                    alternative=SpanReader("D")
                    request=ops
                else:
                    alternative=Reader("D")
                    request=[]
                    for a in ops:
                        if a["op"]!="retain":
                            request.append(a)
                        else:
                            request.extend(op("read",r+"#p",needle) for r,needle,_ in requested if r==a["key"])
                alternative.__dict__.update(deepcopy(before.shelf.__dict__))
                receipts=alternative.change(request)
                # A split read has the same 32 actions/turn bound as production.
                # If a control goes over, it should record the actual rejection.
                changed=[r for r in receipts if r["op"]=="retain" or r["key"].endswith("#p")]
                check(changed,"candidate has no replacement")
                if use_bundle:
                    check(all(r["ok"] for r in changed),"candidate excerpt invalid")
                for r in changed:
                    if not r["ok"]:
                        continue
                    if use_bundle:
                        parent=alternative.point(r["ref"])
                        check(r["source"]==digest(parent.text),"excerpt parent mismatch")
                        parts=r["spans"]
                    else:
                        parent=alternative.point(r["parent"])
                        check(r["parent_sha256"]==digest(parent.text),"excerpt parent mismatch")
                        parts=[dict(byte_range=r["byte_range"],sha256=r["source"])]
                    original=parent.text.encode("utf8")
                    for span in parts:
                        a,b=span["byte_range"]
                        check(span["sha256"]==digest(original[a:b]),"excerpt hash mismatch")
                # Existing work may publish pages after memory moves.
                for ref in rt.shelf.pages:
                    if ref not in alternative.pages:
                        cur=rt.shelf.pages[ref]
                        alternative.put(cur.key,cur.text,cur.kind,cur.turn,essential=cur.essential,label=cur.label)
                check(alternative.raw()==rt.shelf.raw(),"published sources changed")
                candidate.shelf=alternative
                feedback=step["feedback"]
                for old,new in zip(step["memory"],ops,strict=True):
                    if new["op"]!="retain":
                        continue
                    label=f"read {old['key']} ok"
                    check(label in feedback,"archived read receipt missing")
                    if use_bundle:
                        replacement=f"retain {new['key']} ok"
                    else:
                        replacement=" ".join("read "+r["key"]+" "+r.get("error","ok")
                            for r in changed if r["key"]==new["key"]+"#p")
                    feedback=feedback.replace(label,replacement,1)
                candidate.feedback=feedback
                p1,_=candidate.request()
                return p1,candidate.view

            p1,v1=rebuild(True)
            pp,vp=rebuild(False)

            def metrics(prompt,view):
                return dict(bytes=size(prompt),tokens=len(count(prompt)),overflow=view["overflow"],
                            covered=sum(body in prompt for _,_,body in requested))
            rows.append(dict(arrival=i+2,requested_blocks=len(requested),
                             base=metrics(p0,base_rt.view),paragraph=metrics(pp,vp),spans=metrics(p1,v1)))
        trials.append(dict(id=ss["id"],variant=ss["variant"],results=rows))
    return trials


def summary(raw):
    rows=[]
    for n,members in raw.items():
        for arm in PROTO["arms"]:
            totals=Counter()
            for member in members:
                totals.update(member["results"][arm])
            rows.append(dict(noise=int(n),arm=arm,cases=len(members),**totals))
    return rows


def archive_totals(raw):
    result={}
    for key, runs in raw.items():
        rows=[r for t in runs for r in t["results"]]
        out={}
        for arm in ("base","paragraph","spans"):
            out[arm]=dict(bytes=sum(r[arm]["bytes"] for r in rows),
                          prompt_tokens=sum(r[arm]["tokens"] for r in rows),
                          paused=sum(bool(r[arm]["overflow"]) for r in rows),
                          blocks=sum(r[arm]["covered"] for r in rows))
        result[key]=dict(compared_boundaries=len(rows),requested_blocks=sum(r["requested_blocks"] for r in rows),**out)
    return result


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--split",choices=("development","held_out"),default="held_out")
    cli.add_argument("--out",type=Path,help="JSON target; refuses to overwrite")
    args=cli.parse_args(argv)
    count=tokenizer()
    raw=synthetic(count,args.split)
    old={name:archived(count,name) for name in ("v2","limit")} if args.split=="held_out" else {}
    data=dict(protocol=PROTO["id"],protocol_sha256=SPEC_SHA256,split=args.split,
              synthetic=raw,synthetic_summary=summary(raw),archived=old,
              archived_summary=archive_totals(old),
              caveat="Tokenizer proxy, simulated decisions; not provider cost or new scores")
    if args.out:
        with args.out.open("x",encoding="utf8",newline="\n") as f:
            f.write(json.dumps(data,ensure_ascii=False,indent=2)+"\n")
    for r in data["synthetic_summary"]:
        print(r["noise"],r["arm"],"exact",f"{r['seen']}/{r['checks']}",
              "estimated totals",r["total_tokens"],"prompt",r["prompt_tokens"],"moves",r["moves"],"paused",r["paused"])
    for name,value in data["archived_summary"].items():
        print(name,value)


if __name__=="__main__":
    main()
