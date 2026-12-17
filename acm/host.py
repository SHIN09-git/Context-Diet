"""Reusable host API for new tasks. Frozen trials never import this module.

A host owns one Job. Each provider boundary gets a fresh Request packet. The host accepts
only a metered reply bound to that packet and produces a receipt containing the state hashes.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import json

from .base import Job, check, encode, fingerprint, shape, array, size, digest
from .code import Code, case
from .catalogue import CatalogueMixin, catalogue_schema, catalogue_effect
from .compatibility import compatible_probes
from .engine import Runtime
from .ledger import Ledger
from .memory import ACTION, READS
from .passages import DirectoryReader, Reader
from .spans import SpanReader, action_schema, retained_effect
from .novel import Novel
from .provider import MODEL
from .study import assert_call


# assert_call checks the strict types, object fields and string enums used in
# the original trials. The public host also advertises these scalar/array limits.
_BOUNDS = {"integer": ("minimum", "maximum"), "array": ("minItems", "maxItems"),
           "string": ("minLength", "maxLength")}


def _check_schema(node):
    """Reject unsupported constraints before spending a model call."""
    kind=node.get("type")
    keys={"object":{"properties","required","additionalProperties"},
          "array":{"items"},"string":{"enum"},"integer":set(),"boolean":set()}
    check(kind in keys,"unsupported schema type")
    allowed=keys[kind] | {"type","description","title"} | set(_BOUNDS.get(kind,()))
    check(node.keys() <= allowed,"unsupported schema constraint")
    if kind in _BOUNDS:
        low,high=_BOUNDS[kind]
        for k in (low,high):
            if k in node:
                check(type(node[k]) is int and (kind=="integer" or node[k]>=0),"invalid schema bound")
        if low in node and high in node:
            check(node[low]<=node[high],"contradictory schema bounds")
    if kind=="object":
        props=node["properties"]
        check(node.get("additionalProperties") is False and set(node["required"])==props.keys(),
              "object schemas must require exactly their declared fields")
        for child in props.values():
            _check_schema(child)
    elif kind=="array":
        _check_schema(node["items"])
    elif "enum" in node:
        values=node["enum"]
        check(type(values) is list and values and all(type(v) is str for v in values),"invalid string enum")


def _check_bounds(value,node):
    kind=node["type"]
    if kind in _BOUNDS:
        low,high=_BOUNDS[kind]
        n=value if kind=="integer" else len(value)
        check(node.get(low,n)<=n<=node.get(high,n),"response outside schema bounds")
    if kind=="object":
        for key,child in node["properties"].items():
            _check_bounds(value[key],child)
    elif kind=="array":
        for item in value:
            _check_bounds(item,node["items"])


def task_schema(job: Job, arm="D", *, exact_spans=False, paged_catalogue=False):
    """Express model-visible cardinalities without turning them into more prompt prose."""
    check(arm in ("A","B","C","D","E"),"unknown policy")
    check(type(exact_spans) is bool and (not exact_spans or arm in ("D","E")),
          "exact spans require a self-directed host (D or E)")
    check(type(paged_catalogue) is bool and (not paged_catalogue or arm in ("D","E")),
          "paged catalogue requires a self-directed host (D or E)")
    schema=deepcopy(shape(memory=array(ACTION),memo="string",work=job.schema))
    top=schema["properties"]
    actions=top["memory"]
    actions["maxItems"]=32
    action=actions["items"]["properties"]
    action["key"]["maxLength"]=70
    action["text"]["description"]=(
        "read 可在 key 末尾加 #p，text 填唯一定位原文（至多120字节），"
        "只调回所在整段一轮。空行分段。例：notes@1#p。")
    if arm not in ("D","E"):
        action["op"]["enum"]=list(READS)
    if exact_spans:
        action_schema(schema)
    if paged_catalogue:
        catalogue_schema(schema)
    top["memo"]["description"]="UTF-8 ≤ 600 bytes"
    work=top["work"]["properties"]
    if isinstance(job,Novel):
        work["draft"].update(minimum=0,maximum=4)
        work["body"]["description"]="草稿限 4600 UTF-8 字节，计 520 至 840 个可见字符"
        for key,maximum in (("reviews",6),("edits",10)):
            work[key]["maxItems"]=maximum
            work[key]["items"]["properties"]["chapter"].update(minimum=1,maximum=4)
        review=work["reviews"]["items"]["properties"]
        review["quote"].update(minLength=4,maxLength=150)
        review["issue"].update(minLength=6,maxLength=180)
        edits=work["edits"]["items"]["properties"]
        edits["old"].update(minLength=1,maxLength=280)
        edits["new"].update(maxLength=360)
        for k in ("sound1","sound4"):
            work[k]["maxLength"]=150
        work["open_question"]["maxLength"]=160
    elif isinstance(job,Code):
        work["edits"]["maxItems"]=20
        work["probes"]["maxItems"]=3
        work["probes"]["items"]["properties"]["delimiter"].update(minLength=1,maxLength=1)
    elif isinstance(job,Ledger):
        work["wave"].update(minimum=0,maximum=4)
        work["rows"]["maxItems"]=5
        work["note"]["maxLength"]=180
        item=work["rows"]["items"]["properties"]
        for k in ("seal","stub"):
            item[k]["maxLength"]=20
        item["units"].update(minimum=-9999,maximum=9999)
        item["fee"].update(minimum=-99999,maximum=99999)
    return schema


class CompatibleCode(Code):
    """Only for later development. Keep v1's original public feedback exactly reproducible."""
    def act(self,w,m,turn):
        examples=[]
        check(len(w["probes"])<=3,"自选样例最多3个")
        for p in w["probes"]:
            sep=p["delimiter"]
            check(len(sep)==1 and sep not in '\r\n"' and size(encode(p))<1200,"无效样例")
            examples.append(case(p["chunks"],objects=p["objects"],sep=sep,custom=sep not in ",\t"))
        message=super().act({**w,"probes":[]},m,turn)
        if examples:
            results=compatible_probes(self.files,examples)
            self.record("upstream_examples",results=results)
            failed=next((r for r in results if not r["ok"]),None)
            message+=f" 原版对照 {sum(r['ok'] for r in results)}/{len(results)}"
            if failed:
                message+=" "+encode(failed)[:250]
        return message


class DirectorySpans(DirectoryReader, SpanReader):
    """Directory-first release without changing any later model choice."""


class CatalogueReader(CatalogueMixin, Reader):
    pass


class CatalogueDirectory(CatalogueMixin, DirectoryReader):
    pass


class CatalogueSpans(CatalogueMixin, SpanReader):
    pass


class CatalogueDirectorySpans(CatalogueMixin, DirectorySpans):
    pass


@dataclass(frozen=True)
class Packet:
    turn:int
    prompt:str
    schema:dict
    prompt_sha256:str
    remaining_calls:int
    max_seconds:int
    max_context_tokens:int


class Host(Runtime):
    """Opt in to an existing or custom Job without registering it in the three study workloads.

    The outer integration must enforce the negotiated transport timeout and capacity.
    No provider is started by this object. A rejected metering record fails closed.
    """
    def __init__(self,job: Job,*,arm="D",turns=10,byte_limit=64000,lexical_bytes=14500,
                 exact_spans=False,paged_catalogue=False):
        check(type(turns) is int and 1<=turns<=256,"invalid turn budget")
        check(type(byte_limit) is int and 0<byte_limit<=MODEL["max_request_bytes"],"invalid request budget")
        check(type(lexical_bytes) is int and lexical_bytes>0,"invalid retrieval allowance")
        self.subject=dict(task=job.name,arm=arm,variant=job.variant)
        self.job=job
        self.exact_spans=exact_spans
        self.paged_catalogue=paged_catalogue
        if exact_spans:
            self.subject["exact_spans"]=True
        if paged_catalogue:
            self.subject["paged_catalogue"]=True
        if arm=="E":
            kinds=((DirectoryReader,DirectorySpans),(CatalogueDirectory,CatalogueDirectorySpans))
            self.shelf=kinds[bool(paged_catalogue)][bool(exact_spans)]()
        else:
            kinds=((Reader,SpanReader),(CatalogueReader,CatalogueSpans))
            self.shelf=kinds[bool(paged_catalogue)][bool(exact_spans)](arm)
        self.limits=dict(turns=turns,bytes=byte_limit,retrieval=lexical_bytes,total_bytes=turns*byte_limit)
        self.schema=task_schema(job,arm,exact_spans=exact_spans,paged_catalogue=paged_catalogue)
        check(size(encode(self.schema))<=MODEL["max_schema_bytes"],"contract exceeds limit")
        _check_schema(self.schema)
        self.parent=fingerprint([self.subject,self.limits])
        self.steps=[]
        self.memo=self.feedback=self.history=""
        self.bytes=0
        self.view=None
        self._pending=None
        self._failed=False
        self._threads=set()

    @property
    def finished(self):
        return self._failed or super().finished

    def request(self):
        check(self._pending is None and not self.finished,"nothing to request")
        try:
            prompt,_=super().request()
        except Exception:
            # release() may already have advanced the job. Never silently repeat it.
            self._failed=True
            raise
        self._pending=Packet(len(self.steps)+1,prompt,deepcopy(self.schema),digest(prompt),
                             self.limits["turns"]-len(self.steps),MODEL["max_seconds"],MODEL["window"])
        return deepcopy(self._pending)

    def accept(self,call:dict):
        """Validate trusted provider metadata, then run the same permission-checked action path."""
        check(self._pending is not None and not self._failed,"no pending packet")
        p=self._pending
        self._pending=None
        try:
            record=deepcopy(call)
            check(record["thread_sha256"] not in self._threads,"the provider reused a thread")
            answer=assert_call(record,p.prompt,p.schema)
            _check_bounds(answer,p.schema)
            self._threads.add(record["thread_sha256"])
            old_ops=self.steps[-1]["memory"] if self.steps and (self.exact_spans or self.paged_catalogue) else []
            row=super().accept(answer,record)
            changed=False
            for i,op in enumerate(old_ops):
                if op["op"]=="retain":
                    row["applied"][i]=retained_effect(op,row["view"])
                    changed=True
                elif op["op"]=="catalog":
                    row["applied"][i]=catalogue_effect(op,row["view"])
                    changed=True
            if changed:
                self.parent=fingerprint(row)
            return deepcopy(row)
        except Exception:
            self._failed=True
            raise

    def journal(self):
        payload=deepcopy(dict(subject=self.subject,limits=self.limits,archive=self.shelf.raw(),
                             contract=fingerprint(self.schema),
                             steps=self.steps,head=self.parent,failed=self._failed,finished=self.finished,
                             pending=self._pending.prompt_sha256 if self._pending else None))
        payload["sha256"]=fingerprint(payload)
        return payload

    @classmethod
    def restore(cls,fresh_job: Job,journal: dict):
        """Rebuild an in-memory task only. Never replay side effects in an external production system."""
        data=deepcopy(journal)
        seal=data.pop("sha256")
        check(seal==fingerprint(data),"damaged journal")
        check(not data["failed"] and data["pending"] is None,"unresolved provider boundary")
        limits=data["limits"]
        host=cls(fresh_job,arm=data["subject"]["arm"],turns=limits["turns"],
                 byte_limit=limits["bytes"],lexical_bytes=limits["retrieval"],
                 exact_spans=data["subject"].get("exact_spans",False),
                 paged_catalogue=data["subject"].get("paged_catalogue",False))
        check(host.subject==data["subject"] and host.limits==limits,"subject or budget changed")
        check(fingerprint(host.schema)==data["contract"],"provider schema changed")
        for row in data["steps"]:
            packet=host.request()
            check(row["view"]["sha256"]==packet.prompt_sha256,"new input differs")
            check(host.accept(row["call"])==row,"inconsistent action or receipt")
        check(host.journal()==journal,"inconsistent source archive")
        return host


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser(description="Print a model-facing work schema without starting a model.")
    cli.add_argument("task",choices=["novel","ledger","code"])
    cli.add_argument("--arm",choices=list("ABCDE"),default="D")
    cli.add_argument("--exact-spans",action="store_true",help="enable model-selected exact-span compression")
    cli.add_argument("--paged-catalogue",action="store_true",help="enable explicit catalogue pages for D/E")
    args=cli.parse_args()
    job={"novel":Novel,"code":CompatibleCode,"ledger":Ledger}[args.task](1)
    print(json.dumps(task_schema(job,args.arm,exact_spans=args.exact_spans,
                                 paged_catalogue=args.paged_catalogue),ensure_ascii=False,indent=2))
