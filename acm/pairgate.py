"""Offline, resumable paired-run control plane. This module never calls a model.

External integrations may return trusted usage records for an already reserved
ticket. They are responsible for authorization, service-side limits and fresh
no-tool sessions. A pending ticket is never automatically reissued.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import random
import re

from .base import DATA, ROOT, Fault, check, digest, encode, fingerprint, load, size
from .dispatch import Dispatch
from .host import Host
from .provider import MODEL, SYSTEM
from .revision_case import RevisionCase

PROFILES={
    "prior":{"arm":"E"},
    "exact":{"arm":"E","exact_spans":True},
    "paged":{"arm":"E","exact_spans":True,"paged_catalogue":True},
}
TASKS={"dispatch":Dispatch,"revision":RevisionCase}
SHA=re.compile(r"[a-f0-9]{64}")
SOURCE=(
    "acm/pairgate.py","acm/host.py","acm/base.py","acm/memory.py","acm/engine.py",
    "acm/passages.py","acm/spans.py","acm/catalogue.py","acm/dispatch.py",
    "acm/ledger.py","acm/provider.py","acm/study.py","acm/revision_case.py","diet/common.py",
    "experiments/acm/dispatch.json","experiments/acm/ledger.json",
    "experiments/acm/model.json",
)
PLAN_KEYS={"configuration","cases","profiles","seed","turns","prompt_bytes",
           "max_seconds","input_per_call","output_per_call","total_tokens","kind","task"}
CALL_KEYS={"prompt_sha256","thread_sha256","answer_text","answer_bytes","usage",
           "seconds","native_tool_calls","api_cost"}
USAGE_KEYS={"input_tokens","output_tokens","cached_input_tokens","reasoning_output_tokens"}
META_KEYS={"ticket","schema_sha256","system_sha256","configuration","usage_source","call"}
EVENT_KEYS={"previous","serial","kind","payload","sha256"}
FILES=re.compile(r"\d{6}\.json")


def module_signature():
    return {f:digest((ROOT/f).read_bytes()) for f in SOURCE}


def frozen_plan(spec):
    check(type(spec) is dict and spec.keys()==PLAN_KEYS,"unexpected plan fields")
    check(spec["kind"] in ("scripted","authorized-transport"),"invalid plan kind")
    check(type(spec["task"]) is str and spec["task"] in TASKS,"unknown task template")
    config=spec["configuration"]
    check(type(config) is dict and config.keys()=={"model","effort"} and
          all(type(v) is str and re.fullmatch(r"[-A-Za-z0-9_.:/]{1,100}",v) for v in config.values()),
          "declare exact model and effort")
    check((spec["kind"]=="scripted")== (config=={"model":"scripted-fixture","effort":"none"}),
          "scripted configuration must stay distinct from external configuration")
    cases=spec["cases"]
    arms=spec["profiles"]
    check(type(cases) is list and cases and len(cases)<=128 and
          all(type(x) is int and 1<=x<=2**32-1 for x in cases) and len(set(cases))==len(cases),"bad case seeds")
    check(type(arms) is list and 2<=len(arms)<=len(PROFILES) and
          all(type(x) is str and x in PROFILES for x in arms) and len(set(arms))==len(arms),"bad profile set")
    for k,lo,hi in (
        ("seed",0,2**32-1),("turns",1,256),("prompt_bytes",1000,MODEL["max_request_bytes"]),
        ("max_seconds",1,MODEL["max_seconds"]),("input_per_call",1,MODEL["window"]),
        ("output_per_call",1,MODEL["window"]),("total_tokens",1,10**10),
    ):
        check(type(spec[k]) is int and lo<=spec[k]<=hi,"invalid plan field: "+k)
    maximum=spec["input_per_call"]+spec["output_per_call"]
    check(maximum<=MODEL["window"],"per-call reservation exceeds registered window")
    # Never give the last arm less opportunity because an earlier arm spent the pot.
    calls=spec["turns"]*len(cases)*len(arms)
    check(calls*maximum<=spec["total_tokens"],"insufficient equal worst-case per-case allowance")
    rng=random.Random(spec["seed"])
    order=list(cases)
    rng.shuffle(order)
    slots=[]
    core_id=fingerprint(spec)
    for case in order:
        profiles=list(arms)
        rng.shuffle(profiles)
        for profile in profiles:
            slots.append(dict(variant=case,profile=profile,
                              slot=fingerprint([core_id,case,profile])[:20]))
    case_sha256={str(c):fingerprint(TASKS[spec["task"]](c).data) for c in cases}
    lock=dict(spec=spec,inputs=module_signature(),slots=slots,case_sha256=case_sha256,
              system_sha256=digest(SYSTEM))
    return {**lock,"sha256":fingerprint(lock)}


def _sync_parent(path):
    if os.name=="posix":
        fd=os.open(path.parent,os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def write_once(path, obj):
    # A partially written record is not a successful reservation. Reading it
    # halts rather than inferring that an external call was never made.
    with path.open("x",encoding="utf8",newline="\n") as f:
        f.write(encode(obj)+"\n")
        f.flush()
        os.fsync(f.fileno())
    _sync_parent(path)


def init(folder,spec):
    lock=frozen_plan(spec)
    folder=Path(folder)
    folder.mkdir(exist_ok=False)
    (folder/"events").mkdir()
    write_once(folder/"plan.json",lock)
    return lock["sha256"]


def make_host(spec,slot):
    return Host(TASKS[spec["task"]](slot["variant"]),turns=spec["turns"],byte_limit=spec["prompt_bytes"],
                **PROFILES[slot["profile"]])


class Run:
    """Read/replay a run and execute one mutation. Open again after a write.

    Stale concurrent snapshots cannot overwrite events. No metadata beyond
    the returned packet/ticket is for a provider or worker.
    """
    def __init__(self,folder):
        self.folder=Path(folder)
        self.lock=load(self.folder/"plan.json")
        check(self.lock==frozen_plan(self.lock["spec"]),"plan/source differs from frozen version")
        self.spec=self.lock["spec"]
        self.slots=self.lock["slots"]
        self.index=0
        self.host=None
        self.pending=None
        self.threads=set()
        self.settled_tokens=0
        self.reservations=0
        self.unobserved_tokens=0
        self.rows=[]
        self.previous=self.lock["sha256"]
        self.serial=0
        self._wrote=False
        for path in sorted((self.folder/"events").iterdir()):
            check(path.is_file() and not path.is_symlink() and FILES.fullmatch(path.name)
                  and path.name==f"{self.serial+1:06}.json","missing, unordered or unknown event")
            check(path.stat().st_size<=260000,"oversized event")
            self._apply(load(path))

    def _get(self):
        check(self.index<len(self.slots),"run exhausted")
        if self.host is None:
            self.host=make_host(self.spec,self.slots[self.index])
        return self.host

    def _finish_lane(self,status,reason=""):
        j=self.host.job
        grade=j.evaluate()
        exact=sum(sum(groups.values()) for groups in grade["groups"].values())
        possible=sum(len(groups) for groups in grade["groups"].values())
        views=self.host.steps
        self.rows.append(dict(**self.slots[self.index],status=status,reason=reason,
                              rounds=len(views),done=j.done,exact=exact,possible=possible,
                              business_points=grade["points"],violations=grade["violations"],
                              outcome=grade.get("outcome"),scenario=grade.get("scenario"),
                              pauses=sum(bool(x["view"]["overflow"]) for x in views),
                              input_tokens=sum(x["call"]["usage"]["input_tokens"] for x in views),
                              output_tokens=sum(x["call"]["usage"]["output_tokens"] for x in views),
                              actions=sum(len(x["memory"]) for x in views),
                              recovered=sum(sum(v["recovered"] for v in x["applied"]) for x in views),
                              source_hashes=dict((k,v["hash"]) for k,v in self.host.shelf.raw().items())))
        self.host=None
        self.pending=None
        self.index+=1

    def _ticket(self,packet):
        configuration=self.spec["configuration"]
        body=dict(ordinal=self.reservations+1, slot=self.slots[self.index]["slot"],turn=packet.turn,
                  prompt_sha256=packet.prompt_sha256, schema_sha256=fingerprint(packet.schema),
                  system_sha256=self.lock["system_sha256"],configuration=configuration,
                  max_input_tokens=self.spec["input_per_call"],max_output_tokens=self.spec["output_per_call"],
                  max_seconds=self.spec["max_seconds"],max_prompt_bytes=self.spec["prompt_bytes"])
        return {**body,"id":fingerprint([self.lock["sha256"],body])}

    def _run_request(self):
        check(self.pending is None,"one ticket is already pending; do not reissue")
        host=self._get()
        packet=host.request()
        ticket=self._ticket(packet)
        check(self.settled_tokens+ticket["max_input_tokens"]+ticket["max_output_tokens"]<=self.spec["total_tokens"],
              "not enough reserved budget")
        return packet,ticket

    def _check_receipt(self,receipt):
        check(type(receipt) is dict and receipt.keys()==META_KEYS,"malformed transport receipt")
        p=self.pending
        check(p is not None,"no outstanding ticket")
        for name in ("schema_sha256","system_sha256","configuration"):
            check(receipt[name]==p[name],"transport changed "+name)
        check(receipt["ticket"]==p["id"],"receipt belongs to a different ticket")
        expected="scripted" if self.spec["kind"]=="scripted" else "provider-metered"
        check(receipt["usage_source"]==expected,"usage provenance does not match plan kind")
        c=receipt["call"]
        check(type(c) is dict and c.keys()==CALL_KEYS and c["prompt_sha256"]==p["prompt_sha256"],
              "record does not bind the prompt")
        check(type(c["thread_sha256"]) is str and SHA.fullmatch(c["thread_sha256"]) and
              c["thread_sha256"] not in self.threads,"session reused or invalid")
        check(type(c["native_tool_calls"]) is int and c["native_tool_calls"]==0 and c["api_cost"] is None,
              "transport cannot execute tools or use untrusted cost")
        check(type(c["answer_text"]) is str and type(c["answer_bytes"]) is int and
              c["answer_bytes"]==size(c["answer_text"])<=MODEL["max_completion_bytes"],"answer byte mismatch")
        check(type(c["seconds"]) in (int,float) and 0<=c["seconds"]<=p["max_seconds"],"call exceeded time ceiling")
        u=c["usage"]
        check(type(u) is dict and u.keys()==USAGE_KEYS,"incomplete provider usage")
        a,b=u["input_tokens"],u["output_tokens"]
        check(type(a) is int and type(b) is int and 0<a<=p["max_input_tokens"] and
              0<=b<=p["max_output_tokens"],"reported usage exceeds the reservation")
        for key,high in (("cached_input_tokens",a),("reasoning_output_tokens",b)):
            n=u[key]
            check(n is None or type(n) is int and 0<=n<=high,"invalid reported token subset")
        return c,a+b

    def _apply(self,event):
        check(type(event) is dict and event.keys()==EVENT_KEYS and event["previous"]==self.previous
              and event["serial"]==self.serial+1 and
              event["sha256"]==fingerprint({k:v for k,v in event.items() if k!="sha256"}),"damaged event chain")
        kind=event["kind"]
        data=event["payload"]
        if kind=="reserve":
            _,ticket=self._run_request()
            check(ticket==data,"reserved packet does not replay")
            self.pending=ticket
            self.reservations+=1
        elif kind=="accept":
            c,spent=self._check_receipt(data["receipt"])
            row=self._get().accept(c)
            check(data["step_sha256"]==fingerprint(row),"receipt changed the outcome")
            self.threads.add(c["thread_sha256"])
            self.settled_tokens+=spent
            self.pending=None
            if self.host.finished:
                self._finish_lane("completed" if self.host.job.done else "turn-limit")
        elif kind=="abandon":
            p=self.pending
            check(p is not None and data["ticket"]==p["id"] and data["reason"] in ("provider-unconfirmed","meter-invalid"),
                  "unresolved reservation does not match")
            hold=p["max_input_tokens"]+p["max_output_tokens"]
            self.settled_tokens+=hold
            self.unobserved_tokens+=hold
            self._finish_lane("unobserved",data["reason"])
        elif kind=="envelope-fault":
            check(self.pending is None and self.index<len(self.slots) and data==self.slots[self.index],
                  "envelope fault does not match slot")
            try:
                self._run_request()
            except Fault as ex:
                check(str(ex)=="mandatory envelope exceeds registered capacity","unexpected envelope failure")
            else:
                check(False,"recorded envelope failure cannot be replayed")
            self._finish_lane("envelope-fault","mandatory envelope exceeds registered capacity")
        else:
            check(False,"unknown event type")
        self.serial+=1
        self.previous=event["sha256"]

    def _append(self,kind,data):
        event=dict(previous=self.previous,serial=self.serial+1,kind=kind,payload=data)
        event["sha256"]=fingerprint(event)
        write_once(self.folder/"events"/f"{event['serial']:06}.json",event)
        self._wrote=True
        return event["sha256"]

    def reserve(self):
        """Return a one-use packet only after an exclusive durable reservation."""
        check(not self._wrote,"open a fresh Run snapshot after a write")
        try:
            packet,ticket=self._run_request()
        except Fault as ex:
            if str(ex)!="mandatory envelope exceeds registered capacity":
                raise
            self._append("envelope-fault",self.slots[self.index])
            return None
        self._append("reserve",ticket)
        return dict(ticket=ticket,prompt=packet.prompt,schema=packet.schema,system=SYSTEM)

    def accept(self,receipt):
        check(not self._wrote,"open a fresh Run snapshot after a write")
        c,_=self._check_receipt(receipt)
        row=self._get().accept(c)
        return self._append("accept",dict(receipt=receipt,step_sha256=fingerprint(row)))

    def abandon(self,ticket,reason):
        check(not self._wrote,"open a fresh Run snapshot after a write")
        check(self.pending is not None and ticket==self.pending["id"],"wrong outstanding ticket")
        check(reason in ("provider-unconfirmed","meter-invalid"),"unknown stop reason")
        return self._append("abandon",dict(ticket=ticket,reason=reason))

    def report(self):
        completed=[{k:v for k,v in row.items() if k!="source_hashes"} for row in self.rows]
        current=self.slots[self.index] if self.index<len(self.slots) else None
        pairs={case:{r["profile"]:r for r in completed if r["variant"]==case}
               for case in self.spec["cases"]}
        for x in pairs.values():
            # A missing/terminal trial stays in the report; no survivor-only average.
            x["paired"] = all(k in x for k in self.spec["profiles"])
        return dict(plan=self.lock["sha256"],kind=self.spec["kind"],configuration=self.spec["configuration"],
                    task=self.spec["task"],
                    planned_slots=len(self.slots),reservation_count=self.reservations,
                    settled_token_debit=self.settled_tokens,unobserved_reserved_tokens=self.unobserved_tokens,
                    pending_ticket=self.pending,current_slot=current,closed=current is None,by_case=pairs)


def main(argv=None):
    cli=argparse.ArgumentParser(description=__doc__)
    sub=cli.add_subparsers(dest="cmd",required=True)
    add=lambda n:sub.add_parser(n)
    for command in ("init","reserve","accept","abandon","report"):
        p=add(command)
        p.add_argument("run",type=Path)
        if command=="init":
            p.add_argument("spec",type=Path,nargs="?",default=DATA/"pairgate-sandbox.json")
        elif command=="accept":
            p.add_argument("receipt",type=Path)
        elif command=="abandon":
            p.add_argument("ticket")
            p.add_argument("reason",choices=("provider-unconfirmed","meter-invalid"))
    opts=cli.parse_args(argv)
    if opts.cmd=="init":
        result=dict(plan=init(opts.run,load(opts.spec)))
    else:
        run=Run(opts.run)
        if opts.cmd=="reserve":
            result=run.reserve()
        elif opts.cmd=="accept":
            check(opts.receipt.stat().st_size<=160000,"oversized transport receipt")
            result=dict(event=run.accept(load(opts.receipt)))
        elif opts.cmd=="abandon":
            result=dict(event=run.abandon(opts.ticket,opts.reason))
        else:
            result=run.report()
    print(json.dumps(result,ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
