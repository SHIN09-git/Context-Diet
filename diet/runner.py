"""Run sealed trials. Smoke lives in a separate directory with no path to the formal aggregate."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import secrets
import subprocess
import threading
import time

from .codex import request
from .common import BASE, RUNS, TARGET, digest, encode, load, save, verify_base
from .design import CONFIG, POLICY, REG, SCHEMA, STORY, judge_prompt, material, preregister, schedule
from .score import assess, score

FORMAL = RUNS / POLICY["id"]


def smoke(directory):
    views = material()
    directory.mkdir(parents=True,exist_ok=False)
    for task,condition in [("engineering","C"),("writing","A")]:
        sub = directory / task
        sub.mkdir()
        if task == "engineering":
            mock = {"changes":[{"before":"if (p.id) lengths.push(text.length)",
                               "after":"if (p.id) lengths.push(text.length) // offline control"}]}
        else:
            mock = {"edits":[dict(id="s1.1", text=STORY["selections"][0]["text"].split("“")[0].removeprefix("说白了，"))]}
        artifact, data = assess(task, mock, sub)
        if not artifact or (task=="engineering" and data["passed"]) or (task=="writing" and not data["passed"]):
            raise ValueError(data)
        prompt = judge_prompt(task, artifact)
        mock_judge = {"veto":False,"reason":"offline control","scores":[7]*len(POLICY["rubric"][task])}
        card = score(task,data,mock_judge)
        save(sub/"control.json",dict(is_smoke=True, prompt=views[task,condition][0], blind=prompt, checks=data,card=card))
        print(task,"offline control",card["score"],card["success"])
    verify_base()


def run(resume=False):
    views = preregister()
    fingerprint = digest(REG.read_bytes())
    slots = schedule()
    if resume:
        index = load(FORMAL/"index.json")
        if index["registration"] != fingerprint or [r["slot"] for r in index["runs"]] != slots:
            raise ValueError("Registration mismatch")
    else:
        FORMAL.mkdir(parents=True,exist_ok=False)
        index = dict(registration=fingerprint, runs=[dict(id=secrets.token_hex(12),slot=slot) for slot in slots])
        save(FORMAL/"index.json",index)
    stop = threading.Event()
    lock = threading.Lock()
    active = set()
    for path in FORMAL.glob("*/*/metrics.json"):
        thread = load(path)["thread_digest"]
        if thread in active:
            raise ValueError("Repeated thread")
        active.add(thread)

    def call(prompt, schema, path):
        result, metrics = request(prompt,schema,CONFIG,path)
        with lock:
            if metrics["thread_digest"] in active:
                raise ValueError("Repeated thread")
            active.add(metrics["thread_digest"])
        return result, metrics

    def trial(entry):
        if stop.is_set():
            return
        folder = FORMAL / entry["id"]
        task, condition, repeat = entry["slot"]
        if folder.exists():
            # An interrupted request may have consumed quota. Never re-issue it.
            return
        folder.mkdir()
        begin = time.monotonic()
        prompt, docs, shared = views[task,condition]
        save(folder/"exposure.json", dict(prompt_sha256=digest(prompt),shared_sha256=digest(shared),
             injected=[dict(source=k,bytes=len(v.encode()),sha256=digest(v)) for k,v in docs.items()],
             raw_checkout_visible=False, isolation="empty cwd, CLI tools disabled where supported; reject tool events",
             unknown=["server memory","provider routing","server cache contents","unreported system context"]))
        phase = "worker"
        try:
            answer, worker = call(prompt,SCHEMA[task],folder/"worker")
            phase = "evaluation"
            artifact, data = assess(task,answer,folder)
            save(folder/"checks.json",data)
            verdict, judge = None,None
            if artifact is not None:
                try:
                    blind = judge_prompt(task,artifact)
                except ValueError:
                    data["violations"].append("nonblind")
                else:
                    phase = "judge"
                    verdict, judge = call(blind,SCHEMA["judge"],folder/"judge")
            card = score(task,data,verdict)
            card.update(worker=worker, judge_metrics=judge, wall_seconds=round(time.monotonic()-begin,3),
                        registration=fingerprint, task=task, condition=condition, repeat=repeat)
            save(folder/"card.json",card)
            print("finished",entry["id"][:6],flush=True)
        except (RuntimeError,ValueError,KeyError,TypeError,OSError,subprocess.TimeoutExpired) as exc:
            reason = "timeout" if isinstance(exc,subprocess.TimeoutExpired) else str(exc)[:240]
            save(folder/"missing.json",dict(phase=phase, reason=reason))
            print("missing",entry["id"][:6],phase,reason,flush=True)
            if any(t in reason.lower() for t in ("usage limit","rate limit","unauthorized","login required","not supported","repeated thread")):
                stop.set()

    with ThreadPoolExecutor(max_workers=POLICY["concurrency"]) as pool:
        list(pool.map(trial,index["runs"]))
    verify_base()
    print("Completed cards",len(list(FORMAL.glob("*/card.json"))),"of",len(slots))
