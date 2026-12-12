"""Offline by default. The run subcommand consumes the current subscription."""
import argparse
from .base import *
from .provider import quota, version
from .registry import verify, freeze
from .study import study


def main():
    parser=argparse.ArgumentParser(prog="python -m acm")
    sub=parser.add_subparsers(dest="command",required=True)
    for action in ("freeze","check","run","status","archive","replay","inspect","quota","audit"):
        arg=sub.add_parser(action)
        if action!="quota":
            arg.add_argument("--protocol",default="v1")
        if action in ("run","status","archive"):
            arg.add_argument("--id",required=True)
        if action=="run":
            arg.add_argument("--subscription",required=True,action="store_true",help="Use logged-in subscription")
        if action=="inspect":
            arg.add_argument("subject")
            arg.add_argument("turn")
        if action=="replay":
            arg.add_argument("--raw",metavar="RUN_ID")
    a=parser.parse_args()
    if a.command=="quota":
        print(version(),quota())
    elif a.command=="audit":
        from .portable import audit
        audit(a.protocol)
    elif a.command=="freeze":
        print(freeze(a.protocol))
    elif a.command=="check":
        print(verify(a.protocol)["sha256"])
    elif a.command=="run":
        study(a.protocol,a.id)
    elif a.command=="status":
        root=TRACES/a.protocol/a.id
        meter=load(root/"meter.json")
        print("Attempts",len(meter["reservations"]),"last quota",meter["windows"][-1])
        for pattern in ("*/card.json","*/failure.json","*/turn-*/result.json","*/judge/attempt-*/usage.json"):
            print(pattern,len(list(root.glob(pattern))))
    else:
        from .archive import export,verify_report,inspect
        if a.command=="archive":
            export(a.protocol,a.id)
        elif a.command=="replay":
            verify_report(a.protocol,a.raw)
        elif a.command=="inspect":
            inspect(a.protocol,a.subject,a.turn)


if __name__=="__main__":
    main()
