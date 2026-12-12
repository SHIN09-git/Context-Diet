"""Small, deterministic building blocks shared by the three tasks."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from diet.common import BASE, LAB, PIN, ROOT, RUNS, clean_env, digest, encode, load, save

DATA = ROOT / "experiments" / "acm"
LOCAL = LAB / "acm"
TRACES = RUNS / "acm"
REPORTS = ROOT / "reports" / "acm"
TASKS = ("code", "novel", "ledger")
ARMS = "ABCD"


class Invalid(ValueError):
    """An action the controller must reject without changing business state."""


class Fault(RuntimeError):
    """Unscorable infrastructure failure. Never relabel as a wrong answer."""


def check(value, message):
    if not value:
        raise Invalid(message)


def size(value: str) -> int:
    return len(value.encode("utf-8"))


def fingerprint(value: Any) -> str:
    return digest(encode(value))


def array(items):
    return {"type": "array", "items": items}


def field(*values):
    return {"type": "string", "enum": list(values)}


def shape(**fields):
    return {"type": "object", "properties": {
        k: {"type": v} if isinstance(v, str) else v for k, v in fields.items()
    }, "required": list(fields), "additionalProperties": False}


def validate(value, schema):
    """Strict subset used for CLI responses. Unknown properties cannot confer authority."""
    kind = schema["type"]
    expected = {"object": dict, "array": list, "integer": int, "string": str, "boolean": bool}
    check(type(value) is expected[kind], f"expected {kind}")
    if kind == "object":
        props = schema["properties"]
        check(value.keys() == props.keys(), "unexpected or missing fields")
        for name, child in props.items():
            validate(value[name], child)
    elif kind == "array":
        for item in value:
            validate(item, schema["items"])
    elif kind == "string":
        check(not re.search(r"[\ud800-\udfff]", value), "invalid unicode")
        if "enum" in schema:
            check(value in schema["enum"], "unexpected option")


def node(script: str, payload: dict, timeout=25):
    """Only trusted adapters get a system process. Submissions are passed as JSON data."""
    if script not in {"novel", "d3"}:
        raise Fault("unknown adapter")
    LOCAL.mkdir(exist_ok=True, parents=True)
    with tempfile.TemporaryDirectory(dir=LOCAL) as home:
        env = clean_env(Path(home))
        env["TZ"] = "UTC"
        try:
            p = subprocess.run(["node", DATA / f"{script}.mjs"], cwd=home, env=env, input=encode(payload).encode(),
                               capture_output=True, timeout=timeout)
        except subprocess.TimeoutExpired as exc:
            raise Fault(f"{script} adapter timeout") from exc
    if p.returncode:
        # Do not include input, user paths or generated module contents in reports.
        raise Fault(f"{script} failed: " + p.stderr.decode("utf8", "replace")[:360])
    try:
        return json.loads(p.stdout)
    except (ValueError, UnicodeError) as exc:
        raise Fault(f"invalid {script} response") from exc


class Job:
    """One in-memory subject per trial. The policy never receives the private evaluator."""
    name: str
    contract: str
    schema: dict

    def __init__(self, variant: int):
        self.variant = variant
        self.operations: list[dict] = []
        self.done = False
        self.status = "进行中"

    def record(self, action, **details):
        self.operations.append({"op": action, **details})

    def release(self, shelf, turn):
        raise NotImplementedError

    def act(self, payload, shelf, turn):
        raise NotImplementedError

    def deliverable(self):
        raise NotImplementedError

    def evaluate(self):
        raise NotImplementedError

    def blind(self):
        raise NotImplementedError
