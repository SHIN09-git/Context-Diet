"""Predeclared decision logic. Repetitions added later never reselect the comparator."""
from statistics import median, stdev
from .base import ARMS, TASKS, check
from .provider import charge


def total(card):
    return sum(charge(s["call"]) for s in card["steps"])


def group(cards,task,arm):
    return sorted([c for c in cards if c["subject"]["task"]==task and c["subject"]["arm"]==arm],
                  key=lambda c:c["subject"]["variant"])


def summarize(rows):
    scores=[c["grade"]["quality"] for c in rows]
    return dict(n=len(rows),qualified=sum(c["grade"]["qualified"] for c in rows),
                completed=sum(c["grade"]["completed"] for c in rows),
                critical=sum(bool(c["grade"]["violations"]) for c in rows),median=median(scores),
                sd=stdev(scores) if len(rows)>1 else 0,worker=sum(map(total,rows)),
                judge=sum(charge(c["judge"]) for c in rows))


def decide(cards,task,comparator=None,arms=ARMS):
    sets={a:group(cards,task,a) for a in arms}
    variants=[[c["subject"]["variant"] for c in items] for items in sets.values()]
    check(all(v==variants[0] and len(set(v))==len(v) and v for v in variants),"unpaired sample")
    groups={a:summarize(g) for a,g in sets.items()}
    def ranking(a):
        g=groups[a]
        return (-g["qualified"],g["critical"],-g["median"],g["worker"],a)
    best=comparator or min((a for a in arms if a!="D"),key=ranking)
    ref,d=groups[best],groups["D"]
    gap=d["median"]-ref["median"]
    ratio=d["worker"]/ref["worker"]
    reasons=[]
    if any(g["critical"] for g in groups.values()):
        reasons.append("veto")
    if any(g["completed"]<g["n"] for g in groups.values()):
        reasons.append("incomplete")
    if any(g["sd"]>=5 for g in groups.values()):
        reasons.append("sd")
    if abs(gap)<=3:
        reasons.append("quality")
    if .76<=ratio<=.84:
        reasons.append("usage")
    return dict(groups=groups,best=best,gap=gap,ratio=ratio,retest=reasons,
                target=bool(gap>=-2 and ratio<=.8 and not d["critical"] and d["qualified"]>=ref["qualified"]))
