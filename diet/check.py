"""Run only the selected-revision tests, type check and application build in private exports."""
from pathlib import Path
import os
import re
import subprocess
import tempfile

from .common import DEPS, EXP, LAB, OUT, PIN, ROOT, TARGET, clean_env, command, digest, encode, export_tree, git, save, verify_base
import json


def probes(path):
    return json.loads(command("node", EXP / "probe.mjs", path, timeout=15, env=clean_env(LAB / "probe-home")))


def tests(path, run, build=True):
    run.mkdir(parents=True, exist_ok=True)
    env = clean_env(run / "home")
    bins = DEPS / "node_modules"
    tasks = {
        "regression": ["node", "scripts/validate-selected-revision-contract.mjs"],
        "typecheck": ["node", bins / "typescript/bin/tsc", "--noEmit"],
    }
    if build:
        tasks.update(build=["node", bins / "electron-vite/bin/electron-vite.js", "build"],
                     package=["node", "scripts/build-packaged-agent.mjs"])
    results = {}
    for name, args in tasks.items():
        r = subprocess.run(args, cwd=path, capture_output=True, env=env, timeout=180)
        log = (r.stdout + r.stderr)
        (run / (name + ".log")).write_bytes(log)
        results[name] = r.returncode == 0
    products = {p.relative_to(path).as_posix(): {"bytes":p.stat().st_size, "sha256":digest(p.read_bytes())}
                for p in (path / "out").rglob("*") if p.is_file()}
    save(run / "artifacts.json", products)
    if build:
        results["outputs"] = all(any(name.startswith("out/" + kind + "/") for name in products)
                                 for kind in ("agent", "main", "renderer", "preload"))
    return results


def migrate():
    verify_base()
    path = Path(tempfile.mkdtemp(dir=DEPS)) / "source"
    export_tree(path)
    before = probes(path)
    git("apply", "--check", EXP / "locked-dialogue.patch", cwd=path)
    git("apply", EXP / "locked-dialogue.patch", cwd=path)
    after = probes(path)
    checks = tests(path, LAB / "migration")
    report = dict(commit=PIN["commit"], statement="P10", before=before, after=after, checks=checks,
                  patch_sha256=digest((EXP / "locked-dialogue.patch").read_bytes()))
    save(OUT / "migration.json", report)
    print(encode(report))
    verify_base()
    if all(before.values()) or not all(after.values()) or not all(checks.values()):
        raise ValueError("Missing red/green evidence. See .lab/migration/")
