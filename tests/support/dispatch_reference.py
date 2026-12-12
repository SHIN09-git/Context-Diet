"""Independent reconstruction from printed documents, not dispatch's internal event tuples."""
from __future__ import annotations

from functools import lru_cache
import re


def extract(store,wave):
    headline=store.current("wave"+str(wave)).text
    ids=re.findall(r"[A-H]\d{3}",headline)
    limits={k:int(n) for k,n in re.findall(r"([XY]) 额度 (\d+)",headline)}
    fee=int(re.search(r"附加费 (\d+)",headline)[1])
    entries={}
    for key in ids:
        printed=store.current("book/"+key[0]).text
        record=next(p for p in printed.split("\n\n") if p.startswith("单号 "+key+" "))
        d=re.fullmatch(r"单号 (\w+) 原始件数 (\d+)，单价 (\d+)，折让 (\d+)。原库位 (\w)，标志 (\w)，源签 (\w+)。"
                       r"\n装入 (\w) 袋，目的地 (\w)，袋签 (\w+)。\n前置更正 (.*)",record)
        assert d
        _,n,unit,rebate,loc,flag,seal,bag,dest,stub,raw=d.groups()
        rows=[s.split() for s in raw.split(" / ")]
        for w in range(1,wave+1):
            rows.extend(line.split()[1:] for line in store.current("delta"+str(w)).text.splitlines()
                        if line.startswith(key+" "))
        edits={int(i):(name,v) for i,name,v in rows}
        @lru_cache(maxsize=None)
        def active(i):
            return not any(op=="VOID" and int(arg)==i and active(serial) for serial,(op,arg) in edits.items())

        def latest(field,fallback):
            options=[(i,v) for i,(kind,v) in edits.items() if kind==field and active(i)]
            return max(options,default=(0,fallback))
        start,base=latest("SET",n)
        units=int(base)+sum(int(v) for i,(name,v) in edits.items() if i>start and name=="ADD" and active(i))
        used=sum(p["units"] for p in entries.values() if p["bag"]==bag and p["status"]=="pass")
        ok=units+used<=limits[bag] and latest("LOC",loc)[1]==dest
        status="pass" if ok else "check"
        if latest("FLAG",flag)[1]=="封" or units<=0:
            status="hold"
        amount=(units*int(unit)+fee-int(rebate)) if status=="pass" else 0
        entries[key]=dict(id=key,units=units,status=status,fee=amount,seal=latest("SEAL",seal)[1],
                          stub=latest("STUB",stub)[1],bag=bag)
    return {k:{f:x for f,x in row.items() if f!="bag"} for k,row in entries.items()}
