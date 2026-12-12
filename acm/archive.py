"""Portable, content-addressed experiment archive. No login material or raw account events."""
from __future__ import annotations

import csv
from datetime import datetime
import gzip
import io
import json
from pathlib import Path
import re

from .base import DATA, REPORTS, TRACES, Invalid, check, digest, encode, fingerprint, load
from .engine import judge_request
from .evidence import cost, per_trial, decisions, analyze_rows, field_observations
from .provider import MODEL, interpret
from .protocols import plan,verify,replay
from .actions import transitions,session_rows,table
from .study import request_record


def read_blob(path):
    with gzip.open(path,"rb") as f:
        return json.load(f)


def compress(obj):
    # Keep insertion order for the CLI answer schemas. Use a fixed gzip clock.
    data=json.dumps(obj,ensure_ascii=False,separators=(",",":")).encode()
    output=io.BytesIO()
    with gzip.GzipFile(fileobj=output,mode="wb",mtime=0) as f:
        f.write(data)
    return output.getvalue()


def read_run(name,run_id):
    check(re.fullmatch("[a-z0-9-]{1,36}",run_id),"bad run id")
    root=TRACES/name/run_id
    check(not (root/"active").exists(),"study in progress")
    lock=verify(name)
    end="ended.json" if (root/"ended.json").is_file() else "halted.json"
    check((root/end).is_file(),"run has no end record")
    meter=load(root/"meter.json")
    check(meter["registration"]==lock["sha256"],"wrong protocol")
    cards=[]
    timing={}
    failures={}
    for slot in lock["slots"]:
        sid=slot["id"]
        path=root/sid
        if (path/"card.json").is_file():
            card=load(path/"card.json")
            check(load(path/"submission.json")==card["delivery"],"altered raw submission")
            check(load(path/"allocation.json")["subject"]==slot,"altered allocation")
            cards.append(card)
            timing[sid]=load(path/"timing.json")
        elif (path/"allocation.json").is_file():
            failure=path/"failure.json"
            failures[sid]=load(failure) if failure.exists() else dict(error="interrupted")
    observed={}
    extras=[]
    for reservation in meter["reservations"]:
        path=reservation["request"]
        check(re.fullmatch(r"[0-9a-f]{16}/(turn-\d\d|judge)/attempt-[12]",path),"invalid path")
        folder=root/path
        check(path not in observed,"duplicate reservation")
        record={}
        if (folder/"usage.json").exists():
            packet=load(folder/"input.json")
            call=load(folder/"usage.json")
            thread,usage,answer=interpret(load(folder/"events.json"))
            check((thread,usage,answer)==(call["thread_sha256"],call["usage"],call["answer_text"]),
                  "raw technical mismatch")
            check(call["prompt_sha256"]==digest(packet["prompt"]),"raw prompt mismatch")
            record=dict(thread=thread,usage=usage,prompt=call["prompt_sha256"],reply=digest(answer),
                        seconds=call["seconds"],packet=fingerprint(packet))
            if (folder/"technical.json").exists() or path.split("/")[0] in failures:
                extras.append(dict(request=path,call=call))
        if (folder/"technical.json").exists():
            record["technical"]=load(folder/"technical.json")
        observed[path]=record
    actual_paths={p.parent.relative_to(root).as_posix() for p in root.glob("*/*/attempt-*/input.json")}
    check(not actual_paths-set(observed),"unmetered input folder")
    primary=load(root/"primary.json") if (root/"primary.json").is_file() else None
    return dict(protocol=name,seal=lock["sha256"],meter=meter,end=load(root/end),status=end.split(".")[0],
                primary_decisions=primary,
                timing=timing,cards=cards,missing=failures,observed=observed,extras=extras)


def audit_registry(bundle,lock,spec):
    """Check a report without a checkout of either task or executing a single submission."""
    check(bundle["protocol"]==lock["protocol"]==spec["id"] and bundle["status"] in ("ended","halted"),
          "unknown study or status")
    check(bundle["seal"]==lock["sha256"]==bundle["meter"]["registration"],"mismatched registration")
    observed=bundle["observed"]
    reservations=bundle["meter"]["reservations"]
    check(len(reservations)==len(observed) and {r["request"] for r in reservations}==set(observed),"reservation mismatch")
    extras=sum(r["extra"] for r in reservations)
    check(len(reservations)-extras<=spec["max_normal_sessions"] and extras<=spec["max_extra_sessions"],"budget")
    slots={s["id"]:s for s in lock["slots"]}
    previous=set()
    for r in reservations:
        path=r["request"]
        check(type(r["extra"]) is bool and re.fullmatch(r"[0-9a-f]{16}/(turn-\d\d|judge)/attempt-[12]",path)
              and path.split("/")[0] in slots and path.endswith("2" if r["extra"] else "1"),"invalid path or retry")
        if r["extra"]:
            prior=path[:-1]+"1"
            check(prior in previous and "technical" in observed[prior],"retry without technical incident")
        previous.add(path)
    windows=bundle["meter"]["windows"]
    check((not reservations or windows and windows[0]["at"]==0) and all(x["windows"] and
        all(0<=w["used_percent"]<MODEL["max_quota_percent"] for w in x["windows"]) for x in windows),"quota check")
    indices=[x["at"] for x in windows]+[len(reservations)]
    check(all(0<=b-a<=spec["quota_check_every"] for a,b in zip(indices,indices[1:])),"quota cadence")
    threads=[r["thread"] for r in observed.values() if r.get("thread")]
    check(len(threads)==len(set(threads)),"thread reused")
    ids=set()
    accounted=set()
    for c in bundle["cards"]:
        sid=c["subject"]["id"]
        check(sid not in ids and slots[sid]==c["subject"],"unknown or repeated subject")
        ids.add(sid)
        limits=spec["tasks"][c["subject"]["task"]]
        check(limits==c["limits"] and 1<=len(c["steps"])<=limits["turns"],"changed limits")
        check(fingerprint({k:v for k,v in c.items() if k!="hash"})==c["hash"],"card tampering")
        parent=fingerprint([c["subject"],limits])
        used=0
        for index,row in enumerate(c["steps"],1):
            check(row["previous"]==parent and row["call"]["prompt_sha256"]==row["view"]["sha256"],"chain broken")
            view=row["view"]
            check(view["turn"]==index and 0<view["bytes"]<=view["limit"]==min(limits["bytes"],limits["total_bytes"]-used),
                  "per-turn request budget")
            used+=view["bytes"]
            parent=fingerprint(row)
        check(c["head"]==parent,"chain head")
        check(sum(row["view"]["bytes"] for row in c["steps"])<=limits["total_bytes"],"request budget")
        for tag,call in [(f"turn-{i:02}",s["call"]) for i,s in enumerate(c["steps"],1)]+[("judge",c["judge"])]:
            prefix=sid+"/"+tag+"/attempt-"
            path=prefix+("2" if prefix+"2" in observed else "1")
            proof=observed[path]
            u=call["usage"]
            check(call["native_tool_calls"]==0 and call["api_cost"] is None
                  and call["answer_bytes"]==len(call["answer_text"].encode())<=MODEL["max_completion_bytes"]
                  and 0<=call["seconds"]<=MODEL["max_seconds"]+5,"native tool or invalid recorded response")
            check(all(type(u[k]) is int and u[k]>=0 for k in ("input_tokens","output_tokens"))
                  and 0<u["input_tokens"]+u["output_tokens"]<=MODEL["window"] and all(
                  u[key] is None or 0<=u[key]<=u[base] for key,base in (
                  ("cached_input_tokens","input_tokens"),("reasoning_output_tokens","output_tokens"))),"invalid usage")
            check(proof["thread"]==call["thread_sha256"] and proof["reply"]==digest(call["answer_text"])
                  and proof["usage"]==call["usage"] and proof["prompt"]==call["prompt_sha256"] and
                  proof["seconds"]==call["seconds"],"response mismatch")
            accounted.add(path)
    check(not ids.intersection(bundle["missing"]) and set(bundle["missing"])<=set(slots) and
          set(bundle["timing"])==ids,"conflicting outcome")
    for item in bundle["extras"]:
        path=item["request"]
        check(path not in accounted and digest(item["call"]["answer_text"])==observed[path]["reply"],"invalid extra")
        accounted.add(path)
    check(accounted=={path for path,r in observed.items() if "thread" in r},"unaccounted measured session")
    if bundle["status"]=="ended" or bundle["primary_decisions"] is not None:
        expected=decisions(bundle["cards"],spec)
        recorded=bundle["primary_decisions"]
        if spec["id"]=="v1":
            check(recorded=={k:v["primary"] for k,v in expected.items()},"primary decision mismatch")
        elif spec["id"]=="v2":
            initial=decisions([c for c in bundle["cards"] if c["subject"]["phase"]=="primary"],spec)
            check(recorded==initial,"primary decision mismatch")
        else:
            check(recorded is None,"unexpected ranking for the capacity check")
    if bundle["status"]=="ended":
        extra=[sid for sid,s in slots.items() if s["phase"]=="retest" and
               expected.get(s["task"],{}).get("primary",{}).get("retest")]
        check(bundle["end"]["retests"]==extra and bundle["end"]["valid"]==len(ids),"unregistered retest")
        check(ids|set(bundle["missing"])=={sid for sid,s in slots.items() if s["phase"]=="primary"}|set(extra),
              "missing subjects")


def aggregate(bundle,rows,spec):
    measured=[r for r in bundle["observed"].values() if "thread" in r]
    end=datetime.fromisoformat(bundle["end"]["utc"])
    begin=datetime.fromisoformat(bundle["meter"]["started"])
    return dict(protocol=spec["id"],seal=bundle["seal"],registered=len(bundle["meter"]["reservations"]),
                status=bundle["status"],complete_cards=len(rows),missing=bundle["missing"],
                elapsed_seconds=(end-begin).total_seconds(),measured=cost(measured),
                unmeasured=len(bundle["observed"])-len(measured),
                primary=analyze_rows([r for r in rows if r["phase"]=="primary"]),
                retest=analyze_rows([r for r in rows if r["phase"]=="retest"]),combined=analyze_rows(rows),
                decisions=decisions(bundle["cards"],spec))


def rebuild(bundle,root=None):
    name=bundle["protocol"]
    lock=verify(name)
    spec=plan(name)
    audit_registry(bundle,lock,spec)
    slots={s["id"]:s for s in lock["slots"]}
    rows=[]
    for c in bundle["cards"]:
        sid=c["subject"]["id"]
        rt,prompts=replay(c,slots[sid],spec["tasks"][c["subject"]["task"]],root=root,name=name)
        packets=[(f"turn-{i:02}",prompt,rt.schema) for i,prompt in enumerate(prompts,1)]
        packets.append(("judge",*judge_request(rt.job)))
        for tag,prompt,schema in packets:
            prefix=f"{sid}/{tag}/attempt-"
            packet_hash=fingerprint(request_record(prompt,schema))
            for attempt in ("1","2"):
                observed=bundle["observed"].get(prefix+attempt,{})
                if "packet" in observed:
                    check(observed["packet"]==packet_hash,"system, flags, schema or prompt changed")
        if root is not None:
            check(load(root/sid/"sources.json")==rt.shelf.raw(),"source mismatch")
            for i,step in enumerate(c["steps"],1):
                check(step==load(root/sid/f"turn-{i:02}"/"result.json"),"raw step change")
        row=per_trial(c,bundle["timing"][sid])
        row["fields"]=field_observations(c,rt,prompts)
        rows.append(row)
    return rows,aggregate(bundle,rows,spec)


def score_table(rows):
    out=io.StringIO()
    fields="id task arm phase variant quality raw automatic blind late_errors completed qualified critical whole_tokens".split()
    tokens="count input_tokens cached_input_tokens output_tokens reasoning_output_tokens tokens peak_input peak_turn seconds".split()
    writer=csv.writer(out,lineterminator="\n")
    writer.writerow(fields+["actor_"+key for key in tokens]+["judge_"+key for key in tokens]+["wall_seconds"])
    for r in rows:
        writer.writerow([r[k] for k in fields]+[r[who][k] for who in ("worker","judge") for k in tokens]+[r["timing"]["seconds"]])
    return out.getvalue().encode()


def write_once(path,data):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        check(path.read_bytes()==data,"refusing to overwrite archived data: "+path.name)
    else:
        with path.open("xb") as f:
            f.write(data)


def safe(obj):
    # Model answers should never contain account material. Quarantine instead of silently redacting it.
    patterns=(r"[A-Za-z]:[\\/](Users|codexhome|Context-Diet)",r"(?i)bearer\s+[A-Za-z0-9._-]{20,}",
              r"\bsk-[A-Za-z0-9_-]{24,}",r"(?i)(access_token|refresh_token|id_token)\W{1,8}[A-Za-z0-9._-]{24,}")
    check(not any(re.search(pattern,encode(obj).replace("\\\\","\\")) for pattern in patterns),"quarantined archive")


def json_bytes(obj):
    return (json.dumps(obj,ensure_ascii=False,indent=2)+"\n").encode()


def report_directory(name,run_id="main"):
    """Publish only the registered main sample. Keep independent resamples under their own run."""
    check(name in ("v1","v2","limit") and re.fullmatch("[a-z0-9-]{1,36}",run_id),"invalid report id")
    return REPORTS/name if run_id=="main" else TRACES/name/run_id/"report"


def export(name,run_id):
    root=TRACES/name/run_id
    bundle=read_run(name,run_id)
    safe(bundle)
    rows,stats=rebuild(bundle,root)
    out=report_directory(name,run_id)
    content={"evidence.json.gz":compress(bundle),"trials.json":json_bytes(rows),
             "sessions.csv":table([row for card in bundle["cards"] for row in session_rows(card)]),
             "operations.csv":table([row for card in bundle["cards"] for row in transitions(card)]),
             "results.json":json_bytes(stats),"scores.csv":score_table(rows)}
    for k,v in content.items():
        write_once(out/k,v)
    write_once(out/"checksums.json",json_bytes({k:digest(v) for k,v in content.items()}))
    print("Exported",len(rows),"sealed cards,",stats["measured"]["count"],"measured CLI sessions")


def evidence(name,run_id="main"):
    lock=verify(name,snapshot=False)
    out=report_directory(name,run_id)
    expected=load(out/"checksums.json")
    check(set(expected)=={"evidence.json.gz","trials.json","results.json","scores.csv",
                          "operations.csv","sessions.csv"},"bad contents")
    for path,sha in expected.items():
        check(digest((out/path).read_bytes())==sha,"archive checksum "+path)
    bundle=read_blob(out/"evidence.json.gz")
    audit_registry(bundle,lock,plan(name))
    for filename,producer in (("sessions.csv",session_rows),("operations.csv",transitions)):
        check(table([row for c in bundle["cards"] for row in producer(c)])==(out/filename).read_bytes(),
              "trace table mismatch")
    return bundle


def verify_report(name,raw=None,run_id="main"):
    out=report_directory(name,run_id)
    bundle=evidence(name,run_id)
    if raw is not None:
        check(read_run(name,raw)==bundle,"raw evidence disagreement")
    rows,stats=rebuild(bundle,TRACES/name/raw if raw is not None else None)
    check(rows==load(out/"trials.json") and stats==load(out/"results.json"),"report recalculation mismatch")
    check(score_table(rows)==(out/"scores.csv").read_bytes(),"tabular mismatch")
    print("Replayed",len(rows),"cards,",sum(r["worker"]["count"] for r in rows),"worker prompts;",
          stats["measured"]["count"],"unique metered sessions,",stats["unmeasured"],"unmeasured")


def inspect(name,sid,turn,run_id="main"):
    bundle=evidence(name,run_id)
    matches=[c for c in bundle["cards"] if c["subject"]["id"]==sid]
    check(len(matches)==1,"choose a subject in scores.csv")
    c=matches[0]
    rt,prompts=replay(c,c["subject"],c["limits"],name=name)
    if turn=="judge":
        print(judge_request(rt.job)[0])
    elif turn=="store":
        print(json.dumps(rt.shelf.raw(),indent=2,ensure_ascii=False))
    elif turn=="delivery":
        print(json.dumps(c["delivery"],indent=2,ensure_ascii=False))
    elif turn=="card":
        print(json.dumps(c,indent=2,ensure_ascii=False))
    else:
        check(1<=int(turn)<=len(prompts),"unknown turn")
        print(prompts[int(turn)-1])
