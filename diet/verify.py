"""Rebuild public artifacts without a model, raw logs or running a submitted patch."""
from collections import defaultdict
import json
import tempfile
from pathlib import Path

from .common import BASE, EXP, OUT, PIN, ROOT, TARGET, digest, encode, load, save, verify_base
from .design import CONFIG, MODES, POLICY, REG, material
from .report import require, report
from .review import ARCHIVE, LOCK, PLAN, packet, publish
from .score import apply_changes, assess_writing


def verify():
    report(replay=True)
    publish(replay=True)
    verify_base()
    reg, second = load(REG),load(LOCK)
    require(second["parent"]==digest(REG.read_bytes()) and second["plan"]==digest(PLAN.read_bytes()),
            "review registration mismatch")
    for key,expected in reg["files"].items():
        p = (ROOT/"diet" if key.endswith(".py") else EXP)/key
        require(digest(p.read_bytes())==expected, "changed registered input " + key)
    require(digest((ROOT/"diet/review.py").read_bytes())==second["code"],"review method mismatch")
    views = material()
    for (task,c),(prompt,docs,shared) in views.items():
        ref = reg["prompts"][task+c]
        require(ref["sha256"]==digest(prompt) and ref["shared"]==digest(shared)
                and ref["sources"]=={k:digest(v) for k,v in docs.items()},"context mismatch")
    prior = load(OUT/"cards.json")
    original = (BASE/TARGET).read_text("utf8")
    deliveries = load(ARCHIVE)
    for i,(item,card) in enumerate(zip(deliveries,prior["rows"],strict=True)):
        task = card["task"]
        require(item["slot"] == [task,card["condition"],card["repeat"]],"delivery order")
        body = item["answer"]
        if task == "writing":
            with tempfile.TemporaryDirectory() as directory:
                artifact, checks = assess_writing(body,Path(directory))
            require(checks["passed"] and checks["checks"]==card["checks"]["checks"],"application mismatch")
        else:
            artifact = apply_changes(original,body["changes"])
        require(digest(artifact)==item["result_sha256"]==card["checks"]["artifact_sha256"],"result mismatch")
        require(digest(packet(task,body,artifact))==second["prompts"][i],"blind prompt mismatch")
    print("Reconstructed",len(deliveries),"artifacts and review prompts from frozen submissions")
    return len(deliveries)


def profiles():
    first = load(OUT/"summary.json")
    second = load(OUT/"review-v2/summary.json")
    reg = load(REG)
    rows = []
    for task in MODES:
        refs = defaultdict(list)
        for c in "ABC":
            for name in reg["prompts"][task+c]["sources"]:
                refs[name.split("#")[0]].append((c,name))
        for name, variants in refs.items():
            rows.append(dict(source=name,task=task,model=CONFIG["model"],effort=CONFIG["effort"],
                condition_refs=dict(variants),rounds=[POLICY["id"],"review-v2"],
                trigger="严格选区的段落保护修复" if task=="engineering" else "严格选区定稿去 AI 味",
                measured_individual_gain=None,measured_individual_input=None,
                observed_groups={c:dict(mean_input=first[task]["groups"][c]["mean_input"],
                                        median_v1=first[task]["groups"][c]["median"],
                                        median_v2=second[task]["groups"][c]["median"]) for c,_ in variants},
                possible_downside="增大投递量，尚未分离单份材料对质量的影响",
                confidence="仅集合初筛，复评重复使用原提交",
                strategy="保留原文。分离贡献规范与接口指导再复验" if task=="engineering" else
                         "保留指引。在更复杂的多种修订任务上检验按需加载"))
    save(OUT/"profiles.json",rows)
    return rows


def paired_report():
    """Join the two verdicts without counting reconstructed output as another trial."""
    report(replay=True)
    publish(replay=True)
    rows = load(OUT/"cards.json")["rows"]
    reviews = load(OUT/"review-v2/judgments.json")["rows"]
    lines = ["# 同一产物的两次盲评", "",
             "编号按首轮随机顺序排列，字母是指导集合，数字是重复编号。指纹取还原后产物的 SHA-256 前 12 位。"
             "总分含固定的自动化分。复评没有增加作答次数，两个分数不做平均。","",
             "|编号|任务|样本|产物指纹|作答输入|自动化分|首评总分|复评总分|",
             "|---:|---|---|---|---:|---:|---:|---:|"]
    for i,(a,b) in enumerate(zip(rows,reviews,strict=True),1):
        title = "工程" if a["task"]=="engineering" else "创作"
        lines.append(f"|{i}|{title}|{a['condition']}{a['repeat']}|{a['checks']['artifact_sha256'][:12]}|"
                     f"{a['worker']['input_tokens']}|{a['objective']}|{a['score']}|{b.get('score','—')}|")
    lines += ["","## 评语原文","","评语为模型意见，不能代替隐藏用例。首评对交付格式的判断有误，详见[复核说明](README.md)。"]
    for i,(a,b) in enumerate(zip(rows,reviews,strict=True),1):
        title = "工程" if a["task"]=="engineering" else "创作"
        lines.extend(["",f"### {i}. {title} {a['condition']}{a['repeat']}","",
                      "**首评**　"+a["judge"]["reason"],"",
                      "**复评**　"+b.get("judge",{}).get("reason","缺失")])
    (OUT/"paired.md").write_text("\n".join(lines)+"\n","utf8",newline="\n")
    profiles()


def check_patch():
    from .common import DEPS, LAB, clean_env, command, export_tree, git
    from .check import probes, tests
    verify_base()
    patch = ROOT/"patches/novel-selected-revision.patch"
    with tempfile.TemporaryDirectory(dir=DEPS) as temp:
        work = Path(temp)/"source"
        export_tree(work)
        git("apply","--check",patch,cwd=work)
        git("apply",patch,cwd=work)
        checks = tests(work,LAB/"recommended")
        hidden = probes(work)
        positions = json.loads(command("node",EXP/"position-probe.mjs",work,env=clean_env(LAB/"probe-home")))
        git("apply","--reverse","--check",patch,cwd=work)
    require(all(checks.values()) and len(hidden)==19 and all(hidden.values()),"patch regression")
    result = dict(commit=PIN["commit"],patch=digest(patch.read_bytes()),checks=checks,
                  probes=hidden,additional_positions=positions,reversible=True)
    save(OUT/"patch-check.json",result)
    verify_base()
    print(encode(result))
