"""Exploratory engineering diagnosis. Replay every late patch without altering the registered score."""
from __future__ import annotations

from collections import defaultdict
import json

from .archive import evidence,write_once
from .base import DATA,REPORTS,check,fingerprint,load
from .code import SRC,edit
from .compatibility import compare,compatible_probes,expected,registration
from .tables import matrix


def patches(card):
    current=SRC.copy()
    for step in card["steps"]:
        changed=any(a["op"]=="patch" for a in step["actions"])
        if changed:
            current=edit(current,json.loads(step["call"]["answer_text"])["work"]["edits"])
        yield step["view"]["turn"],current,changed
    check(current=={**SRC,**card["delivery"]},"cannot reconstruct submitted sources")


def diagnose(cards,dataset):
    check(load(DATA/"d3-diagnostic.lock.json")["protocol"]==registration(),"different probe set")
    baseline={r["subject"]["id"]:r["probes"] for r in dataset["results"]}
    probes=dataset["probe_scope"]
    custom=probes["user_examples"]
    issues=defaultdict(list)
    for e in custom["mismatches"]:
        sid,turn,_=e["case"].split("/")
        issues[sid,int(turn)].append(e)
    targets=expected()
    changes=[]
    mismatches=[]
    checked=0
    engineering=[c for c in cards if c["subject"]["task"]=="code"]
    check(set(baseline)=={c["subject"]["id"] for c in engineering},"missing engineering sample")
    engineering.sort(key=lambda c:(c["subject"]["arm"],c["subject"]["variant"]))
    for c in engineering:
        s=c["subject"]
        sid=s["id"]
        key=f"{s['arm']}{s['variant']}"
        for t,current,changed in patches(c):
            cases=issues.get((sid,t),[])
            if cases:
                checks=compatible_probes(current,[e["input"] for e in cases])
                for e,r in zip(cases,checks,strict=True):
                    check((r["ok"],r["original"],r["observed"])==
                          (e["agrees_with_upstream"],e["original"],e["candidate"]),"new adapter disagrees")
                    checked+=1
                    old=not e["reported_failure"]
                    mismatches.append((key,t,old,r["ok"],e["subsequent_call"],e["returned_detail"],sid))
            if t==7 or t>7 and changed:
                p=compare(current,targets)
                link=f"[{key} · {t}](index.html#{sid}/{t}/reply)"
                changes.append([link,fingerprint(current)[:12],*[f"{p[k]['passed']}/{p[k]['n']}"
                     for k in ("plain","typed","positions","strict","incomplete","suffix")]])
        if t>=7:
            check(p==baseline[sid],"final diagnostic mismatch")
    check(checked==len(custom["mismatches"]),"unmatched probe")
    lines=["# 工程样例反馈复核",
           "这是看到部分 v1 结果后设计的诊断。每份正式工程交付都使用同一套[独立冻结的附加样例](../../../experiments/acm/d3-diagnostic.lock.json)。"
           "本页再追溯第 7 轮客户要求发布后各版代码。两项检查都不改变评分、复验资格或对照选择。",
           "## 参考解析器在哪些输入上分歧",
           "v1 的自选样例由 Python CSV 解析器给出参照。原 d3 解析器遇到不规范的引号时会采用不同的容错方式。"
           "这里仅比较两边都有的行数据和回调结果，略过原库不支持的新增行为。相同样例在不同变体中可能重复。",
           matrix(["范围","可比样例","两种参照不同"],[[k,x["checked"],len(x["mismatches"])]
               for k,x in [("公开",probes["public"]),*[(f"隐藏种子 {k}",x) for k,x in probes["hidden_subsets"].items()],
                           ("模型自选",custom)]]),
           "## 核对新入口给出的反馈",
           f"把有分歧的 {checked} 个自选样例与对应当轮的源码交给新入口使用的原版对照函数。"
           "下表按模型提交该样例的那一刻统计。通过表示当轮代码与该参照一致。"
           "下轮存在不代表模型一定看到了详细差异，因为工具只展开首个失败，回执还有长度上限。",
           matrix(["v1 反馈","原版对照","次数","后续还有请求","被列为首个失败且有后续请求"],
                [["通过" if a else "失败","通过" if b else "失败",len(rows),sum(x[4] for x in rows),
                  sum(x[4] and x[5] for x in rows)] for a in (False,True) for b in (False,True)
                 for rows in [[x for x in mismatches if x[2:4]==(a,b)]]]),
           "## 最后一批需求发布后的代码",
           "记录每份样本第 7 轮动作执行后的源码和此后每次实际改动。未再改动的提交只列一行。"
           "普通与类型转换按原库输出比较，坐标与严格报错按构造时的期望值比较。"
           "未闭合一列覆盖宽松模式下未闭合引号和不同换行结尾。"
           "非法尾字一列专查闭引号后有多余字符的行为，这一列仅作观察，不能据此宣判违反了未明确的合同。",
           matrix(["样本 · 轮次","源码哈希前缀","普通","类型转换","位置","严格报错","未闭合","非法尾字"],changes),
           "完整样例编号、原始行、不同参照和最终探针结果在 [d3-diagnostic.json](d3-diagnostic.json)。"
           "链接指向相应轮次的结构化回答，可切换到业务回执。时序证据无法单独证明一种反馈造成了特定修改。"]
    return "\n\n".join(lines)+"\n"


if __name__=="__main__":
    out=REPORTS/"v1"
    text=diagnose(evidence("v1")["cards"],load(out/"d3-diagnostic.json"))
    write_once(out/"d3-feedback.md",text.encode())
    print("Verified all differing user probes against the revised upstream reference.")
