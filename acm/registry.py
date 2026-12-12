"""Public preregistrations, scope hashes and paired allocation."""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import random
import subprocess
import sys

from diet.common import ROOT, PIN, verify_base
from .base import ARMS, DATA, TASKS, Fault, check, digest, fingerprint, load, save
from .provider import MODEL, version

SOURCES=("base","memory","engine","provider","code","novel","ledger","registry","study","stats")
SCOPES=["diet/common.py","diet/codex.py","experiments/novel/source.json",
        "tests/support/stream.js","tests/support/reference.py"]


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def plan(name):
    check(name=="v1","unregistered protocol")
    return load(DATA/(name+".json"))


def allocate(spec):
    r=random.Random(spec["seed"])
    slots=[]
    for variant in range(1,spec["primary_repeats"]+2):
        block=[dict(task=t,arm=a,variant=variant,phase="primary" if variant<=spec["primary_repeats"] else "retest")
               for t in spec["tasks"] for a in spec["arms_selected"]]
        r.shuffle(block)
        for trial in block:
            trial["id"]=fingerprint([spec["id"],spec["seed"],trial])[:16]
            slots.append(trial)
    return slots


def inputs(name):
    paths=[ROOT/p for p in SCOPES]+[ROOT/"acm"/(x+".py") for x in SOURCES]
    paths.extend(p for p in (DATA/"d3").rglob("*") if p.is_file())
    paths.extend(DATA/p for p in ("code.json","novel.json","ledger.json","model.json","d3.mjs","novel.mjs",
                                  "package.json","package-lock.json",name+".json"))
    return {p.relative_to(ROOT).as_posix():digest(p.read_bytes()) for p in sorted(paths)}


def manifest(name):
    spec=plan(name)
    slots=allocate(spec)
    check(len({s["id"] for s in slots})==len(slots),"duplicate subject")
    check(sum(spec["tasks"][s["task"]]["turns"]+1 for s in slots)==spec["max_normal_sessions"],"bad budget")
    return dict(protocol=spec["id"],source=PIN,inputs=inputs(name),model=MODEL,slots=slots)


def freeze(name):
    path=DATA/(name+".lock.json")
    check(not path.exists(),"registry already frozen")
    verify_base()
    version()
    data=manifest(name)
    data.update(created=stamp(),python=sys.version.split()[0],
                node=subprocess.check_output(["node","--version"],text=True).strip())
    data["sha256"]=fingerprint(data)
    with path.open("x",encoding="utf8",newline="\n") as f:
        json.dump(data,f,indent=2,ensure_ascii=False)
        f.write("\n")
    return data["sha256"]


def verify(name,snapshot=True):
    lock=load(DATA/(name+".lock.json"))
    if snapshot:
        verify_base()
    check(lock["sha256"]==fingerprint({k:v for k,v in lock.items() if k!="sha256"}),"lock checksum")
    for k,v in manifest(name).items():
        if lock[k]!=v:
            raise Fault(f"preregistration changed: {k}")
    return lock
