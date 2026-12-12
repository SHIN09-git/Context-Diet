"""Post-registration compatibility diagnostic. Never imported by the grader.

For conventional records compare Python's independent CSV reference with actual upstream d3.
Malformed, liberal-mode CSV can have more than one plausible interpretation.
"""
from __future__ import annotations

import json
from .base import node,encode
from .code import SRC,case,edit,hidden_cases,oracle,public_cases

# Exercise the original parser on whole input. Only rows and callbacks are compared.
ORIGINAL={**SRC,"src/index.js":"""
import original from "./dsv.js";
export {default as autoType} from "./autoType.js";
export function dsvFormat(delimiter) {
 const p=original(delimiter);
 return {parseChunks:(chunks,f)=>p.parse(Array.from(chunks).join(""),f),
         parseRowsChunks:(chunks,f)=>p.parseRows(Array.from(chunks).join(""),f)};
}
const c=dsvFormat(","),t=dsvFormat("\\t");
export const csvParseChunks=c.parseChunks,csvParseRowsChunks=c.parseRowsChunks;
export const tsvParseChunks=t.parseChunks,tsvParseRowsChunks=t.parseRowsChunks;
"""}


def execute(files,cases):
    data=node("d3",dict(files=files,cases={"records":cases},regression=False))
    values=data.get("batches",{}).get("records")
    if not isinstance(values,list):
        return [{"error":data.get("error","execution failed")} for _ in cases]
    def conventional(v):
        if v.get("error") or v.get("thrown"):
            return {"error":v.get("error") or v.get("thrown")}
        return {k:v[k] for k in ("rows","called")}
    return [conventional(v) for v in values]


def compatible(c):
    return (not c.get("syntax") and not c.get("fault") and not c.get("take") and c["map"]!="throw"
            and not c["options"].get("comments") and not c["options"].get("stripBOM"))


def audit_cases(named):
    mismatches=[]
    for begin in range(0,len(named),35):
        section=named[begin:begin+35]
        seen=execute(ORIGINAL,[v for _,v in section])
        for (identifier,c),actual in zip(section,seen,strict=True):
            expected={k:v for k,v in oracle(c).items() if k in ("rows","called")}
            if encode(expected)!=encode(actual):
                mismatches.append(dict(case=identifier,original=actual,python=expected))
    return dict(checked=len(named),mismatches=mismatches)


def inspect_samples(cards):
    groups={}
    for seed in sorted({1202+c["subject"]["variant"] for c in cards if c["subject"]["task"]=="code"}):
        groups[str(seed)]=audit_cases([(k+"/"+str(i),c) for k,g in hidden_cases(seed).items()
                                       for i,c in enumerate(g) if compatible(c)])
    public=audit_cases([(k+"/"+str(i),c) for k,g in public_cases(7).items() for i,c in enumerate(g) if compatible(c)])
    pieces=[]
    files={}
    observed={}
    for c in cards:
        if c["subject"]["task"]!="code":
            continue
        sid=c["subject"]["id"]
        current=SRC.copy()
        for step in c["steps"]:
            w=json.loads(step["call"]["answer_text"])["work"]
            if any(a["op"]=="patch" for a in step["actions"]):
                current=edit(current,w["edits"])
            tests=[a["results"]["examples"] for a in step["actions"] if a["op"]=="test" and "examples" in a["results"]]
            if not tests:
                continue
            for i,v in enumerate(w["probes"]):
                key=sid+"/"+str(step["view"]["turn"])+"/"+str(i)
                sep=v["delimiter"]
                sample=case(v["chunks"],objects=v["objects"],sep=sep,custom=sep not in (",","\t"))
                pieces.append((key,sample))
                files[key]=current
                observed[key]=dict(reported_failure=i in tests[0]["failed"],
                                   returned_detail=bool(tests[0]["first"] and tests[0]["first"][0][0]==i),
                                   subsequent_call=step["view"]["turn"]<len(c["steps"]))
    examples=audit_cases(pieces)
    material=dict(pieces)
    for item in examples["mismatches"]:
        k=item["case"]
        proposed=execute(files[k],[material[k]])[0]
        item.update(observed[k],input=material[k],candidate=proposed,
                    agrees_with_upstream=encode(proposed)==encode(item["original"]),
                    agrees_with_python=encode(proposed)==encode(item["python"]))
    return dict(public=public,hidden_subsets=groups,user_examples=examples)


