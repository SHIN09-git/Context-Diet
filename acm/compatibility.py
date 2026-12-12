"""A held-out compatibility audit using upstream's own liberal-mode behavior.

This file is downstream of the graded trial. It never rewrites score cards.
"""
from __future__ import annotations

import random
import re
from pathlib import Path

from .archive import evidence, json_bytes, write_once
from .base import DATA, REPORTS, check, digest, encode, fingerprint, load, node
from .code import SRC, case, length
from .probe_audit import ORIGINAL, execute, inspect_samples


def direct(files,cases):
    # The caller supplies data only. Both reference and submission stay in the existing Wasm sandboxes.
    result=node("d3",dict(files=files,cases=cases,regression=False))
    return result.get("batches",{})


def chunks(value,rng):
    start=0
    parts=[""]
    while start<len(value):
        step=rng.randrange(1,4)
        parts.extend((value[start:start+step],""))
        start+=step
    return parts


def literal_csv(fields,sep):
    # Explicit quoting avoids ambiguity between a truly empty file and one empty record.
    return sep.join('"'+value.replace('"','""')+'"' for value in fields)


def fixtures():
    rng=random.Random(20261212)
    plain=[]
    malformed=[]
    auto=[]
    locations=[]
    syntax=[]
    for i in range(64):
        sep=(",","\t",";","|","，","¦",":","~")[i%8]
        custom=sep not in (",","\t")
        sepkw=dict(sep=sep,custom=custom)
        opt=("\r\n","\r","\n")[i%3]
        cols=["n","city","π","title"] if i%4 else ["d","b","c","d"]
        records=[["A"+str(i),rng.choice(("💼","夜航","d"+sep+"e","''")),
                 rng.choice(("\r","\n","\r\n","x\ry\nz","\"\"","  34 ")),rng.choice(("#","a","",sep))]
                 for _ in range(3)]
        raw=opt.join([sep.join(cols)]+[literal_csv(r,sep) for r in records])
        plain.append(case(chunks(raw+(opt if i%2 else ""),rng),objects=(i//2)%2==0,
                               mode="filter" if i%3==1 else "pass",**sepkw))
        if i<32:
            vals=["n","bool","z","date"]
            raw=sep.join(vals)+opt+literal_csv([rng.choice(["01","0"," 1 ","-2.0","1e4"]),
                            rng.choice(["true","false","x"," TRUE "]),"","2019-01-23"],sep)+opt
            auto.append(case(chunks(raw,rng),objects=True,mode="typed",**sepkw))
        if i<36:
            end=("\r\n","\n","\r","")[i%4]
            for label,frag in [("incomplete",'"loose""field'+end),("suffix",'"end" x'+sep+"tail"+end)]:
                probe="row"+opt+frag
                malformed.append((label,case(chunks(probe,rng),**sepkw)))
        text="\ufeff"+'#line "ignored'+opt
        fields=[["#kept",'"',sep],["z","A\r\nB","🕯"],["x\n\r#text","文",""],[" ","","#"]]
        expected=[]
        for index,row in enumerate(fields):
            s=literal_csv(row,sep)
            expected.append([length(text),length(text)+length(s),1+len(re.findall("\r\n|\r|\n",text))])
            text+=s+opt
            if index==0:
                text+='#skip"'+opt
        params=dict(stripBOM=True,comments=True,strict=True)
        locations.append((case(chunks(text,rng),options=params,**sepkw),dict(rows=fields,metadata=expected)))
        rejected=[('x"y',1),('"a" ',3),('"\r\n\U0001f3ad',5),('""x',2)][i%4]
        prefix=text+(sep if i%2 else "")
        frag,offset=rejected
        physical_line=1+len(re.findall("\r\n|\r|\n",prefix+frag[:offset]))
        syntax.append((case(chunks(prefix+frag,rng),options=params,**sepkw),
                       dict(offset=length(prefix)+offset,line=physical_line,rows=fields)))
    return dict(plain=plain,typed=auto,
                incomplete=[v for k,v in malformed if k=="incomplete"],suffix=[v for k,v in malformed if k=="suffix"],
                positions=locations,strict=syntax)


def batches():
    return {k:[pair[0] for pair in cases] if k in ("strict","positions") else cases
            for k,cases in fixtures().items()}


def expected():
    fresh=fixtures()
    upstream=direct(ORIGINAL,{k:v for k,v in fresh.items() if k not in ("strict","positions")})
    out={}
    for key,rows in upstream.items():
        check(isinstance(rows,list) and len(rows)==len(fresh[key]),"bad reference set")
        check(all("error" not in row and not row.get("thrown") for row in rows),"unusable legacy data")
        out[key]=[dict(rows=r["rows"],called=r["called"]) for r in rows]
    for key in ("positions","strict"):
        out[key]=[value for _,value in fresh[key]]
    return out


def compare(files,targets):
    received=direct(files,batches())
    report={}
    for key,answers in targets.items():
        records=received.get(key,[])
        failed=[]
        for i,want in enumerate(answers):
            raw=records[i] if isinstance(records,list) and len(records)>i else {}
            if key=="strict":
                thrown=raw.get("thrown") or {}
                got=dict(offset=thrown.get("offset"),line=thrown.get("line"),rows=raw.get("rows"))
                equal=thrown.get("kind")=="SyntaxError" and got==want
            else:
                got={k:raw.get(k) for k in want}
                equal=not raw.get("thrown") and encode(got)==encode(want)
            if not equal:
                failed.append(i)
        report[key]=dict(n=len(answers),passed=len(answers)-len(failed),failed=failed)
    return report


def compatible_probes(files,custom):
    """Forward-facing helper for user examples after v1. This is not loaded by v1."""
    check(len(custom)<=3,"up to three examples")
    check(all(not c.get("options") and c["map"]=="pass" and "take" not in c and "fault" not in c
              for c in custom),"legacy probe restrictions")
    actual=execute(files,custom)
    upstream=execute(ORIGINAL,custom)
    return [dict(ok=encode(a)==encode(b),original=b,observed=a) for a,b in zip(actual,upstream,strict=True)]


def registration():
    return dict(protocol="d3-diagnostic-v1",scope="Post-hoc, no changes to registered outcomes or prompts. "
                "Apply every case to every completed or incomplete d3 delivery with a score card. "
                "The liberal malformed suffix is informational only. No model calls or score changes.",
                scripts={p.name:digest(p.read_bytes()) for p in [Path(__file__),Path(__file__).with_name("probe_audit.py")]},
                fixture_hash=fingerprint(fixtures()),reference_hash=fingerprint(expected()),
                counts={k:len(g) for k,g in fixtures().items()})


def audit(cards):
    data=load(DATA/"d3-diagnostic.lock.json")
    check(data["protocol"]==registration(),"diagnostics have changed")
    targets=expected()
    check(set(targets)==set(fixtures()),"missing targets")
    return dict(probe_scope=inspect_samples(cards),results=[
        dict(subject=c["subject"],probes=compare({**SRC,**c["delivery"]},targets))
        for c in cards if c["subject"]["task"]=="code"])


def run():
    result=audit(evidence("v1")["cards"])
    write_once(REPORTS/"v1"/"d3-diagnostic.json",json_bytes(result))
    print("Diagnosed",len(result["results"]),"engineering submissions")


if __name__=="__main__":
    run()
