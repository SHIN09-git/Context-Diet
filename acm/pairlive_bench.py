"""Compare hot state against the frozen cold gate on the same replayable calls."""
from __future__ import annotations

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time

from .base import check, digest, encode, size
from .dispatch import build, truth
from .pairgate import Run, init
from .pairlive import LiveRun


class Count:
    replayed=0

    def _apply(self,event):
        self.replayed+=1
        super()._apply(event)


class CountedRun(Count,Run):
    pass


class CountedLive(Count,LiveRun):
    pass


def make_plan(turns):
    return dict(kind="scripted",task="dispatch",configuration={"model":"scripted-fixture","effort":"none"},
                cases=[7709],profiles=["exact","paged"],seed=20261217,turns=turns,
                prompt_bytes=64000,max_seconds=120,input_per_call=6000,output_per_call=500,
                total_tokens=2*turns*6500)


def respond(packet,turn,rounds):
    t=packet["ticket"]
    schema=packet["schema"]
    work=dict(wave=0,rows=[],note="",finish=False)
    if turn>=rounds-3:
        wave=turn-(rounds-4)
        work=dict(wave=wave,rows=list(truth(build(7709),wave).values()),
                  note="使用固定脚本重建业务答案，仅对照运行时；未调用模型。",finish=wave==4)
    actions=[]
    enum=schema["properties"]["memory"]["items"]["properties"]["op"]["enum"]
    if turn==1 and "catalog" in enum:
        actions.append(dict(op="catalog",key="book/",text='{"limit":3}'))
    if turn==2:
        actions.append(dict(op="read",key="book/A@1#p",text="单号 A001 "))
    raw=encode(dict(memory=actions,memo="",work=work))
    return dict(ticket=t["id"],schema_sha256=t["schema_sha256"],system_sha256=t["system_sha256"],
                configuration=t["configuration"],usage_source="scripted",
                call=dict(prompt_sha256=t["prompt_sha256"],thread_sha256=digest("offline/"+t["id"]),
                          answer_text=raw,answer_bytes=size(raw),api_cost=None,native_tool_calls=0,
                          seconds=.05,usage=dict(input_tokens=170,output_tokens=25,
                                                cached_input_tokens=0,reasoning_output_tokens=0)))


def run_case(folder,rounds,hot,restart=True):
    init(folder,make_plan(rounds))
    counts=0
    packets=[]
    started=perf_counter()
    cpu=process_time()
    fresh=CountedLive(folder) if hot else None
    for k in range(2*rounds):
        t=k%rounds+1
        controller=fresh if hot else CountedRun(folder)
        if not hot:
            counts+=controller.replayed
        packet=controller.reserve()
        check(packet and packet["ticket"]["turn"]==t,"unexpected paired packet")
        packets.append(digest(encode(packet)))
        if hot and restart and k==rounds//2:
            # Force one crash/reopen while the exact same ticket is pending.
            old=fresh.report()["pending_ticket"]
            fresh=CountedLive(folder)
            counts+=fresh.replayed
            check(fresh.report()["pending_ticket"]==old,"crash changed the pending ticket")
        controller=fresh if hot else CountedRun(folder)
        if not hot:
            counts+=controller.replayed
        controller.accept(respond(packet,t,rounds))
    cpu=process_time()-cpu
    wall=perf_counter()-started
    details=Run(folder).report()
    check(details["closed"] and details["reservation_count"]==2*rounds,"incomplete trace")
    check(all(details["by_case"][7709][p]["exact"]==100 for p in ("exact","paged")),"quality changed")
    events=sorted((folder/"events").glob("*.json"))
    signatures=[digest(p.read_bytes()) for p in events]
    return dict(cpu=cpu,wall=wall,replayed=counts,packets=packets,events=signatures,report=details)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("turns",type=int,nargs="*",default=[12,24,40])
    p.add_argument("--out",type=Path)
    args=p.parse_args(argv)
    results=[]
    with TemporaryDirectory() as t:
        for i,n in enumerate(args.turns):
            check(8<=n<=120,"benchmark supports 8-120 turns per arm")
            folders=[Path(t)/f"run-{i}-{m}" for m in ("cold","hot")]
            old,new=[run_case(x,n,m) for x,m in zip(folders,(False,True),strict=True)]
            check(all(old[k]==new[k] for k in ("packets","events","report")),"hot run differs")
            row=dict(turns_per_arm=n,calls=2*n,exact=200,
                     left=dict(cpu=old["cpu"],wall=old["wall"],replayed=old["replayed"]),
                     right=dict(cpu=new["cpu"],wall=new["wall"],replayed=new["replayed"]),
                     event_manifest=digest(encode(old["events"])),packet_manifest=digest(encode(old["packets"])),
                     fixture_tokens=old["report"]["settled_token_debit"],
                     report_sha256=digest(encode(old["report"])))
            results.append(row)
            print(encode(row),flush=True)
    if args.out:
        with args.out.open("x",encoding="utf8",newline="\n") as f:
            f.write(encode(dict(kind="offline fixture",provider_calls=0,results=results))+"\n")


if __name__=="__main__":
    main()
