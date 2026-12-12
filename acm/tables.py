"""Generate readable tables from sealed outputs, with all trials visible."""
from __future__ import annotations

import argparse

from .base import check, load
from .archive import report_directory, write_once
from .portable import audit

ARM_NAMES={"A":"完整","B":"静态","C":"检索","D":"自主","E":"目录"}
TASK_NAMES={"code":"工程","novel":"小说","ledger":"账册"}


def number(value,places=0):
    if value is None:
        return "—"
    return f"{value:,.{places}f}".rstrip("0").rstrip(".") if places else f"{value:,.0f}"


def pc(ratio):
    return f"{(ratio-1)*100:+.1f}%"


def matrix(titles,rows):
    out=["|"+"|".join(titles)+"|","|"+"|".join(["---"]*len(titles))+"|"]
    for row in rows:
        check(len(row)==len(titles),"table dimensions")
        out.append("|"+"|".join(str(x) for x in row)+"|")
    return "\n".join(out)


def name(t):
    return TASK_NAMES[t]


def summary_rows(groups):
    for task,policies in groups.items():
        for arm,g in policies.items():
            yield [name(task),arm," / ".join(number(q,3) for q in g["quality"]),number(g["median"],3),
                   f"{g['completed']}/{g['n']}",f"{g['qualified']}/{g['n']}",g["critical"],g["late_errors"],
                   number(g["worker"]),number(g["cost_per_qualified"]),number(g["with_review_per_qualified"])]


def operating(groups):
    for task,policies in groups.items():
        for arm,g in policies.items():
            yield [name(task),arm,g["calls"],number(g["inputs"]),number(g["cache"]),number(g["outputs"]),
                   number(g["reasoning"]),number(g["peak"]),number(g["peak_turn"]),
                   number(g["judge"]),number(g["entire"]),number(g["process_seconds"],1),
                   number(g["wall_seconds"],1)]


def governance(groups):
    for task,policies in groups.items():
        for arm,g in policies.items():
            a,o=g["actions"],g["operations"]
            visible=o.get("already_visible",0)
            yield [name(task),arm,sum(a.values()),o.get("rejected",0),o.get("removed",0),o.get("summarized",0),
                   f"{o.get('hit',0)}/{a.get('search',0)}" if a.get("search") else "—",
                   o.get("first_load",0),visible,
                   f"{g['exact_restores']}/{g['restore_requests']}" if g["restore_requests"] else "—",
                   number(g["operation_bytes"]+g["memo_bytes"]),number(g["management_only_tokens"]),
                   g["rejected"].get("work",0)]


def comparisons(results,scope):
    for task,blocks in results["decisions"].items():
        if scope not in blocks:
            continue
        sets={"D":blocks[scope]} if "full_start" not in blocks else {"D":blocks["full_start"][scope],"E":blocks[scope]}
        for a,summary in sets.items():
            base=summary["best"]
            ours,ref=summary["groups"][a],summary["groups"][base]
            full=(ours["worker"]+ours["judge"])/(ref["worker"]+ref["judge"])
            yield [name(task),a,base,number(ours["median"],3),number(ref["median"],3),
                   f"{summary['gap']:+.2f}",pc(summary["ratio"]),pc(full),
                   "达到" if summary["target"] else "未达到"]


def table_block(groups):
    return matrix(["任务","组","各次质量","中位","交稿","合格","严重项","后期错误","作答总量","每份合格","含评每份合格"],summary_rows(groups))


def decision_block(results,scope):
    return matrix(["任务","自主","对照","自主中位","对照中位","质量差","作答用量差","含评用量差","目标"],
                  comparisons(results,scope))


def operation_block(groups):
    return matrix(["任务","组","动作","拒绝","移出","压缩","检索命中","首次调入","已可见","原件恢复","动作及交接字节",
                   "纯管理轮 Token","业务拒绝"],governance(groups))


def resource_block(groups):
    return matrix(["任务","组","作答次数","输入","其中缓存","输出","其中推理","峰值输入","峰值单轮合计",
                   "评委用量","含评总量","作答秒","任务秒"],operating(groups))


def fields_block(groups):
    out=[]
    for a,g in groups.get("ledger",{}).items():
        out.append([a,g["lookups"],g["correct_fields"],g["raw_field_gaps"],g["reappeared"],g["correct_after_return"]])
    return matrix(["策略","提交的签号","正确","提交时原值缺席","主动找回后提交","其中正确"],out)


def paired(rows,results):
    """No post-hoc replacement of the main comparison. Show block-to-block variation."""
    entries=[]
    for task,data in results["decisions"].items():
        ref=data["primary"]["best"]
        for arm in ("D","E"):
            ours=[s for s in rows if s["arm"]==arm and s["task"]==task]
            for s in ours:
                matches=[u for u in rows if u["arm"]==ref and u["task"]==task and u["variant"]==s["variant"]]
                if not matches:
                    continue
                b=matches[0]
                entries.append([name(task),s["variant"],arm,ref,number(s["quality"],3),number(b["quality"],3),
                                f"{s['quality']-b['quality']:+.2f}",number(s["worker"]["tokens"]),
                                number(b["worker"]["tokens"]),pc(s["worker"]["tokens"]/b["worker"]["tokens"])])
    return matrix(["任务","重复","自主","对照","自主质量","对照质量","质量差","自主用量","对照用量","用量差"],entries)


def trial_index(rows):
    out=[]
    for r in rows:
        tag="复验" if r["phase"]=="retest" else str(r["variant"])
        link=f"[{r['id']}](index.html#{r['id']}/1/grade)"
        out.append([name(r["task"]),r["arm"],tag,link,number(r["automatic"],3),number(r["blind"],3),
                    number(r["raw"],3),number(r["quality"],3),"是" if r["qualified"] else "否",
                    number(r["worker"]["tokens"]),number(r["judge"]["tokens"]),number(r["timing"]["seconds"],1)])
    return matrix(["任务","组","重复","档案","自动","盲评","原分","质量","合格","作答","盲评用量","任务秒"],out)


def recovered_rows(rows):
    events=[]
    for r in rows:
        if r["arm"] not in ("D","E"):
            continue
        for f in r.get("fields",[]):
            for event in f["returns"]:
                t=event["turn"]
                if t!=f["turn"]:
                    continue
                events.append([r["arm"],r["variant"],f["id"],f["field"],f["ref"],
                         ", ".join(map(str,f["seen"])),event["op"],"正确" if f["correct"] else "有误",
                         f"[请求 {t}](index.html#{r['id']}/{t}/fields)"])
    if events:
        return matrix(["组","重复","单号","字段","出处","可见轮次","动作","结果","记录"],events)
    return "未观察到满足这项严格定义的连续记录。"


def render(name_id,results,rows):
    labels=("A 为固定完整，B 为静态精简，C 为按词项相关度检索，D 从完整上下文起步。" if name_id=="v1" else
            "A 为固定完整，B 为静态精简，C 按单号选分册，D 自主全量起步，E 自主目录起步。D 和 E 分开与同一个对照比较。")
    main=results["primary"]
    combined=results["combined"]
    met=results["measured"]
    p=[f"# {name_id} 评分与资源明细",
       f"[交互查看](index.html) · [逐次评分](scores.csv) · [逐请求](sessions.csv) · [逐动作](operations.csv) · [完整记录](evidence.json.gz) · [预登记](../../../experiments/acm/{name_id}.json)",
       labels+" 复验单列，初测结论不受追加样本影响。所有用量单位为 Token。正号表示自主组较多，负号表示较少。",
       f"登记后实际预留 {results['registered']} 个会话，取得 {met['count']} 份用量，缺测 {results['unmeasured']} 份。"
       f"可观测总量 {number(met['tokens'])}，其中输入 {number(met['input_tokens'])}、输出 {number(met['output_tokens'])}。"
       f"订阅价格不可见。试验从启动到结束历时 {number(results['elapsed_seconds']/60,1)} 分钟，含并行执行。",
       "## 初测决策",decision_block(results,"primary"),table_block(main),
       "严重项按最终违规条目计，交付前被拒绝的操作单列。每份合格用量包括同组失败样本的消耗。没有合格交付时不计算。"
       "后期错误在工程题按位置、注释与 BOM、严格报错和混合探针的失败次数统计，在小说按后两章指定事实词缺项计算，账册按后两批错误字段统计。它们无法区分遗忘、推理失误和表达差异。",
       "### 初测用量与时间",resource_block(main),
       "总量等于输入加输出，缓存输入与推理输出不重复加。峰值输入指 CLI 报告的单次最大输入，峰值单轮合计为同一次请求的输入加输出最大值。两者都不能直接测量服务端实时驻留量。"
       "作答秒为各作答进程计时之和。任务秒累计单样本从启动到评分结束的墙钟时间，含评委、工具和额度检查等待。并发任务会重叠。",
       "### 初测操作",operation_block(main),fields_block(main),
       "所有检索、摘要、读取和交接已计入作答。动作及交接一列按 UTF-8 字节统计序列化非空动作和交接正文。纯管理轮指有治理动作、没有改动业务数据、测试或提交的整次作答，列出其完整用量。混合轮无法精确拆出治理专属 Token。",
       "检索命中指返回了原文片段。首次调入指按键首次收到此前没有投递过的全文。已可见表示请求前原文已经可见，再读仍可能用于维持下一轮投递。原件恢复只统计曾见后缺席或只剩摘要的版本，分子须核对下一次全文哈希。末轮没有可核对的后续投递。"
       "签号找回另按字面值发生过在场、缺席、主动找回后提交的字段计数，同一个签号可能在不同批次复用。"
       "业务拒绝包括长度、定位、时间和合同错误，不等于最终违规。"]
    if results["retest"]:
        p.extend(["## 预登记复验",table_block(results["retest"]),
                  "### 合并后的敏感性检查","继续使用初测选定的对照，不按第四次结果重新选择。",
                  decision_block(results,"combined"),table_block(combined),
                  resource_block(combined),operation_block(combined),fields_block(combined)])
    p.extend(["## 各次配对",paired(rows,results),
              "## 自主找回且在当轮提交的字段","只有先前实际出现、至少一次请求完全不含该签号、后续因模型主动操作重新出现并在该轮提交的字段进入本表。单据值逐字比对。这里能确认时序和结果，不能验证不检索时同一模型会怎么回答。",
              recovered_rows(rows),"## 全部评分卡",trial_index(rows)])
    return "\n\n".join(p)+"\n"


def build(protocol,run_id="main"):
    results=audit(protocol,run_id)
    dest=report_directory(protocol,run_id)
    order={"code":0,"novel":1,"ledger":2}
    rows=sorted(load(dest/"trials.json"),key=lambda r:(order[r["task"]],r["arm"],r["variant"]))
    text=render(protocol,results,rows)
    if run_id!="main":
        text=text.replace("../../../experiments/acm/","../../../../../experiments/acm/")
    write_once(dest/"tables.md",text.encode())


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--protocol",default="v1")
    p.add_argument("--id",default="main")
    args=p.parse_args()
    build(args.protocol,args.id)
