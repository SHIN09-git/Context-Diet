import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

ROOT = Path(__file__).resolve().parents[1]
LAB = ROOT / ".lab"
EXP = ROOT / "experiments/novel"
BASE = LAB / "snapshot"
DEPS = LAB / "deps"
OUT = ROOT / "reports/novel"
RUNS = ROOT / ".runs"
TARGET = "src/services/revision/selectedRevision.ts"


def load(path):
    return json.loads(Path(path).read_bytes())


PIN = load(EXP / "source.json")


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def save(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf8", newline="\n")
    tmp.replace(path)


def command(*args, cwd=ROOT, data=None, timeout=180, env=None):
    result = subprocess.run(args, input=data, cwd=cwd, capture_output=True, timeout=timeout, env=env)
    if result.returncode:
        raise RuntimeError(f"{args[0]} failed ({result.returncode}): " +
                           (result.stderr or result.stdout).decode("utf8", "replace")[-1200:])
    return result.stdout


def git(*args, cwd=BASE, **kwargs):
    return command("git", *args, cwd=cwd, **kwargs).decode("utf8").strip()


def clean_env(home):
    home.mkdir(parents=True, exist_ok=True)
    env = {k: v for k, v in os.environ.items() if k.upper() in
           {"SYSTEMROOT", "COMSPEC", "WINDIR", "PATH", "PATHEXT", "SYSTEMDRIVE", "LANG", "LC_ALL"}}
    env.update(dict.fromkeys(("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "TMP", "TEMP", "TMPDIR",
                              "XDG_CONFIG_HOME", "XDG_CACHE_HOME"), str(home)))
    env.update(CI="1", NO_COLOR="1", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL=os.devnull)
    return env


def verify_base():
    if (git("rev-parse", "HEAD") != PIN["commit"] or git("rev-parse", "HEAD^{tree}") != PIN["tree"]
            or git("status", "--porcelain", "--ignored")):
        raise ValueError("Snapshot differs from pinned commit or contains extra files")


def export_tree(dest):
    """Materialize tracked blobs without a remote, refs, history, untracked files or secrets."""
    dest.mkdir(parents=True, exist_ok=False)
    command("git", "checkout-index", "-a", "--prefix=" + dest.resolve().as_posix() + "/", cwd=BASE)


def install_deps():
    DEPS.mkdir(parents=True, exist_ok=True)
    for name in ("package.json", "package-lock.json"):
        shutil.copyfile(BASE / name, DEPS / name)
    command(shutil.which("npm"), "ci", "--ignore-scripts", "--no-audit", "--no-fund", "--prefer-offline",
            cwd=DEPS, timeout=480)
