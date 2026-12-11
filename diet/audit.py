"""Static inventory. Only the explicitly pinned Novel adapter evaluates repository modules."""
from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re

from .common import BASE, EXP, LAB, OUT, PIN, clean_env, command, digest, encode, git, load, save, verify_base

MD = {".md", ".mdx", ".mdc", ".rst", ".txt", ".prompt", ".jinja", ".jinja2", ".mustache", ".hbs"}
CODE = {".ts", ".mts", ".js", ".mjs", ".tsx", ".jsx", ".cjs"}
DIRECTIONS = re.compile(r"必须|不得|只能|需要|禁止|请|不要|不能|只输出|你是|应当|先读|you are |must |never |do not ", re.I)
IGNORE = {".git", "node_modules", "dist", ".lab", ".runs", ".venv", "__pycache__"}
ACTIONS = {"KEEP", "INVESTIGATE", "LAZY_LOAD", "GENERATE", "ENFORCE", "REMOVE", "PROTECT"}
KEY_DOCS = {"AGENTS.md", "CONTRIBUTING.md", "TESTING.md", "SECURITY.md", "docs/AGENT_TOOL_API.md",
            "docs/AGENT_PROJECT_AUTHORIZATION.md", "src/services/ai/LessAiToneSkill.ts",
            "src/services/ai/RevisionAI.ts", "src/services/ai/AIPromptTemplates.ts"}


def adapter(op, obj, root=BASE):
    return json.loads(command("node", EXP / "tools.mjs", op, root, data=encode(obj).encode(),
                              env=clean_env(LAB / "reader")))


def tokens(s):
    # Rough heuristic for mixed English / CJK. Never used for measured consumption.
    return math.ceil(sum(1 if ord(c) > 127 else 0.25 for c in s))


def paths(root):
    if (root / ".git").exists():
        names = command("git", "ls-files", "-z", cwd=root).decode().split("\0")
    else:
        names = [p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file()]
    for name in sorted(set(names) - {""}):
        p = root / name
        if (not IGNORE.intersection(p.parts[len(root.parts):]) and p.is_file()
                and not p.is_symlink() and p.resolve().is_relative_to(root)
                and not p.name.startswith(".env") and p.name not in {"auth.json", "credentials.json"}
                and p.suffix.lower() not in {".pem", ".key", ".sqlite", ".db", ".p12"}):
            yield name


def layer(text, role):
    if role == "fixture" or re.search(r"^【?(?:正文原文|人物设定|作者样稿|前文|世界观|历史剧情)[：:]", text):
        return "L5"
    if re.search(r"对白|叙事|风格|口气|文笔|节奏|文学|语气|潜台词|修辞|AI 味|伏笔|对话自然", text):
        return "L4"
    if re.search(r"权限|禁止|不允许|不能|不得|冲突|事务|只读|只写|校验|不能|授权|只可|must not|never ", text, re.I):
        return "L1"
    if role == "descriptor" or re.search(r"参数|返回值|枚举|字段|schema|\bJSON\b|agent\.\w+|接口|[Ii]nput", text):
        return "L2"
    return "L3"


def clauses(line):
    # Keep Markdown inline code and common abbreviations intact.
    items = re.split(r"(\x60[^\x60]*\x60)", line)
    piece = ""
    for i, item in enumerate(items):
        if i % 2:
            piece += item
            continue
        for part in re.split(r"(?<=[。！？；;])|(?<=\.)\s+(?=[A-Z])|(?<=[，、])(?=不得|禁止|不能|必须|不要|只在|不初始化|不切换|不写入)", item):
            if piece and piece[-1] in "。！？；;.，、" and part:
                yield piece.strip()
                piece = ""
            piece += part
    if piece.strip():
        yield piece.strip()


def anchors(root):
    def find(path, anchor):
        matches = [(i, s.strip()) for i, s in enumerate((root / path).read_text("utf8").splitlines(), 1)
                   if anchor in s]
        if not matches:
            raise ValueError(f"Stale evidence: {path} {anchor}")
        i, s = matches[0]
        return dict(path=path, line=i, anchor=anchor, line_hash=digest(s)[:16])
    links = []
    for key, p, text, level, who, action, reason, kind, refs in load(EXP / "evidence.json"):
        if action not in ACTIONS or (level=="L5" and action!="PROTECT"):
            raise ValueError(f"Invalid action for {key}")
        source = find(p, text)
        links.append(dict(id=key, source=source, layer=level, agent=who, action=action, reason=reason,
                          enforcement=kind, evidence=[find(*ref.split("|", 1)) for ref in refs]))
    return links


def schema_fields(tools):
    """Address compiled properties by JSON pointer, including arrays and alternatives."""
    def walk(tool, schema, pointer):
        if not isinstance(schema, dict):
            return
        for name, child in schema.get("properties", {}).items():
            pos = pointer + "/properties/" + name.replace("~","~0").replace("/","~1")
            yield dict(id=digest(tool + pos)[:16], tool=tool, pointer=pos, agent="product",
                       layer="L2", action="GENERATE", required=name in schema.get("required",[]),
                       type=child.get("type"), enum=child.get("enum"), schema_sha256=digest(encode(child)),
                       enforcement="declared_schema", load="tool_discovery")
            yield from walk(tool, child, pos)
        if "items" in schema:
            yield from walk(tool, schema["items"], pointer+"/items")
        for key in ("oneOf","anyOf","allOf"):
            for i,child in enumerate(schema.get(key, [])):
                yield from walk(tool,child,f"{pointer}/{key}/{i}")
    for t in tools:
        yield from walk(t["name"], t["inputSchema"], "/inputSchema")


def scan(root, out, novel=False):
    root, out = root.resolve(), out.resolve()
    if not root.is_dir() or out.is_relative_to(root):
        raise ValueError("Choose an output directory outside the scanned repository")
    names = list(paths(root))
    if novel:
        if root != BASE:
            raise ValueError("unexpected source")
        verify_base()
    raw = adapter("scan", [n for n in names if n.startswith("src/") and Path(n).suffix in CODE]) if novel else {}
    links = anchors(root) if novel else []
    strings, tools = raw.get("strings", {}), raw.get("tools", [])
    references = set()
    for n in names:
        if Path(n).name.lower() == "skill.md":
            for match in re.findall(r"\]\(([^)#]+)", (root / n).read_text("utf8", errors="replace")):
                ref = (root / n).parent.joinpath(match).resolve()
                if ref.is_relative_to(root):
                    references.add(ref.relative_to(root).as_posix())
    files, atoms = {}, []
    seen, duplicates, polarity = Counter(), defaultdict(list), defaultdict(dict)
    for n in names:
        f = root / n
        data = f.read_bytes()
        fp = digest(data)
        suffix = f.suffix.lower()
        if b"\0" in data or suffix in {".png", ".jpg", ".ico", ".pdf", ".woff", ".woff2"}:
            if n in references:
                files[n] = dict(bytes=len(data), sha256=fp, purpose="skill resource", agent="unknown",
                                action="INVESTIGATE", tokens_estimate=None, load="on_demand")
            continue
        body = data.decode("utf-8-sig", "replace")
        rows = []
        skill = f.name.lower() == "skill.md" or n in references or "/skills/" in "/" + n.lower()
        rules = f.name.lower() in {"agents.md", "claude.md", ".cursorrules", ".clinerules", ".windsurfrules"} or (
            n.startswith((".cursor/rules/", ".github/instructions/", ".claude/rules/")))
        if (suffix in MD or skill or rules or (n.startswith(".") and "instruction" in n)
                or ("prompt" in n.lower() and suffix in {".json", ".yaml", ".yml"})):
            role = ("fixture" if "fixtures/" in n else "skill" if skill else "rule" if rules else
                    "prompt" if suffix in {".prompt", ".jinja", ".jinja2", ".mustache", ".hbs"} else "documentation")
            for line, text in enumerate(body.splitlines(), 1):
                if text.strip() and not text.lstrip().startswith(("#", "\x60\x60\x60", "<!--", "---", "| ---")):
                    rows.append((line, text, role))
        elif n in strings:
            rows = [(r["line"], r["value"], r["role"]) for r in strings[n]]
            role = "prompt" if any(r[2] == "prompt" for r in rows) else (
                "descriptor" if any(r[2] == "descriptor" for r in rows) else "candidate")
        elif suffix in CODE | {".py", ".go", ".rs", ".rb", ".java", ".yaml", ".yml", ".json", ".toml"}:
            if novel and n.startswith("src/") and suffix in CODE:
                continue
            role = "fixture" if "/fixtures/" in n else "candidate"
            for line, text in enumerate(body.splitlines(), 1):
                if DIRECTIONS.search(text) or re.search(r"\b(system_prompt|prompt|instructions?)\b\s*[:=]", text, re.I):
                    rows.append((line, text, role))
        else:
            continue
        if not rows and not (suffix in MD or rules or skill):
            continue
        if novel and n.startswith("src/renderer/") and role=="prompt":
            role = "candidate"  # Interface copy in the Prompt editor isn't necessarily a model instruction.
            rows = [(line,text,"candidate") for line,text,_ in rows]
        who = "developer"
        if role in {"descriptor", "prompt", "fixture"} or (novel and n in {
                "AGENTS.md", "docs/AGENT_PROJECT_AUTHORIZATION.md", "docs/AGENT_TOOL_API.md"}):
            who = "product"
        elif novel and (n.startswith("docs/OPTIMIZATION_") or n in {
                "docs/AGENT_RUNTIME_PLAN.md","docs/PIPELINE_RELIABILITY.md","docs/OPEN_SOURCE_GUIDE.md",
                "docs/RELEASE_ARTIFACTS.md","PUBLIC_RELEASE_CHECKLIST.md","docs/BACKEND_PERFORMANCE_REVIEW.md"}):
            who = "developer"
        elif role == "candidate" or (role == "documentation" and n not in {"CONTRIBUTING.md", "TESTING.md", "SECURITY.md"}):
            who = "unknown"
        load_mode = {"rule": "client_dependent", "skill": "on_demand", "prompt": "runtime_conditional",
                     "descriptor": "tool_discovery", "documentation": "on_demand",
                     "fixture": "test_only", "candidate": "unconfirmed"}[role]
        files[n] = dict(bytes=len(data), sha256=fp, tokens_estimate=tokens(body), purpose=role, agent=who,
                        load=load_mode, default=None if role in {"rule", "descriptor", "candidate", "skill"} else False,
                        on_demand=True if role in {"documentation", "skill"} else None,
                        layers=Counter(), evidence_ids=[], duplicates=[], conflicts=[], enforcement=[],
                        action="PROTECT" if role == "fixture" else "INVESTIGATE", confidence="low")
        for line, text, kind in rows:
            for phrase in clauses(text):
                if not re.search(r"[A-Za-z\u3400-\u9fff]", phrase):
                    continue
                norm = " ".join(phrase.split()).strip("-* ")
                base = digest(n + "\n" + norm)[:16]
                seen[base] += 1
                key = f"{base}-{seen[base]}"
                level = layer(phrase, kind)
                action = {"L5": "PROTECT", "L4": "KEEP", "L2": "GENERATE" if kind == "descriptor" else "INVESTIGATE"}.get(level, "INVESTIGATE")
                if kind == "candidate" and level != "L5":
                    action = "INVESTIGATE"
                row = dict(id=key, path=n, line=line, text=phrase, agent=who, layer=level, tokens_estimate=tokens(phrase),
                           action=action, confidence="low", role=kind, evidence=[], duplicate_of=None, conflict_with=None)
                for link in links:
                    src = link["source"]
                    if n == src["path"] and line == src["line"] and src["anchor"] in phrase:
                        row.update(layer=link["layer"], action=link["action"], confidence="reviewed", agent=link["agent"])
                        row["evidence"].append(link["id"])
                        link.setdefault("atoms", []).append(key)
                        files[n]["evidence_ids"].append(link["id"])
                        files[n]["enforcement"].append(link["enforcement"])
                files[n]["layers"][row["layer"]] += 1
                if len(norm) >= 14:
                    duplicates[norm].append(row)
                match = re.fullmatch(r"(?:[-\d. ]*)(禁止|不得|不要|必须|应当)(.{5,})", norm)
                if match:
                    polarity[match[2].rstrip("。")][match[1] in {"禁止", "不得", "不要"}] = row
                atoms.append(row)
    for group in duplicates.values():
        for row in group[1:]:
            row["duplicate_of"] = group[0]["id"]
            files[row["path"]]["duplicates"].append(group[0]["path"])
    for pair in polarity.values():
        if len(pair) == 2:
            for flag, row in pair.items():
                row["conflict_with"] = pair[not flag]["id"]
                files[row["path"]]["conflicts"].append(pair[not flag]["id"])
    for f in files.values():
        for field in ("duplicates", "conflicts", "enforcement", "evidence_ids"):
            if field in f:
                f[field] = sorted(set(f[field]))
    if novel and any(not link.get("atoms") for link in links):
        raise ValueError([link["id"] for link in links if not link.get("atoms")])
    details = LAB / "audit" if novel else out
    details.mkdir(parents=True, exist_ok=True)
    (details / "statements.jsonl").write_text("".join(encode(a) + "\n" for a in atoms), "utf8", newline="\n")
    save(out / "files.json", files)
    save(out / "trace.json", links)
    save(details / "tools.json", tools)
    if tools:
        fields = list(schema_fields(tools))
        (out / "fields.jsonl").write_text("".join(encode(a) + "\n" for a in fields), "utf8", newline="\n")
        (out / "key-statements.jsonl").write_text("".join(encode(a) + "\n" for a in atoms
                                     if a["path"] in KEY_DOCS), "utf8", newline="\n")
        save(out / "contracts.json", {t["name"]: dict(risk=t.get("riskLevel"), description=t["description"],
             required=t["inputSchema"].get("required", []), schema_hash=digest(encode(t["inputSchema"])),
             schema_bytes=len(encode(t["inputSchema"]).encode()), schema_tokens_estimate=tokens(encode(t["inputSchema"])))
             for t in tools})
    summary = dict(source=PIN if novel else None, files_considered=len(names), candidates=len(files),
                   markdown=sum(n.lower().endswith(".md") for n in files), tools=len(tools),
                   schema_fields=len(fields) if tools else 0,
                   bytes=sum(f["bytes"] for f in files.values()), statements=len(atoms),
                   purposes=Counter(f["purpose"] for f in files.values()), reviewed=len(links),
                   layers=Counter(a["layer"] for a in atoms), agents=Counter(a["agent"] for a in atoms),
                   repeats=sum(bool(a["duplicate_of"]) for a in atoms),
                   conflict_candidates=sum(bool(a["conflict_with"]) for a in atoms) // 2,
                   estimate="ceil(non-ASCII characters + ASCII characters / 4), not measured model input",
                   statements_sha256=digest((details / "statements.jsonl").read_bytes()))
    save(out / "audit.json", summary)
    print(encode(summary))
    if novel:
        verify_base()
    return summary
