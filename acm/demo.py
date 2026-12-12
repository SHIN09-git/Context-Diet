"""A short, model-free replay of an actual worker's remove/search/submit sequence."""
from .archive import evidence
from .base import check, digest
from .evidence import cost,field_observations
from .portable import audit_grade
from .protocols import replay


def proof(card):
    slot=card["subject"]
    rt,prompts=replay(card,slot,card["limits"])
    audit_grade(card)
    rows=field_observations(card,rt,prompts)
    field=next(x for x in rows if x["correct"] and any(
        e["op"]=="search" and e["turn"]==x["turn"] for e in x["returns"]))
    name,ref,turn=field["id"],field["ref"],field["turn"]
    value=next(x[field["field"]] for x in card["delivery"][str(field["wave"])]["rows"] if x["id"]==name)
    removed=next(i for i,row in enumerate(card["steps"],1) if i<turn and any(
        op.get("ref")==ref and op["ok"] and op["op"]=="drop" for op in row["memory"]))
    page=rt.shelf.point(ref)
    check(digest(value)==field["original_sha256"] and value in page.text and value in prompts[removed-1]
          and value not in prompts[turn-2],"missing disappearance evidence")
    rows=[]
    for p,s in zip(prompts,card["steps"],strict=True):
        v=s["view"]
        before=next((x for x in v["pages"] if x["ref"]==ref),None)
        if before and before["mode"] in ("raw","read"):
            check(before["sha256"]==digest(page.text),"original changed")
        actions=[o["op"]+(" "+o["text"] if o["op"]=="search" else "")
                 for o in s["memory"] if o.get("ref")==ref or ref in o.get("matches",[])]
        rows.append((v["turn"],v["bytes"],before["mode"] if before else "off",
                     value in p,", ".join(actions)))
    return dict(id=slot["id"],ref=ref,name=name,turn=turn,value=value,rows=rows,
                tokens=cost([s["call"] for s in card["steps"]])["tokens"],
                review=cost([card["judge"]])["tokens"],score=card["grade"]["quality"])


def run():
    cards=evidence("v1")["cards"]
    card=next(c for c in cards if c["subject"]["task"]=="ledger" and
              c["subject"]["arm"]=="D" and c["subject"]["variant"]==1)
    x=proof(card)
    print(f"离线重放 v1 账册 D1 · {x['id']}。使用已记录的模型回答，未启动新会话。")
    print(f"跟踪 {x['ref']} 的 {x['name']}，原签 {x['value']}。目录仍可见时，正文可以不在场。")
    print("轮次    请求字节   分册正文   原签出现   本轮对该册的操作")
    for n,b,mode,present,action in x["rows"]:
        print(f"{n:>3}   {b:>9,}    {mode:<9}  {'有' if present else '无'}        {action or '—'}")
    print(f"第 {x['turn']} 轮收到检索片段并交单，原签与登记原文一致。")
    print(f"质量 {x['score']:.1f} 分，作答 {x['tokens']:,} Token，盲评 {x['review']:,} Token。")
    print(f"核对当轮完整请求可执行 python -m acm inspect {x['id']} {x['turn']}")
