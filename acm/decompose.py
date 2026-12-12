"""Descriptive sensitivity analysis after the registered decisions. No outcome is replaced."""
from __future__ import annotations

import argparse
from statistics import median

from .archive import evidence,write_once,json_bytes,report_directory
from .base import check,load
from .provider import charge
from .stats import decide,total
from .tables import matrix,name,number,pc


def by_case(cards,task,arm):
    return {c["subject"]["variant"]:c for c in cards
            if c["subject"]["task"]==task and c["subject"]["arm"]==arm}


def split(a,b):
    def fields(card,key):
        return [turn["call"]["usage"][key] for turn in card["steps"]]
    x,y=fields(a,"input_tokens"),fields(b,"input_tokens")
    n=min(len(x),len(y))
    result=[x[0]-y[0],sum(x[1:n])-sum(y[1:n]),sum(x[n:])-sum(y[n:]),
            sum(fields(a,"output_tokens"))-sum(fields(b,"output_tokens"))]
    check(sum(result)==total(a)-total(b),"decomposition does not add up")
    ac,bc=fields(a,"cached_input_tokens"),fields(b,"cached_input_tokens")
    cached=None if None in ac+bc else sum(ac)-sum(bc)
    return dict(first=result[0],later=result[1],unpaired=result[2],output=result[3],total=sum(result),cache=cached,
                judge=charge(a["judge"])-charge(b["judge"]),call_delta=len(x)-len(y))


def sensitivity(cards,task,policy):
    """Reapply the exact control selection rule after leaving out each primary block."""
    eligible=[c for c in cards if c["subject"]["phase"]=="primary" and c["subject"]["task"]==task
              and c["subject"]["arm"] in ["A","B","C",policy]]
    out=[]
    for omit in sorted({c["subject"]["variant"] for c in eligible}):
        subset=[]
        for c in eligible:
            s=c["subject"]
            if s["variant"]==omit:
                continue
            subset.append({**c,"subject":{**s,"arm":"D" if s["arm"]==policy else s["arm"]}})
        d=decide(subset,task)
        out.append(dict(omitted=omit,control=d["best"],gap=d["gap"],ratio=d["ratio"],target=d["target"]))
    return out


def explain(cards,results):
    primary=[c for c in cards if c["subject"]["phase"]=="primary"]
    breakdown=[]
    for task,d in results["decisions"].items():
        base=d["primary"]["best"]
        for policy in sorted(set(c["subject"]["arm"] for c in primary)-{"A","B","C"}):
            ours=by_case(primary,task,policy)
            if not ours:
                continue
            for arm in (["A","B","C","D"] if policy=="E" else ["A","B","C"]):
                other=by_case(primary,task,arm)
                check(set(ours)==set(other),"missing paired record")
                parts=[split(ours[i],other[i]) for i in sorted(ours)]
                summary={k:sum(p[k] for p in parts) if all(p[k] is not None for p in parts)
                         else None for k in parts[0]}
                ratio=sum(map(total,ours.values()))/sum(map(total,other.values()))
                avg=lambda c:median(r["grade"]["quality"] for r in c.values())
                record=dict(task=task,policy=policy,comparison=arm,selected=base==arm,gap=avg(ours)-avg(other),
                            ratio=ratio,differences=summary,per_pair=parts)
                if base==arm:
                    record["omit"]=sensitivity(primary,task,policy)
                breakdown.append(record)
    return breakdown


def signed(n):
    return f"{n:+,}" if n else "0"


def text_report(rows):
    costs=[]
    sensitivity_rows=[]
    for r in rows:
        x=r["differences"]
        costs.append([name(r["task"]),r["policy"],r["comparison"]+(" ★" if r["selected"] else ""),
                      signed(x["first"]),signed(x["later"]),signed(x["unpaired"]),signed(x["output"]),
                      signed(x["total"]),pc(r["ratio"]),signed(x["judge"]),signed(x["call_delta"]),
                      signed(x["total"]-x["cache"]) if x["cache"] is not None else "—"])
        for m in r.get("omit",[]):
            sensitivity_rows.append([name(r["task"]),r["policy"],m["omitted"],m["control"],
                                     f"{m['gap']:+.2f}",pc(m["ratio"]),"是" if m["target"] else "否"])
    sections=["# 首轮成本与重复间波动",
        "这是登记后补充的描述性分析。只用初测，不替代预登记判断。★ 表示该任务主分析选定的对照。所有差值都用左侧策略减右侧策略。",
        "## 用量差来自哪些轮次",
        "把同一变体的作答按请求序号对齐。首轮输入、共同轮次中除首轮外的输入、较长一方多出来的输入、全部输出这四项相加，恰为作答总量之差。较早交稿可能增加或减少实际工作量，轮次相同也不代表业务进度相同。这是用量分解，无法单独估计因果效应。",
        matrix(["任务","左","右","首轮输入差","后续共同输入差","额外输入差","输出差","作答总差","相对差","另计盲评差","作答次数差","剔除缓存后作答差"],costs),
        "最后一列只用于观察缓存敏感性，按作答总量减去 CLI 报告的缓存输入后再比较。实际价格和缓存的订阅消耗权重不可见，不能据此推断货币成本。主指标始终包含缓存。",
        "## 每次去掉一个配对块",
        "移除同一编号的各组重复后，用剩余两次重新选对照并计算目标。此表只显示结论对个别观测是否敏感，样本太少，不能作为置信区间或等效检验。",
        matrix(["任务","自主","去掉重复","重选对照","质量差","作答相对差","达到目标"],sensitivity_rows)]
    return "\n\n".join(sections)+"\n"


def run(protocol,run_id="main"):
    output=report_directory(protocol,run_id)
    rows=explain(evidence(protocol,run_id)["cards"],load(output/"results.json"))
    write_once(output/"differences.json",json_bytes(rows))
    write_once(output/"differences.md",text_report(rows).encode())


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--protocol",default="v1")
    parser.add_argument("--id",default="main")
    args=parser.parse_args()
    run(args.protocol,args.id)
