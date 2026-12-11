"""One bounded Codex CLI request per process. No API keys, shell tools or reusable thread."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
from urllib.request import getproxies

from .common import clean_env, command, encode, save, digest

SYSTEM = "只处理本条请求提供的材料。不要调用工具、读取文件或联网。只返回要求的 JSON 对象，不加说明或 Markdown。"
DISABLED = ["apps", "plugins", "hooks", "multi_agent", "memories", "shell_tool", "shell_snapshot",
            "skill_search", "image_generation", "view_image", "goals", "in_app_browser", "computer_use"]
FLAGS = ["-c", "project_doc_max_bytes=0", "-c", "skills.include_instructions=false",
         "-c", "suppress_unstable_features_warning=true", "-c", 'web_search="disabled"', "-c", 'forced_login_method="chatgpt"',
         "-c", "features.skip_host_skill_discovery=true", "-c", 'model_provider="openai"'] + [
             arg for feature in DISABLED for arg in ("-c", f"features.{feature}=false")]


def obj(**fields):
    return {"type":"object", "properties":{key:({"type":v} if isinstance(v, str) else v) for key,v in fields.items()},
            "required":list(fields), "additionalProperties":False}


@contextmanager
def session():
    """A temporary profile with a link to the existing login only; never store credentials in a run."""
    home = Path(os.environ.get("CODEX_HOME", Path.home() / ".codex")).resolve()
    login = home / "auth.json"
    if not login.is_file() or not login.stat().st_size:
        raise ValueError("Set CODEX_HOME to an existing ChatGPT subscription login")
    temp = home / "tmp"
    temp.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=temp, prefix="diet-") as profile, tempfile.TemporaryDirectory() as empty:
        cwd = Path(empty)
        env = clean_env(Path(profile) / "private")
        for protocol, proxy in getproxies().items():
            if protocol in {"http", "https", "no"}:
                env[protocol.upper() + "_PROXY"] = proxy
        env["CODEX_HOME"] = profile
        os.link(login, Path(profile) / "auth.json")
        exe = shutil.which(os.environ.get("DIET_CODEX", "codex"))
        if not exe:
            raise ValueError("Codex CLI missing")
        auth = subprocess.run([exe, "login", "status"], env=env, cwd=cwd, capture_output=True, timeout=30)
        if auth.returncode or b"Logged in using ChatGPT" not in (auth.stdout + auth.stderr):
            raise RuntimeError("Subscription login required; do not use an API key")
        yield exe, env, cwd


def parse_events(events):
    calls, replies, usage, thread = [], [], None, None
    for event in events:
        if event["type"] == "thread.started":
            thread = event.get("thread_id")
        if event["type"] == "turn.completed":
            usage = event.get("usage")
        item = event.get("item", {})
        if item.get("type") == "agent_message" and event["type"] == "item.completed":
            replies.append(item.get("text", ""))
        elif item.get("type") not in {None, "reasoning", "agent_message"}:
            calls.append(item.get("type"))
    if not thread or not usage or not replies or calls:
        raise ValueError(f"Missing thread/usage/answer or unexpected tool events: {calls}")
    return thread, usage, replies[-1]


def request(prompt, schema, config, folder):
    folder.mkdir(parents=True, exist_ok=False)
    if len(prompt.encode()) > config["max_prompt_bytes"]:
        raise ValueError("Prompt budget exceeded before launch")
    save(folder / "request.json", dict(system=SYSTEM, prompt=prompt, schema=schema, config=config, flags=FLAGS))
    with session() as (exe, env, cwd):
        spec = cwd / "format.json"
        save(spec, schema)
        (cwd / "system.txt").write_bytes(SYSTEM.encode())
        args = [exe, "exec", "--ignore-user-config", "--ignore-rules", "--ephemeral", "--skip-git-repo-check",
                "--sandbox", "read-only", "--json", "--color", "never", *FLAGS,
                "-c", "model_instructions_file=" + json.dumps((cwd / "system.txt").as_posix()),
                "-m", config["model"], "-c", "model_reasoning_effort=" + json.dumps(config["effort"]),
                "-c", f'model_context_window={config["context_window"]}', "--output-schema", spec, "-"]
        start = time.monotonic()
        proc = subprocess.run(args, cwd=cwd, env=env, input=prompt.encode(), capture_output=True,
                              timeout=config["timeout_seconds"])
        elapsed = round(time.monotonic() - start, 3)
        if proc.returncode:
            # Do not persist stderr or unknown authentication messages.
            reason = "CLI exit " + str(proc.returncode)
            for phrase in ("usage limit", "rate limit", "not supported", "invalid_json_schema", "unauthorized",
                           "stream disconnected", "failed to connect", "sandbox", "unknown model"):
                if phrase in (proc.stderr + proc.stdout).decode("utf8","ignore").lower():
                    reason += " " + phrase
            raise RuntimeError(reason)
        events = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
        save(folder / "events.json", events)
        thread, usage, answer = parse_events(events)
        if usage["input_tokens"] + usage["output_tokens"] > config["max_total_tokens"]:
            raise ValueError("Observed tokens exceeded registered per-session ceiling")
        if any(p.name not in {"system.txt", "format.json"} for p in cwd.iterdir()):
            raise ValueError("unexpected file in model workspace")
        metrics = dict(thread_digest=digest(thread), elapsed_seconds=elapsed, input_tokens=usage["input_tokens"],
                       output_tokens=usage["output_tokens"], reasoning_tokens=usage.get("reasoning_output_tokens"),
                       cached_input_tokens=usage.get("cached_input_tokens"), api_cost=None, tool_calls=0,
                       invalid_calls=0, document_reads=0, human_interventions=0, revisions=0)
        save(folder / "metrics.json", metrics)
        parsed = json.loads(answer)
        save(folder / "answer.json", parsed)
        return parsed, metrics
