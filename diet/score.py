import difflib
import json
from pathlib import Path
import re
import tempfile

from .audit import adapter
from .check import probes, tests
from .common import BASE, DEPS, TARGET, digest, export_tree, save
from .design import POLICY, STORY


def apply_changes(original, changes):
    """Only permit unambiguous, nonoverlapping substitutions inside one function."""
    start = original.index("export function applySelectedEdits")
    start = original.index("{", start) + 1
    end = original.index("\n}\n", start)
    spans = []
    for change in changes:
        before, after = change["before"], change["after"]
        if not before or original.count(before) != 1 or not isinstance(after, str):
            raise ValueError("non-unique patch context")
        i = original.index(before)
        spans.append((i,i+len(before),after))
    result, cursor = "", 0
    for left,right,new in sorted(spans):
        if left < cursor:
            raise ValueError("overlapping patches")
        result += original[cursor:left] + new
        cursor = right
    result += original[cursor:]
    if not result.startswith(original[:start]) or not result.endswith(original[end:]):
        raise ValueError("outside edit scope")
    edited = result[start:len(result)-len(original[end:])]
    if re.search(r"\b(import|export|require|globalThis|process|eval|Function|fetch|constructor|WebAssembly|Buffer|"
                 r"global|module|prototype|__proto__|setInterval|setTimeout|class|debugger|Deno|Bun)\b", edited):
        raise ValueError("nonlocal capability in replacement")
    return result


def diff(before, after, filename):
    return "".join(difflib.unified_diff(before.splitlines(keepends=True), after.splitlines(keepends=True),
                  fromfile="a/"+filename, tofile="b/"+filename))


def assess_engineering(answer, run):
    source = (BASE / TARGET).read_text("utf8")
    candidate = apply_changes(source, answer["changes"])
    run.joinpath("result.patch").write_bytes(diff(source, candidate, TARGET).encode())
    # Fresh export, not an agent-accessible worktree. Dependencies live in the parent.
    work = Path(tempfile.mkdtemp(dir=DEPS, prefix="test-")) / "source"
    export_tree(work)
    (work / TARGET).write_bytes(candidate.encode())
    checks = tests(work, run)
    try:
        hidden = probes(work)
    except RuntimeError:
        if checks["typecheck"] and checks["regression"]:
            raise
        hidden = {}
    risk = [k for k,v in hidden.items() if not v and k not in {"allowed","inlineDeletion","normalRevision"}]
    builds = all(checks[k] for k in ("build","package","outputs"))
    w = POLICY["weights"]["engineering"]
    score = (sum(hidden.values()) * 2 + w["typecheck"]*checks["typecheck"] +
             w["regression"]*checks["regression"] + w["build"]*builds)
    passed = len(hidden) == 19 and all(hidden.values()) and all(checks.values())
    return candidate, dict(points=score, passed=passed, violations=risk, probes=hidden, checks=checks)


def assess_writing(answer, run):
    source, selections = STORY["source"], STORY["selections"]
    result = adapter("apply", {**STORY,"answer":answer})
    save(run / "candidate.json", result)
    if "rejected" in result:
        raise ValueError("rejected by strict selection contract")
    candidate = result["revisedText"]
    run.joinpath("result.patch").write_bytes(diff(source, candidate, "chapter.txt").encode())
    lock = selections[0]["keep"][0]
    # Independent check of the unselected prefix, middle, suffix and the locked paragraph.
    left, rest = source.split(selections[0]["text"])
    mid, right = rest.split(selections[1]["text"])
    protected = (candidate.startswith(left) and candidate.endswith(right) and candidate.count(mid)==1
                 and candidate.count(lock)==1 and candidate.index(lock) < candidate.index(mid))
    required = all(item in candidate for item in STORY["required"])
    position = (candidate.count("\n") == source.count("\n") and
                candidate.split("\n").index(next(s for s in candidate.split("\n") if lock in s)) ==
                source[:source.index(lock)].count("\n")) if protected else False
    checks = dict(application=protected, required=required, position=position)
    w = POLICY["weights"]["writing"]
    return candidate, dict(points=sum(w[k] for k,v in checks.items() if v), passed=all(checks.values()),
                           violations=[k for k,v in checks.items() if not v], checks=checks)


def assess(task, answer, run):
    try:
        artifact, data = (assess_engineering if task=="engineering" else assess_writing)(answer, run)
    except (ValueError,KeyError,TypeError) as err:
        return None, dict(points=0, passed=False, violations=["invalid_delivery"], error=str(err)[:180])
    data["artifact_sha256"] = digest(artifact)
    (run / "artifact.txt").write_bytes(artifact.encode())
    return artifact, data


def score(task, data, verdict):
    violations = list(data["violations"])
    if verdict is None:
        if not violations:
            raise ValueError("Judge incomplete")
        raw = 0
    else:
        scores = verdict["scores"]
        if (len(scores) != len(POLICY["rubric"][task]) or
                any(type(x) is not int or not 0 <= x <= 10 for x in scores) or
                type(verdict["veto"]) is not bool or not verdict["reason"].strip()):
            raise ValueError("Invalid judge result")
        if verdict["veto"]:
            violations.append("judge_veto")
        raw = data["points"] + sum(scores)
    final = 0 if violations else raw
    return dict(raw=raw, score=final, success=not violations and data["passed"] and final >= POLICY["min_score"],
                violations=violations, hard_violations=len(violations), objective=data["points"],
                judge=verdict)
