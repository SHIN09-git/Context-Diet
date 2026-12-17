"""Opt-in admission checks for model-selected exact quotes; no context policy."""
from __future__ import annotations

from copy import deepcopy
import json
import re

from .base import Invalid, array, check, digest, encode, field, fingerprint, shape, size
from .host import Host
from .provider import MODEL


PROOF=shape(ref={"type":"string","maxLength":72},scope=field("current","as_of"),
            quote={"type":"string","minLength":1,"maxLength":400})
PROOF["description"]="只引用本轮实际送达的同版原文；历史证据用 as_of，不冒充现版。"
TAG=re.compile(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,60}@[1-9]\d{0,8}\Z")


def _ranges(view,shelf,reads,refs):
    """Use exact delivery metadata, never the appearance of a string in the prompt."""
    seen={}
    for doc in view["pages"]:
        ref=doc["ref"]
        choices=[]
        if ref in refs and ref in shelf.pages and doc["mode"] in ("raw","read"):
            page=shelf.pages[ref]
            source=page.text.encode("utf8")
            choices.append((ref,(0,len(source)),doc["sha256"],doc["sha256"]))
        if "spans" in doc and doc["parent"] in refs:
            for span in doc["spans"]:
                choices.append((doc["parent"],span["byte_range"],doc["parent_sha256"],span["sha256"]))
        if doc["mode"]=="read":
            for read in reads:
                if (read["ok"] and read.get("ref")==ref and read.get("parent") in refs
                        and "byte_range" in read and doc["sha256"]==read["source"]):
                    choices.append((read["parent"],read["byte_range"],read["parent_sha256"],read["source"]))
        for parent,bounds,parent_hash,part_hash in choices:
            p=shelf.pages.get(parent)
            if p is None:
                continue
            # Every choice matches the exact original bytes and the recorded
            # page. Synthetic context, free summaries, and snippets grant no proof.
            src=p.text.encode("utf8")
            a,b=bounds
            if 0<=a<b<=len(src) and digest(src)==parent_hash and digest(src[a:b])==part_hash:
                value=seen.setdefault(parent,(src,set()))
                value[1].add((a,b))
    return seen


def verify_quotes(claims,view,shelf,reads):
    domains=_ranges(view,shelf,reads,{c['ref'] for c in claims}) if claims else {}
    receipts=[]
    for c in claims:
        ref=c["ref"]
        q=c["quote"]
        scope=c["scope"]
        record=dict(ref=ref,scope=scope,ok=False,reason=None)
        receipts.append(record)
        if not TAG.fullmatch(ref) or ".." in ref:
            record["reason"]="version-required"
            continue
        if not q.strip() or size(q)>1200:
            record["reason"]="invalid-quote"
            continue
        if ref not in domains:
            record["reason"]="source-not-delivered"
            continue
        original=shelf.pages[ref]
        current=shelf.latest[original.key]==ref
        if scope=="current" and not current:
            record["reason"]="obsolete-version"
            continue
        src,spans=domains[ref]
        needle=q.encode("utf8")
        hits=set()
        for a,b in spans:
            i=src.find(needle,a,b)
            while i!=-1 and len(hits)<2:
                hits.add(i)
                i=src.find(needle,i+1,b)
        if len(hits)!=1:
            record["reason"]="not-unique-visible-quote" if hits else "quote-not-delivered"
            continue
        start=next(iter(hits))
        record.update(ok=True,current=current,source_sha256=digest(src),
                      byte_range=[start,start+len(needle)],quote_sha256=digest(needle))
    return receipts


class ProofGate:
    """A Job adapter. Rules for which evidence is necessary belong to the Job."""
    def __init__(self,original):
        self.original=original
        self.verify=None
        self.trace=[]

    def __getattr__(self,key):
        # In particular release(), done, status and the original state/grade
        # remain owned by the real business workflow.
        return getattr(object.__getattribute__(self,'original'),key)

    def act(self,work,shelf,turn):
        self.trace=self.verify()
        rules=tuple(getattr(self.original,"proof_requirements",lambda w:())(work))
        check(all((type(x) is tuple and len(x)==2 and type(x[0]) is str and TAG.fullmatch(x[0])
                   and x[1] in ("current","as_of")) for x in rules),"invalid job evidence contract")
        good={(r["ref"],r["scope"]) for r in self.trace if r["ok"]}
        if any(not r["ok"] for r in self.trace):
            kinds=sorted({r["reason"] for r in self.trace if not r["ok"]})
            raise Invalid("本轮证据未核实："+"/".join(kinds)+"；请按需读原件并重试")
        if not set(rules)<=good:
            raise Invalid("缺少本业务声明的已送达同版证据；请按需补读")
        return self.original.act(work,shelf,turn)


class ProvenanceHost(Host):
    """Optional Host with a declared current/as-of proof contract.

    No default behaviour of Host or the archived PairGate source is edited.
    Use ProvenanceHost.restore for journals created in this mode.
    """
    def __init__(self,job,**options):
        super().__init__(job,**options)
        self.schema["properties"]["proofs"]=array(deepcopy(PROOF))
        self.schema["properties"]["proofs"]["maxItems"]=16
        self.schema["required"].append("proofs")
        self.subject["provenance"]=True
        self.parent=fingerprint([self.subject,self.limits])
        self.job=ProofGate(job)
        check(size(encode(self.schema))<=MODEL["max_schema_bytes"],"evidence contract exceeds limit")

    def accept(self,call):
        view=self.view
        previous=self.steps[-1]["memory"] if self.steps else []
        self.job.trace=[]
        # The ordinary Host validates the actual response before act() runs.
        # Selecting/restoring a source in this same reply cannot change view.
        self.job.verify=lambda:verify_quotes(json.loads(call["answer_text"])["proofs"],view,self.shelf,previous)
        try:
            row=super().accept(call)
        finally:
            self.job.verify=None
        row["proofs"]=deepcopy(self.job.trace)
        self.steps[-1]["proofs"]=deepcopy(self.job.trace)
        self.parent=fingerprint(self.steps[-1])
        return row
