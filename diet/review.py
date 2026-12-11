"""A second registered assessment of frozen answers. No worker is called here."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import random
import secrets
import threading

from .codex import SYSTEM, parse_events, request
from .common import EXP, OUT, RUNS, digest, encode, load, save
from .design import BLIND, CONFIG, POLICY, REG, SCHEMA, judge_prompt, preregister
from .report import aggregate, public_cards, require, validate
from .runner import FORMAL
from .score import score

PLAN = EXP / "review-v2.json"
STUDY = load(PLAN)
LOCK = EXP / (STUDY["id"] + ".lock.json")
FOLDER = RUNS / STUDY["id"]
ARCHIVE = OUT / "submissions.json"


def packet(task, answer, artifact):
    head, sep, body = judge_prompt(task,artifact).partition("\n最终产物\n")
    require(sep and body == artifact, "unexpected original rubric")
    submission = encode(answer)
    require(not BLIND.search(submission),"identifier in submission")
    return (head + "\n【实际提交，按此判断交付格式】\n" + submission +
            "\n【阅读参考，以下全文由评测程序应用上述改动后还原，提交者没有交付全文。"
            "请据此判断改动的实际效果，勿把参考全文当成提交格式。】\n" + body)


def inputs():
    prior = load(OUT/"cards.json")
    validate(prior)
    require(prior==public_cards(),"local evidence does not match published v1")
    messages, exports = [],[]
    for entry,card in zip(load(FORMAL/"index.json")["runs"],prior["rows"],strict=True):
        directory = FORMAL / entry["id"]
        answer = load(directory/"worker/answer.json")
        full = (directory/"artifact.txt").read_bytes().decode()
        messages.append(packet(card["task"],answer,full))
        exports.append(dict(slot=entry["slot"], answer=answer, result_sha256=digest(full)))
    require(len(messages)==18 and all(len(p.encode())<=CONFIG["max_prompt_bytes"] for p in messages),
            "review budget")
    return messages, exports


def freeze():
    preregister()
    messages, exports = inputs()
    order = list(range(len(messages)))
    random.Random(STUDY["seed"]).shuffle(order)
    record = dict(parent=digest(REG.read_bytes()), plan=digest(PLAN.read_bytes()),
                  prior_cards=digest((OUT/"cards.json").read_bytes()), code=digest(Path(__file__).read_bytes()),
                  submissions=digest(encode(exports)), order=order, prompts=[digest(p) for p in messages])
    if LOCK.exists():
        require(load(LOCK)==record and load(ARCHIVE)==exports,"review lock changed")
    else:
        save(ARCHIVE,exports)
        save(LOCK,record)
    print("review registration",digest(LOCK.read_bytes()),flush=True)
    return messages


def run_review(resume=False):
    require(LOCK.exists(),"register the review before spending the budget")
    prompts = freeze()
    reg = load(LOCK)
    if not resume:
        FOLDER.mkdir(parents=True,exist_ok=False)
        save(FOLDER/"index.json",dict(registration=digest(LOCK.read_bytes()),
             ids=[secrets.token_hex(12) for _ in prompts]))
    index = load(FOLDER/"index.json")
    require(index["registration"]==digest(LOCK.read_bytes()) and len(index["ids"])==18,"review index")
    previous = {load(path)["thread_digest"] for path in FORMAL.glob("*/*/metrics.json")}
    previous.update(load(path)["thread_digest"] for path in FOLDER.glob("*/metrics.json"))
    stop = threading.Event()
    mutex = threading.Lock()

    def review(i):
        directory = FOLDER/index["ids"][i]
        if directory.exists() or stop.is_set():
            return
        try:
            verdict, metrics = request(prompts[i],SCHEMA["judge"],CONFIG,directory)
            with mutex:
                require(metrics["thread_digest"] not in previous,"repeated thread")
                previous.add(metrics["thread_digest"])
            row = load(OUT/"cards.json")["rows"][i]
            score(row["task"],row["checks"],verdict)
            print("finished",directory.name[:6],flush=True)
        except Exception as exc:
            directory.mkdir(exist_ok=True)
            reason = str(exc)[:200] if isinstance(exc,(ValueError,RuntimeError)) else type(exc).__name__
            save(directory/"missing.json",dict(reason=reason))
            print("missing",directory.name[:6],reason,flush=True)
            if any(t in reason.lower() for t in ("usage limit","rate limit","unauthorized","login","not supported","repeated thread")):
                stop.set()

    with ThreadPoolExecutor(max_workers=POLICY["concurrency"]) as pool:
        list(pool.map(review,reg["order"]))


def audited_reviews():
    messages,exports = inputs()
    reg = load(LOCK)
    index = load(FOLDER/"index.json")
    require(reg["prompts"]==[digest(p) for p in messages] and reg["submissions"]==digest(encode(exports))
            and index["registration"]==digest(LOCK.read_bytes()),"review inputs changed")
    prior = load(OUT/"cards.json")
    previous = {load(path)["thread_digest"] for path in FORMAL.glob("*/*/metrics.json")}
    results = []
    for i,ident in enumerate(index["ids"]):
        directory = FOLDER/ident
        if (directory/"missing.json").exists() or not (directory/"answer.json").exists():
            results.append({"missing":"review"})
            continue
        actual = load(directory/"request.json")
        require(actual["prompt"]==messages[i] and actual["system"]==SYSTEM and actual["config"]==CONFIG
                and actual["schema"]==SCHEMA["judge"] and actual["flags"]==load(REG)["flags"],"prompt drift")
        thread, usage, text = parse_events(load(directory/"events.json"))
        stats = load(directory/"metrics.json")
        require(digest(thread)==stats.pop("thread_digest") and digest(thread) not in previous, "invalid session")
        previous.add(digest(thread))
        for key in ("input_tokens","cached_input_tokens","output_tokens","reasoning_output_tokens"):
            require(usage.get(key)==stats["reasoning_tokens" if key=="reasoning_output_tokens" else key],"usage drift")
        import json
        verdict=json.loads(text)
        require(verdict==load(directory/"answer.json"),"response drift")
        row = prior["rows"][i]
        results.append(dict(**score(row["task"],row["checks"],verdict), judge_metrics=stats))
    return dict(registration=index["registration"],rows=results)


def reassemble(review):
    prior = load(OUT/"cards.json")
    reg = load(LOCK)
    require(digest((OUT/"cards.json").read_bytes())==reg["prior_cards"] and
            digest(encode(load(ARCHIVE)))==reg["submissions"] and
            digest(LOCK.read_bytes())==review["registration"],"frozen results changed")
    for row,update in zip(prior["rows"],review["rows"],strict=True):
        if "missing" not in update:
            require(set(update)==set(score(row["task"],row["checks"],update["judge"]))|{"judge_metrics"},
                    "unexpected scoring fields")
        row.update(update)
        row["wall_seconds"] = row["worker"]["elapsed_seconds"] + update.get("judge_metrics",{}).get("elapsed_seconds",0)
    return prior


def publish(replay=False):
    out = OUT / "review-v2"
    review = load(out/"judgments.json") if replay else audited_reviews()
    merged = reassemble(review)
    summary = aggregate(merged)
    if replay:
        require(summary==load(out/"summary.json"),"review aggregate drift")
    else:
        save(out/"judgments.json",review)
        save(out/"summary.json",summary)
    print("Verified reviews",sum("missing" not in r for r in review["rows"]))
