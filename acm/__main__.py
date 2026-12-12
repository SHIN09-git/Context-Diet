"""Offline by default. The run subcommand consumes the current subscription."""
import argparse
import re
from .base import TRACES, load
from .provider import quota, version
from .protocols import verify, freeze, run as study


def main():
    parser=argparse.ArgumentParser(prog="python -m acm")
    sub=parser.add_subparsers(dest="command",required=True)
    sub.add_parser("demo",help="Replay an actual archived lookup without a model or JavaScript runtime")
    for action in ("freeze","check","run","status","archive","replay","inspect","quota","audit"):
        arg=sub.add_parser(action)
        if action!="quota":
            arg.add_argument("--protocol",choices=("v1","v2","limit"),default="v1")
        if action in ("run","status","archive"):
            arg.add_argument("--id",required=True)
        elif action in ("replay","audit","inspect"):
            arg.add_argument("--id",default="main",help="Archived run to verify or inspect")
        if action=="run":
            arg.add_argument("--subscription",required=True,action="store_true",help="Use logged-in subscription")
        if action=="inspect":
            arg.add_argument("subject")
            arg.add_argument("turn")
        if action=="replay":
            arg.add_argument("--raw",metavar="RUN_ID")
    a=parser.parse_args()
    for key in ("id","raw"):
        value=getattr(a,key,None)
        if value is not None and not re.fullmatch("[a-z0-9-]{1,36}",value):
            parser.error("run identifiers must use 1–36 lowercase letters, digits or hyphens")
    if a.command=="demo":
        from .demo import run
        run()
    elif a.command=="quota":
        print(version(),quota())
    elif a.command=="audit":
        from .portable import audit
        audit(a.protocol,a.id)
    elif a.command=="freeze":
        print(freeze(a.protocol))
    elif a.command=="check":
        print(verify(a.protocol)["sha256"])
    elif a.command=="run":
        study(a.protocol,a.id)
    elif a.command=="status":
        root=TRACES/a.protocol/a.id
        if not (root/"meter.json").is_file():
            if (root/"eligibility.json").is_file():
                print("Eligibility",load(root/"eligibility.json"))
                return
            parser.error("no recorded reservations for that run")
        meter=load(root/"meter.json")
        state=next((k for k in ("ended","halted") if (root/(k+".json")).exists()),"active" if (root/"active").exists() else "open")
        print(a.protocol,a.id,state)
        print("Attempts",len(meter["reservations"]),"last quota",meter["windows"][-1])
        for pattern in ("*/card.json","*/failure.json","*/turn-*/result.json","*/judge/attempt-*/usage.json"):
            print(pattern,len(list(root.glob(pattern))))
    else:
        from .archive import export,verify_report,inspect
        if a.command=="archive":
            export(a.protocol,a.id)
        elif a.command=="replay":
            verify_report(a.protocol,a.raw,a.id)
        elif a.command=="inspect":
            inspect(a.protocol,a.subject,a.turn,a.id)


if __name__=="__main__":
    main()
