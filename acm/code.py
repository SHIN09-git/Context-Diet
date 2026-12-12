"""A staged upstream feature request. Only a virtual source map is editable."""
from __future__ import annotations

import csv
import difflib
import io
import random
import re

from .base import DATA, Job, Invalid, array, check, encode, field, fingerprint, load, node, shape, size

D3 = DATA/"d3"
SPEC = load(DATA/"code.json")
SRC = {f"src/{p.name}":p.read_text("utf8") for p in sorted((D3/"src").glob("*.js"))}
ALLOWED = (set(SRC)-{"src/autoType.js"}) | {"src/chunks.js"}
WEIGHTS = SPEC["weights"]


def edit(files, changes):
    """Simultaneous exact edits, never filesystem path interpolation or shell patches."""
    check(0<len(changes)<=20,"一次须有 1 到 20 项替换")
    out = files.copy()
    spans={}
    for c in changes:
        name, old, new = c["file"],c["old"],c["new"]
        check(name in ALLOWED,"越界文件")
        base = files.get(name,"")
        check((old and base.count(old)==1) or (not old and name not in files and name not in spans),
              f"{name} 原串不唯一或未命中，请核对当前版本")
        at = base.index(old)
        spans.setdefault(name,[]).append((at,at+len(old),new))
    for name, region in spans.items():
        body = files.get(name,"")
        cursor=len(body)
        for begin,end,new in sorted(region,reverse=True):
            check(end<=cursor,"替换重叠")
            body=body[:begin]+new+body[end:]
            cursor=begin
        out[name]=body
    check(sum(map(size,out.values()))<=22500,"虚拟源码超出 22500 字节")
    return out


def length(text):
    return len(text.encode("utf-16-le"))//2


def case(chunks, *, sep=",", objects=False, options=None, mode="pass", custom=False, **extra):
    return dict(chunks=chunks,sep=sep,objects=objects,map=mode,options=options or {},format=custom,**extra)


def oracle(c):
    """Independent Python csv reader. Physical line map is computed outside candidate JS."""
    raw="".join(c["chunks"])
    strip=int(c["options"].get("stripBOM",False) and raw.startswith("\ufeff"))
    lines=io.StringIO(raw[strip:],newline="").readlines()
    offsets=[strip]
    for line in lines:
        offsets.append(offsets[-1]+length(line))
    rows,called,meta=[],[],[]
    i=0
    columns=None
    while i<len(lines):
        if c["options"].get("comments") and lines[i].startswith("#"):
            i+=1
            continue
        reader=csv.reader(lines[i:],delimiter=c["sep"])
        values=next(reader) or [""]
        start=i
        i+=reader.line_num
        if c["objects"] and columns is None:
            columns=values
            continue
        value=values
        if c["objects"]:
            value={name:values[k] if k<len(values) else "" for k,name in enumerate(columns)}
        idx=len(called)
        if c["map"]!="none":
            called.append([idx,columns])
            end=offsets[i]-len(lines[i-1])+len(lines[i-1].rstrip("\r\n"))
            meta.append([offsets[start],end,start+1])
        if c["map"]=="filter" and idx<4:
            if not idx:
                continue
            value=[None,False,0,""][idx]
        if c["map"]=="typed":
            value={k:({"true":True,"false":False,"":None}.get(v,int(v) if v.isdigit() else v))
                   for k,v in value.items()}
        rows.append(value)
        if len(rows)==c.get("take"):
            break
    return dict(rows=rows,called=called,metadata=meta)


def public_cases(turn):
    batches={"records":[case(["a,\"b","\"\"c\",","\r","\n","x,y,z\n"]),case(["x\t","\ty\n"],sep="\t")]}
    if turn>=3:
        batches.update(objects=[case(["day|n\nmo","n|4\n"],objects=True,sep="|",custom=True)],
                       lazy=[case(["A\r","\nB\n"],take=1,expected_reads=1)])
    if turn>=5:
        batches.update(dialect=[case(["","\ufeff#memo\n","a,b\n#skip\n\"#ok\",2"],objects=True,
                                    options={"comments":True,"stripBOM":True})],
                       positions=[case(["🪁,2\r\n","\"d\ne\",3\nx,y"])])
    if turn>=7:
        batches.update(errors=[case(["a\nb\"c"],options={"strict":True},syntax=[3,2],prior=[["a"]])])
    return batches


def hidden_cases(seed):
    r=random.Random(seed)
    def split(s):
        parts=[]
        while s:
            n=r.randint(1,4)
            parts.extend(["",s[:n]])
            s=s[n:]
        return parts+[""]
    groups={key:[] for key in WEIGHTS if key!="upstream"}
    for t in ["", "\n", "a,", "\n\nx\n", "x,\r\n\r\n", '"""x""",,"hi"', 'a,"open',
              'x,"a\r\nb\nc\rd",z\r\nit,,""\n', "last,\r", '","', "a,b\n\n\n\n\nx"]:
        groups["records"].append(case(list(t),mode="filter" if t.endswith("\nx") else "pass"))
    groups["records"] += [case(["","a;b;","c\nx;",";"],sep=";",custom=True,mode="none"),
                          case(["a\tb\n","c\t"],sep="\t",mode="none")]
    for s in ["x,x,y\nA,B,C\r\nD,E", "x,y\n1\n2,\n3,4,5\n", "x\n1\n2\n3\n4\n5",
              "x,y\n", "a,b\n\nx,y", '"h,e",b\n1,2', "0,1,2\nx,y,\n"]:
        groups["objects"].append(case(split(s),objects=True,mode="filter" if "5" in s else "pass"))
    groups["objects"] += [case(["foo\tn\nfalse\t40\ntrue\t"],objects=True,sep="\t",mode="typed"),
                          case(["A|B\n3|4"],objects=True,sep="|",custom=True,mode="none")]
    for s in ['🌊,A\r\nB,C\n','"甲\r\n乙"\rν\n\n','\n\n', 'h,t\n"α\nβ","""!"\r\nc,d', 'x,y\nx,\r,\r\nx,y']:
        for obj in (False,True):
            groups["positions"].append(case(split(s),objects=obj))
    for s in ['\ufeff#header\nh,t\r\n#not "closed\rhi,🪁\n', '#x\n\n#z\nlast', ' #hi\n"#ok"\r\nz\n',
              'a,b\n"line\n#part",2\r\n#tail\n', '\ufeff\ufeffa,b\r\n1,2', '\ufeff', '#last']:
        for obj in (False,True):
            groups["dialect"].append(case(list(s),objects=obj,options={"comments":True,"stripBOM":True}))
    groups["dialect"] += [case(["\ufeff#keep\nA,B"]),case(["#ignore\nA,B"],options={"comments":True})]
    for chunks, obj, n in [(["a\n","b\n"],False,1),(["x\na\r","\nb\n"],True,1),
                           (['"a"\r','\nb'],False,1),(["x\n","v\n","later"],True,2),
                           (["a\nb\n","c"],False,1)]:
        groups["lazy"].append(case(chunks,objects=obj,take=1,expected_reads=n))
    groups["lazy"] += [case(["ok\n"],fault=True),case(["a\n","b"],mode="throw")]
    for text,off,ln,prior in [('a"b',1,1,[]),('"a"x',3,1,[]), ('x\n"b',4,2,[["x"]]),
                            ('🪁\r\n"🌿\r\nm"x',11,3,[["🪁"]]),('a,b\r\nz,"x\n',10,3,[["a","b"]]),
                            ('\ufeff#z\r\nm,"y" ',10,2,[])]:
        groups["errors"].append(case(list(text),options={"strict":True,"stripBOM":True,"comments":True},
                                     syntax=[off,ln],prior=prior))
    groups["errors"].extend([case(split('"hello""x",\n'),options={"strict":True}),
                             case(["#\"u\nx,y\n"],options={"comments":True,"strict":True})])
    for i in range(16):
        sep=r.choice(",\t|;")
        dest=io.StringIO(newline="")
        writer=csv.writer(dest,delimiter=sep,lineterminator="\r\n")
        writer.writerow(["alpha","n","tail"])
        for _ in range(r.randint(3,7)):
            writer.writerow([r.choice(['"',sep,"","🚉","a\n#b","\r","\r\n","x","#item"]) for _ in range(3)])
        groups["mixed"].append(case(split(dest.getvalue()),sep=sep,objects=i%2==0,
                    custom=sep not in ",\t",options={"strict":True},mode="filter" if i%3==1 else "pass"))
    return groups


def verdict(group, c, actual):
    if "error" in actual:
        return False,actual["error"]
    err=actual["thrown"]
    if "syntax" in c:
        ok=bool(err and err["kind"]=="SyntaxError" and [err["offset"],err["line"]]==c["syntax"]
                and actual["rows"]==c["prior"])
        return ok, "strict error or prefix mismatch"
    if c.get("fault") or c["map"]=="throw":
        return bool(err and err["message"]==("upstream" if c.get("fault") else "converter")
                    and actual["closed"]), "failed to propagate or close"
    if err:
        return False,str(err)[:150]
    expected=oracle(c)
    for k in ("rows","called","metadata") if group in ("positions","dialect","mixed") else ("rows","called"):
        if encode(actual[k])!=encode(expected[k]):
            return False,f"{k} expected {encode(expected[k])[:145]} got {encode(actual[k])[:145]}"
    if "expected_reads" in c and not (actual["reads"]==c["expected_reads"] and actual["eager"]==0 and actual["closed"]):
        return False,f"eager={actual['eager']} reads={actual['reads']} closed={actual['closed']}"
    return True,"ok"


def run_cases(files,batches,regression=True):
    result=node("d3",dict(files=files,cases=batches,regression=regression))
    details={}
    if regression:
        r=result.get("regression",{})
        n=r.get("passed",0)
        details["upstream"]={"passed":n,"n":121,"first":r.get("failed",[])[:1],
                             "skipped":len(r.get("skipped",[]))}
    for key,cases in batches.items():
        seen=result.get("batches",{}).get(key)
        fail=[]
        if isinstance(seen,list) and len(seen)==len(cases):
            for idx,(c,actual) in enumerate(zip(cases,seen)):
                try:
                    ok,why=verdict(key,c,actual)
                except (KeyError,IndexError,TypeError):
                    ok,why=False,"invalid return"
                if not ok:
                    fail.append([idx,why])
        else:
            fail=[[idx,result.get("error","candidate error or timeout")] for idx in range(len(cases))]
        details[key]=dict(passed=len(cases)-len(fail),n=len(cases),first=fail[:1],failed=[x[0] for x in fail])
    return details


class Code(Job):
    name="code"
    schema=shape(edits=array(shape(file="string",old="string",new="string")),
                 probes=array(shape(chunks=array({"type":"string"}),delimiter="string",objects="boolean")),
                 test="boolean",finish="boolean")
    contract=("你维护 d3-dsv。调查现有实现，实际交付多模块可用的改动，跟进客户补充并用测试验证。"
              "只可改 src/dsv.js、src/csv.js、src/tsv.js、src/index.js，可新建 src/chunks.js。不依赖外部包或宿主能力。"
              "work.edits 同一批按本轮文件原文逐字唯一替换，old 仅在新建文件时可空。"
              "probes 可给至多3个自选分块样例检验，delimiter 为单字符，objects 切换表头模式。"
              "test=true 跑公开用例及上游回归。空 edits 不修改。第3、5、7轮有后续需求，完成后 finish=true 交付。"
              "每批源码总量不超过22500字节。")
    def __init__(self,variant):
        super().__init__(variant)
        self.files=SRC.copy()
        self.last_tests=None

    def release(self,m,turn):
        if turn==1:
            for k,v in SRC.items():
                m.put(k,v,"work" if k in ALLOWED else "source",turn)
            m.put("customer",SPEC["handoff"],"fact",turn,label="旧接口移交")
            for name in ["README.md","bin/dsv2dsv.js","bin/dsv2json.js","bin/json2dsv.js",
                         "test/csv-test.js","test/tsv-test.js","test/dsv-test.js","test/autoType-test.js"]:
                m.put(name,(D3/name).read_text("utf8"),"doc",turn,essential=False)
        if str(turn) in SPEC["rules"]:
            m.put("request"+str(turn),SPEC["rules"][str(turn)],"rule",turn)
        phase=1 if turn<3 else 3 if turn<5 else 5 if turn<7 else 7
        self.status=f"当前客户需求到 request{phase}。最近一次测试覆盖的最新源码是否可提交：{self.last_tests==(phase,fingerprint(self.files))}。"

    def act(self,w,m,turn):
        check(not w["finish"] or turn>=7,"客户需求尚未收齐")
        check(not w["finish"] or w["test"] or (not w["edits"] and
              self.last_tests==(7,fingerprint(self.files))),"先在最新版本跑公开测试")
        check(len(w["probes"])<=3,"自选样例最多3个")
        examples=[]
        for c in w["probes"]:
            sep=c["delimiter"]
            check(len(sep)==1 and sep not in '\r\n"' and size(encode(c))<1200,"无效样例")
            examples.append(case(c["chunks"],objects=c["objects"],sep=sep,custom=sep not in ",\t"))
        if w["edits"]:
            proposed=edit(self.files,w["edits"])
            changed=[]
            for path,body in proposed.items():
                if body!=self.files.get(path):
                    check(body.strip(),"不可清空模块")
                    changed.append(path)
            for path in changed:
                m.put(path,proposed[path],"work",turn)
            self.files=proposed
            self.record("patch",files=changed)
        batches=public_cases(turn) if w["test"] else {}
        if examples:
            batches["examples"]=examples
        msg=[]
        if batches:
            results=run_cases(self.files,batches,w["test"])
            for key,val in results.items():
                line=f"{key} {val['passed']}/{val['n']}"
                if val["first"]:
                    line+=" "+encode(val["first"][0])
                msg.append(line)
            self.record("test",results=results)
            if w["test"]:
                self.last_tests=(max(int(t) for t in SPEC["rules"] if int(t)<=turn),fingerprint(self.files))
        if w["finish"]:
            self.done=True
        return "；".join(msg) or "本次修改已处理"

    def deliverable(self):
        return {name:v for name,v in self.files.items() if v!=SRC.get(name)}

    def evaluate(self):
        groups=run_cases(self.files,hidden_cases(1202+self.variant))
        pts=sum(WEIGHTS[k]*g["passed"]/g["n"] for k,g in groups.items())
        hard=["legacy_regression"] if groups["upstream"]["passed"]!=121 else []
        return dict(points=round(pts,3),groups=groups,violations=hard,late_errors=sum(
            groups[k]["n"]-groups[k]["passed"] for k in ("positions","dialect","errors","mixed")))

    def blind(self):
        delta="\n".join("".join(difflib.unified_diff(SRC.get(k,"").splitlines(True),v.splitlines(True),
                    "old/"+k,"new/"+k,n=4)) for k,v in sorted(self.deliverable().items()))
        return dict(requirements=[*SPEC["rules"].values(),SPEC["handoff"]], submission=delta,
                    clarification="展示的是程序汇成的最终代码变动。不要评价交付格式、测试文件或示例缺失。")
