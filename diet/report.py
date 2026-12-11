"""Public cards are replayable without a model. Raw events, prompts and thread identifiers stay local."""
from statistics import mean, median, variance
import json

from .codex import parse_events
from .common import OUT, PIN, digest, encode, load, save
from .design import CONFIG, MODES, POLICY, REG, SCHEMA, judge_prompt, material, schedule
from .runner import FORMAL
from .score import score

LABEL = dict(engineering="工程",writing="创作")
MEASURES = ["input_tokens","cached_input_tokens","output_tokens","reasoning_tokens","elapsed_seconds",
            "document_reads","tool_calls","invalid_calls","revisions","human_interventions","api_cost"]


def require(condition, issue):
    if not condition:
        raise ValueError(issue)


def public_cards():
    index = load(FORMAL/"index.json")
    fingerprint = digest(REG.read_bytes())
    require(index["registration"] == fingerprint, "registration changed")
    slots = schedule()
    require([r["slot"] for r in index["runs"]] == slots, "unregistered slot")
    views = material()
    manifest = load(REG)
    threads = set()
    rows = []
    for entry in index["runs"]:
        folder = FORMAL/entry["id"]
        task, c, repeat = entry["slot"]
        row = dict(task=task,condition=c,repeat=repeat)
        if not (folder/"card.json").exists():
            missing = folder/"missing.json"
            row["missing"] = load(missing)["phase"] if missing.exists() else "unfinished"
            rows.append(row)
            continue
        card = load(folder/"card.json")
        require(all(card[k]==v for k,v in row.items()) and card["registration"]==fingerprint,"slot mismatch")
        checks = load(folder/"checks.json")
        exposure = load(folder/"exposure.json")
        worker_prompt, docs, shared = views[task,c]
        registered = manifest["prompts"][task+c]
        require(registered["sha256"]==exposure["prompt_sha256"]==digest(worker_prompt), "prompt drift")
        require(registered["shared"]==exposure["shared_sha256"]==digest(shared), "shared input drift")
        require({e["source"]:e["sha256"] for e in exposure["injected"]}==registered["sources"],"injection drift")
        row["injected_units"] = len(docs)
        row["injected_bytes"] = sum(len(v.encode()) for v in docs.values())
        if "artifact_sha256" in checks:
            artifact = (folder/"artifact.txt").read_bytes()
            require(checks["artifact_sha256"]==digest(artifact), "artifact drift")
        for actor, metric in [("worker","worker"),("judge","judge_metrics")]:
            if card[metric] is None:
                require(bool(checks["violations"]),"unscored submission")
                continue
            directory = folder/actor
            prompt = worker_prompt if actor=="worker" else judge_prompt(task,artifact.decode())
            request = load(directory/"request.json")
            require(request["prompt"]==prompt and digest(request["system"])==manifest["system"] and
                    request["flags"]==manifest["flags"] and request["config"]==CONFIG and
                    request["schema"]==SCHEMA[task if actor=="worker" else "judge"],"invalid prompt or schema")
            thread, usage, response = parse_events(load(directory/"events.json"))
            require(thread not in threads and digest(thread)==card[metric]["thread_digest"], "session reused")
            threads.add(thread)
            require(json.loads(response)==load(directory/"answer.json"),"response drift")
            if actor=="judge":
                require(json.loads(response)==card["judge"],"verdict drift")
            for key in ("input_tokens","cached_input_tokens","output_tokens","reasoning_output_tokens"):
                name = "reasoning_tokens" if key=="reasoning_output_tokens" else key
                require(usage.get(key)==card[metric][name],"usage drift")
            del card[metric]["thread_digest"]
        card["checks"] = checks
        rows.append({**row,**card})
    return dict(registration=fingerprint, source=PIN["commit"], sessions=len(threads), rows=rows)


def validate(data):
    require(data["registration"]==digest(REG.read_bytes()),"wrong study")
    require([[r["task"],r["condition"],r["repeat"]] for r in data["rows"]]==schedule(),"wrong schedule")
    for row in data["rows"]:
        if "missing" not in row:
            recalculated = score(row["task"],row["checks"],row["judge"])
            require(all(row[k]==v for k,v in recalculated.items()),"score drift")


def total(rows, actor, key):
    values = [row[actor].get(key) for row in rows if row.get(actor)]
    return sum(values) if values and None not in values else None


def summarize(rows):
    n = len(rows)
    successes = sum(row["success"] for row in rows)
    points = [row["score"] for row in rows]
    worker = {k:total(rows,"worker",k) for k in MEASURES}
    judge = {k:total(rows,"judge_metrics",k) for k in MEASURES}
    cost = worker["api_cost"]
    return dict(n=n, scores=points, successes=successes, success_rate=successes/n if n else None,
        hard_violations=sum(row["hard_violations"] for row in rows),
        eligible=n==successes==POLICY["repeats"], median=median(points) if n else None,
        variance=variance(points) if n>1 else None, mean_input=worker["input_tokens"]/n if n else None,
        worker=worker, judge=judge, cost_per_success=cost/successes if successes and cost is not None else None,
        wall_seconds=round(sum(r["wall_seconds"] for r in rows),3),
        distinct_artifacts=len({r["checks"].get("artifact_sha256") for r in rows if "artifact_sha256" in r["checks"]}))


def compare(a,b):
    if any(r["n"]!=POLICY["repeats"] for r in (a,b)):
        return dict(delta=None,additional_input=None,mcv=None,retain=None,retest=True)
    delta = a["median"]-b["median"]
    extra = a["mean_input"]-b["mean_input"]
    retest = (abs(delta)==POLICY["retain_margin"] or any(
        r["variance"]>=POLICY["retest_stddev"]**2 or r["hard_violations"]>0 for r in (a,b)))
    return dict(delta=delta,additional_input=extra,mcv=1000*delta/extra if extra>0 else None,
                retain=(delta>=POLICY["retain_margin"]) if a["eligible"] and b["eligible"] else None,
                retest=retest)


def aggregate(data):
    validate(data)
    result = {}
    for task in MODES:
        groups = {c:summarize([r for r in data["rows"] if r["task"]==task and r["condition"]==c
                              and "missing" not in r]) for c in "ABC"}
        pairs = {pair:compare(groups[pair[0]],groups[pair[1]]) for pair in ["BC","AB","AC"]}
        best = None
        if all(g["n"]==POLICY["repeats"] for g in groups.values()):
            for c in "CBA":
                g = groups[c]
                if not g["eligible"]:
                    continue
                if best is None:
                    best = c
                    continue
                diff = g["median"] - groups[best]["median"]
                if (diff >= POLICY["retain_margin"] or
                    (abs(diff)<POLICY["retain_margin"] and g["mean_input"]<groups[best]["mean_input"])):
                    best = c
        result[task] = dict(groups=groups, comparisons=pairs, provisional=best,
                            retest=task=="engineering" or any(v["retest"] for v in pairs.values()))
    return result


def display(x):
    if x is None:
        return "—"
    return f"{x:.3f}".rstrip("0").rstrip(".") if isinstance(x,float) else str(x)


def render(data, results):
    valid = [r for r in data["rows"] if "missing" not in r]
    lines = ["# Novel Director 首轮盲法消融", "",
       "> 首评把程序还原的全文当作提交格式。请结合[复评对照与限制](README.md)阅读。此表保留预登记的原始分数。",
       "",
       f"预登记 [{POLICY['id']}](../../experiments/novel/protocol.json)，固定提交 [{PIN['commit'][:8]}](https://github.com/{PIN['repository']}/commit/{PIN['commit']})。"
       f"使用 {CONFIG['model']}，推理档位 {CONFIG['effort']}。正式样本 {len(valid)}/{len(data['rows'])}，可核验会话 {data['sessions']} 个。离线对照和连通性检查不计入。",
       "", "## 作答结果", "",
       "|任务|组|各次决策分（运行顺序）|中位数|样本方差|达标|硬约束违反|平均输入|输出合计|推理合计|作答秒数合计|不同产物|",
       "|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|"]
    for task, res in results.items():
        for c,g in res["groups"].items():
            w = g["worker"]
            cols = [LABEL[task],c," / ".join(map(str,g["scores"])),g["median"],g["variance"],
                    f"{g['successes']}/{g['n']}",g["hard_violations"],g["mean_input"],w["output_tokens"],
                    w["reasoning_tokens"],w["elapsed_seconds"],g["distinct_artifacts"]]
            lines.append("|"+"|".join(map(display,cols))+"|")
    lines += ["","A 为本题全量，B 为领域，C 为最简。硬否决的决策分记 0。输入含缓存命中，推理是输出的一部分。各组时间为进程耗时之和，并发时与实际等待时间不同。",
              "","## 额外指令的边际价值","",
              "|任务|较大组减较小组|中位数差|平均输入差|每千输入增分|满足保留门槛|","|---|---|---:|---:|---:|---|"]
    for task,res in results.items():
        for pair,p in res["comparisons"].items():
            mark = {True:"是",False:"否",None:"不适用"}[p["retain"]]
            cols = [LABEL[task], " − ".join(pair),p["delta"],p["additional_input"],p["mcv"],mark]
            lines.append("|"+"|".join(map(display,cols))+"|")
    lines += ["","仅当两组均合格，才判断较大集合是否增分至少 2 分。差值按原始精度计算，表内四舍五入。额外输入非正或缺测时 MCV 留空。",""]
    for task,res in results.items():
        pick = res["provisional"] or "暂不选组"
        lines.append(f"- {LABEL[task]}任务初筛为 {pick}。"+("需复验。" if res["retest"] else "仅作后续复验的起点。"))
    lines += ["","## 计量与盲评",""]
    for who, name in [("worker","作答"),("judge_metrics","盲评")]:
        values = {k:display(total(valid,who,k)) for k in MEASURES}
        lines.append(f"- {name}合计输入 {values['input_tokens']} Token，其中缓存 {values['cached_input_tokens']}，输出 {values['output_tokens']}，其中推理 {values['reasoning_tokens']}。"
                     f"CLI 事件中的工具调用 {values['tool_calls']} 次，文档主动读取 {values['document_reads']} 次，无效调用 {values['invalid_calls']} 次。")
    lines += ["","运行器主动投递材料。主动读取为零不能推断没有收到文档。订阅不返回单次 API 金额，每次合格产出的金额未知。"
              "没有二次改稿轮次，修订次数不包含模型内部思考。详细分数、耗时与证据见[逐次评分卡](cards.json)，分组指标见[汇总数据](summary.json)。",
              "", "## 解释边界", "",
              "每组仅三次。相同产物的分差可来自评委波动。盲评与作答同型号、不同会话，审美判断有共同偏好。"
              "本轮测量固定投递文本的效果。模型没有浏览仓库或自主选择技能，不能外推到开放工具工作流。"
              "CLI 无法核实服务端记忆、缓存内容或后端路由。集合比较不能证明单份文档的效果，也不能证明统计等效。"]
    if len(valid)<len(data["rows"]):
        lines += ["","## 缺失记录",""]+[f"- {r['task']} {r['condition']}{r['repeat']} 发生在 {r['missing']} 阶段。" for r in data["rows"] if "missing" in r]
    return "\n".join(lines)+"\n"


def report(replay=False, out=OUT):
    data = load(out/"cards.json") if replay else public_cards()
    results = aggregate(data)
    text = render(data,results)
    if replay:
        require(load(out/"summary.json")==results and (out/"experiment.md").read_text("utf8")==text,
                "Public report differs from replay")
    else:
        save(out/"cards.json",data)
        save(out/"summary.json",results)
        (out/"experiment.md").write_text(text,encoding="utf8",newline="\n")
    print("Verified", data["sessions"],"sessions;",sum("missing" not in r for r in data["rows"]),"scored")
