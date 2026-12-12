"""Bounded live trials. Replaying a trial uses recorded answers, never the subscription."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import threading
import time

from .base import *
from .engine import Runtime, judge_request, judge_result
from .provider import MODEL, SYSTEM, PARAMS, Limit, charge, invoke, interpret, quota, version
from .registry import stamp, verify, plan
from .stats import decide


def request_record(prompt,schema):
    return dict(system=SYSTEM,prompt=prompt,schema=schema,model=MODEL,flags=PARAMS)


def assert_call(call,prompt,schema):
    check(call["prompt_sha256"]==digest(prompt),"mismatched prompt")
    check(size(prompt)<=MODEL["max_request_bytes"] and size(encode(schema))<=MODEL["max_schema_bytes"],
          "packet exceeds envelope")
    check(call["answer_bytes"]==size(call["answer_text"])<=MODEL["max_completion_bytes"],"response size")
    check(re.fullmatch("[a-f0-9]{64}",call["thread_sha256"]) and call["native_tool_calls"]==0,"session boundary")
    check(call["api_cost"] is None and 0<=call["seconds"]<=MODEL["max_seconds"]+5,"cost or time")
    usage=call["usage"]
    check(0<charge(call)<=MODEL["window"] and
          all(type(usage[k]) is int and usage[k]>=0 for k in ("input_tokens","output_tokens")),"usage")
    for k,j in (("cached_input_tokens","input_tokens"),("reasoning_output_tokens","output_tokens")):
        check(usage[k] is None or 0<=usage[k]<=usage[j],"invalid token subset")
    value=json.loads(call["answer_text"])
    validate(value,schema)
    return value


def recorded(folder,prompt,schema):
    """Bind the raw event stream, CLI packet and derived measurements before accepting a result."""
    check(load(folder/"input.json")==request_record(prompt,schema),"input mismatch")
    call=load(folder/"usage.json")
    data=interpret(load(folder/"events.json"))
    check(data==(call["thread_sha256"],call["usage"],call["answer_text"]),"raw event mismatch")
    return assert_call(call,prompt,schema),call


def replay(card,slot,limits,*,root=None):
    check(slot==card["subject"] and limits==card["limits"],"allocation mismatch")
    rt=Runtime(slot,limits)
    prompts=[]
    for i,row in enumerate(card["steps"],1):
        prompt,schema=rt.request()
        call=row["call"]
        answer=assert_call(call,prompt,schema)
        if root:
            check(read_final(root/slot["id"]/f"turn-{i:02}",prompt,schema)[1]==call,"CLI mismatch")
        check(rt.accept(answer,call)==row,"state or trace mismatch")
        prompts.append(prompt)
    prompt,schema=judge_request(rt.job)
    assert_call(card["judge"],prompt,schema)
    if root:
        check(read_final(root/slot["id"]/"judge",prompt,schema)[1]==card["judge"],"judge mismatch")
    check(rt.card(card["judge"])==card,"score or sealed result mismatch")
    return rt,prompts


def read_final(folder,prompt,schema):
    path=folder/"attempt-2"
    return recorded(path if path.exists() else folder/"attempt-1",prompt,schema)


class Meter:
    """One durable reservation per CLI launch, including any permitted technical retries."""
    def __init__(self,root,lock,spec):
        self.root=root
        self.lock=threading.Lock()
        self.stopped=False
        self.spec=spec
        self.path=root/"meter.json"
        if self.path.is_file():
            self.data=load(self.path)
            check(self.data["registration"]==lock["sha256"],"wrong registry")
        else:
            self.data=dict(registration=lock["sha256"],started=stamp(),reservations=[],windows=[])
        self.until_check=0

    def reserve(self,path,extra):
        with self.lock:
            if self.stopped:
                raise Limit("meter stopped")
            key=path.relative_to(self.root).as_posix()
            rows=self.data["reservations"]
            check(all(r["request"]!=key for r in rows),"request was already reserved")
            cap=self.spec["max_extra_sessions" if extra else "max_normal_sessions"]
            if sum(r["extra"]==extra for r in rows)>=cap:
                raise Limit("registered session allowance exhausted")
            if self.until_check==0:
                try:
                    windows=quota()
                except Exception:
                    self.stopped=True
                    raise
                self.data["windows"].append(dict(at=len(rows),utc=stamp(),windows=windows))
                self.until_check=self.spec["quota_check_every"]
            self.until_check-=1
            rows.append(dict(request=key,utc=stamp(),extra=extra))
            save(self.path,self.data)

    def stop(self):
        with self.lock:
            self.stopped=True


def metered(meter,path,prompt,schema,review_job=None):
    # Transfer failures with no delivered message and invalid formal verdicts are the only retry classes.
    for attempt in (1,2):
        directory=path/f"attempt-{attempt}"
        retry=directory/"technical.json"
        if retry.exists() and attempt==1:
            continue
        if directory.exists():
            if not (directory/"usage.json").is_file():
                raise Fault("interrupted reservation without valid measurement")
            value,call=recorded(directory,prompt,schema)
        else:
            meter.reserve(directory,attempt>1)
            try:
                value,call=invoke(prompt,schema,directory)
            except Limit:
                meter.stop()
                raise
            except Fault as e:
                if attempt==1 and str(e).startswith("CLI exit") and str(e).endswith(("stream disconnected","failed to connect")):
                    save(retry,dict(note=str(e),tokens=None))
                    continue
                raise
            check(recorded(directory,prompt,schema)==(value,call),"raw response crossover")
        if review_job is not None:
            try:
                judge_result(review_job,value)
            except Invalid as e:
                if attempt==1:
                    save(retry,dict(note=str(e),tokens=charge(call)))
                    continue
                raise
        return value,call
    raise Fault("attempt budget exhausted")


def worker(meter,slot):
    root=meter.root/slot["id"]
    task,arm,variant=slot["task"],slot["arm"],slot["variant"]
    limits=meter.spec["tasks"][task]
    if (root/"card.json").is_file():
        return load(root/"card.json")
    if (root/"failure.json").exists():
        return None
    begin=time.monotonic()
    if not (root/"allocation.json").is_file():
        save(root/"allocation.json",dict(started=stamp(),subject=slot))
    try:
        rt=Runtime(slot,limits)
        while not rt.finished:
            prompt,schema=rt.request()
            turn=len(rt.steps)+1
            path=root/f"turn-{turn:02}"
            value,call=metered(meter,path,prompt,schema)
            row=rt.accept(value,call)
            save(path/"result.json",row)
            print(f"{task}/{arm}/{variant} {turn:02} {charge(call)} tok "
                  f"ctx={len(row['memory'])} rejected={row['rejected']}",flush=True)
        save(root/"sources.json",rt.shelf.raw())
        save(root/"submission.json",rt.job.deliverable())
        prompt,schema=judge_request(rt.job)
        if re.search(r"(?:策略|实验组|condition|arm)[ =：:]*[ABCD](?:组|\\b)",encode(rt.job.deliverable())):
            meter.stop()
            raise Fault("possible blinding leak")
        _,judge=metered(meter,root/"judge",prompt,schema,rt.job)
        card=rt.card(judge)
        save(root/"timing.json",dict(ended=stamp(),seconds=round(time.monotonic()-begin,3)))
        save(root/"card.json",card)
        print(f"DONE {task}/{arm}/{variant} {card['grade']['quality']} "
              f"qualified={card['grade']['qualified']}",flush=True)
        return card
    except Limit:
        meter.stop()
        raise
    except Exception as e:
        # Exclude potentially sensitive third-party exception messages.
        message=str(e)[:280] if type(e) in (Invalid,Fault) else type(e).__name__
        save(root/"failure.json",dict(ended=stamp(),error=message))
        print(f"MISSING {task}/{arm}/{variant} {message}",flush=True)
        if isinstance(e,Fault) and ("boundary" in str(e) or "blinding" in str(e) or "built-in" in str(e)):
            meter.stop()
        return None


def stage(meter,slots):
    out=[]
    with ThreadPoolExecutor(max_workers=meter.spec["concurrency"]) as pool:
        pending={pool.submit(worker,meter,s) for s in slots}
        for future in as_completed(pending):
            try:
                value=future.result()
            except Exception:
                meter.stop()
                for f in pending:
                    f.cancel()
                raise
            if value:
                out.append(value)
    return out


def study(name,run_id):
    """An experiment is intentionally a command, not a side effect of tests or analysis."""
    check(re.fullmatch("[a-z0-9-]{1,36}",run_id),"bad run id")
    lock=verify(name)
    version()
    spec=plan(name)
    path=TRACES/name/run_id
    path.mkdir(exist_ok=True,parents=True)
    gate=path/"active"
    # Process-wide reservation to prevent accidental duplicate launches.
    with gate.open("x") as f:
        f.write(stamp())
    try:
        check(not (path/"ended.json").exists(),"run already closed")
        meter=Meter(path,lock,spec)
        cards=[]
        for v in range(1,spec["primary_repeats"]+1):
            slots=[s for s in lock["slots"] if s["variant"]==v]
            cards+=stage(meter,slots)
        outcomes={}
        for task in spec["tasks"]:
            sub=[c for c in cards if c["subject"]["task"]==task]
            if len(sub)==spec["primary_repeats"]*len(spec["arms_selected"]):
                outcomes[task]=decide(sub,task,arms=spec["arms_selected"])
        save(path/"primary.json",outcomes)
        repeat=[s for s in lock["slots"] if s["phase"]=="retest" and outcomes.get(s["task"],{}).get("retest")]
        print("ADDITIONAL BLOCKS",len(repeat),flush=True)
        cards+=stage(meter,repeat)
        save(path/"ended.json",dict(utc=stamp(),valid=len(cards),retests=[s["id"] for s in repeat]))
        print("CLOSED",len(cards),flush=True)
    except Limit as e:
        save(path/"halted.json",dict(utc=stamp(),reason=str(e)))
        print("HALTED",str(e),flush=True)
        raise
    finally:
        gate.unlink()
