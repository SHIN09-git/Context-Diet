"""A reversible context store. Only render() crosses the model boundary."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, replace
import math
import re

from .base import ARMS, Fault, Invalid, check, digest, encode, fingerprint, size, array, field, shape

READS = ("read", "search")
MOVES = ("drop", "restore", "summarize", "pin", "unpin", "first")
ACTION = shape(op=field(*READS, *MOVES), key="string", text="string")
INTERFACE = (
    "仅在 JSON 中操作。每轮独立，下一轮只能看到当轮投递的资料和工具回执。"
    "memo 是下一轮的工作交接，至多600个UTF-8字节，空串也可。不要输出推理过程。"
    "memory 数组可空。read 按 key 临时调原件一轮，search 按 text 查原件片段，key 空则搜全库。"
    "多个动作分项写，未用字段填空串。work 负责业务。目录中 @数字 表示不可变的历史版本，省略版本号取最新版。"
)
SELF = (
    "你可自行管理下一轮的常驻资料。drop 移出，restore 加载原件，summarize 用 text 代替已读原文，"
    "pin 固定原文，unpin 解固定，first 前移。key 用单个目录名。"
    "原件始终可查，更新会生成新版。兼顾交付质量与整个任务的输入和输出开销。"
)
SHARED = "兼顾交付质量与整个任务的输入和输出开销。常驻资料由系统配置，仅可 read 或 search。"


@dataclass(frozen=True)
class Page:
    key: str
    text: str
    kind: str
    turn: int
    revision: int
    essential: bool
    label: str

    @property
    def ref(self):
        return f"{self.key}@{self.revision}"


def terms(text):
    tokens = re.findall(r"[a-z0-9_./-]+|[\u3400-\u9fff]+", text.lower())
    return Counter(tok for word in tokens for tok in (
        [word] if word.isascii() or len(word) < 2 else [word[i:i+2] for i in range(len(word)-1)]))


def bm25(pages, query):
    """BM25 with a deterministic tiebreak. Chinese uses adjacent character pairs."""
    counts = {p.key: terms(p.label + " " + p.text) for p in pages}
    df = Counter(token for bag in counts.values() for token in bag)
    avg = sum(sum(bag.values()) for bag in counts.values()) / max(1, len(pages)) or 1
    q = terms(query)
    def rank(page):
        bag = counts[page.key]
        norm = 1.2 * (0.25 + 0.75 * sum(bag.values()) / avg)
        return sum(math.log(1+(len(pages)-df[t]+.5)/(df[t]+.5))*2.2*bag[t]/(bag[t]+norm)
                   for t in q if bag[t])
    return sorted(pages, key=lambda p: (-rank(p), -p.turn, p.key))


class Shelf:
    """Journal is append-only. Replacing the active version never rewrites the source."""
    def __init__(self, arm: str):
        check(arm in ARMS and len(arm)==1,"unknown arm")
        self.arm = arm
        self.pages: dict[str,Page] = {}
        self.latest: dict[str,str] = {}
        self.order: list[str] = []
        self.off: set[str] = set()
        self.pinned: set[str] = set()
        self.summaries: dict[str,str] = {}
        self.temporary: list[str] = []
        self.snippets: list[str] = []
        self.seen: set[str] = set()
        self.log: list[dict] = []
        self.last: dict[str,str] = {}

    def put(self, key, text, kind, turn=0, *, essential=True, label=""):
        check(re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_./-]{0,60}",key) and ".." not in key, "invalid key")
        check(kind in {"rule","source","skill","doc","fact","work","history","observation"}, "invalid kind")
        check(isinstance(text,str) and text, "empty page")
        old = self.pages.get(self.latest.get(key,""))
        if old:
            check(old.kind==kind and kind in {"work","history","observation"}, "immutable source")
            if old.text==text:
                return old
        page = Page(key,text,kind,turn,old.revision+1 if old else 1,essential,label)
        self.pages[page.ref] = page
        self.latest[key] = page.ref
        if not old:
            self.order.append(key)
        # A summary may only describe one version. Revisions never inherit a stale summary.
        self.summaries.pop(key,None)
        self.off.discard(key)
        return page

    def current(self,key):
        return self.pages[self.latest[key]]

    def point(self,key):
        ref = self.latest.get(key,key)
        check(ref in self.pages,"未发布或不存在的资料")
        return self.pages[ref]

    def _search(self,query,key):
        check(0<size(query)<=120,"搜索词无效")
        hits = []
        sources=[self.point(key)] if key else reversed(list(self.pages.values()))
        for p in sources:
            i = p.text.lower().find(query.lower())
            if i>=0:
                hits.append(p.ref+" "+p.text[max(0,i-32):i+len(query)+58])
                if len(hits)==5:
                    break
        return hits

    def _one(self, op, key, text):
        if op=="search":
            hits = self._search(text,key)
            self.snippets.extend(hits)
            return {"hits":len(hits),"matches":[x.split(" ")[0] for x in hits]}
        p = self.point(key)
        before = self.last.get(p.ref,"absent")
        if op=="read":
            if p.ref not in self.temporary:
                self.temporary.append(p.ref)
        else:
            check(self.arm=="D" and op in MOVES,"不能改变此运行的固定资料策略")
            check(key==p.key or p.ref==self.latest[p.key],"历史版本只支持 read")
            key = p.key
            check(p.kind!="rule","不可替换硬约束")
            if op in ("summarize","drop"):
                check(key not in self.pinned,"请先解除自选固定")
            if op=="drop":
                self.off.add(key)
                self.summaries.pop(key,None)
            elif op=="summarize":
                check(p.ref in self.seen and before in ("raw","read"),"请先读取当前原文，不能转述已有摘要")
                check(text.strip() and size(text)<size(p.text),"摘要须比原文短且非空")
                self.off.discard(key)
                self.summaries[key]=text
            elif op in ("restore","pin"):
                self.off.discard(key)
                self.summaries.pop(key,None)
                if op=="pin":
                    self.pinned.add(key)
            elif op=="unpin":
                self.pinned.discard(key)
            elif op=="first":
                self.order.remove(key)
                self.order.insert(0,key)
        return {"ref":p.ref,"before":before,"source":digest(p.text)}

    def change(self,actions):
        """Each requested operation is atomic. Caller receives a receipt for every rejection."""
        receipts=[]
        for ix, a in enumerate(actions):
            try:
                check(ix<32,"本轮动作数超限")
                check(len(a["key"])<=70,"资料名过长")
                receipt={"ok":True,**self._one(a["op"],a["key"],a["text"])}
            except Invalid as err:
                receipt={"ok":False,"error":str(err)}
            receipts.append({**a,**receipt})
        self.log.extend(receipts)
        return receipts

    def _selection(self,turn,query,allowance):
        pages = [self.current(k) for k in self.order]
        if self.arm=="A":
            return pages
        if self.arm=="B":
            return [p for p in pages if p.essential or p.kind=="rule"]
        if self.arm=="D":
            return [p for p in pages if p.key not in self.off]
        # C: pinned contract and fresh observations, then task-dependent lexical retrieval.
        live = [p for p in pages if p.kind=="rule" or p.kind=="work" or
                p.turn>=turn-1 and p.kind=="observation"]
        query += "\n" + "\n".join(p.text for p in live if p.kind=="rule")
        remaining = allowance-sum(size(p.text) for p in live)
        for p in bm25([p for p in pages if p not in live],query):
            n = size(p.text)
            if n<=remaining:
                live.append(p)
                remaining-=n
        return live

    def raw(self):
        return {ref:{"hash":digest(p.text),"kind":p.kind,"turn":p.turn,"label":p.label,
                     "essential":p.essential,"text":p.text} for ref,p in self.pages.items()}

    def render(self, *, turn, turns, mission, status, memo, feedback, limit, retrieval, max_total=None):
        """The model receives exactly prompt. Do not modify the journal until a fitting view exists."""
        cap = min(limit, max_total) if max_total is not None else limit
        query = "\n".join((status,memo,feedback))[:4500]
        selected = self._selection(turn,query,retrieval)
        direct = {ref:self.pages[ref] for ref in self.temporary}
        current = {p.ref for p in selected}
        docs = [*selected,*[p for ref,p in direct.items() if ref not in current]]
        views = {}
        for p in docs:
            mode = ("read" if p.ref in direct else
                    "summary" if p.key in self.summaries else "raw")
            text = self.summaries[p.key] if mode=="summary" else p.text
            views[p.ref]=(mode,text)
        header = "\n".join((mission,INTERFACE,SELF if self.arm=="D" else SHARED,
            f"第{turn}/{turns}次请求。{status}",f"上次交接：{memo}",f"上次回执：{feedback}"))
        search = "\n".join(self.snippets)
        def format_view(live, warning=""):
            catalogue=[]
            for p in (self.current(k) for k in self.order):
                state = live.get(p.ref,("off",""))[0]
                if p.kind=="rule" or p.key in self.pinned:
                    state+="!"
                catalogue.append(f"{p.ref} {p.kind} {size(p.text)} {state} {p.label}".rstrip())
            blocks = [f"\n[{ref} {mode}]\n{body}" for ref,(mode,body) in live.items()]
            sizes = sum(size(b) for b in blocks)
            prefix = (f"{header}\n本轮资料区{sizes}字节，请求总限{cap}字节，!为固定。"
                      f"目录按原件UTF-8字节计，@1至所列版号均可查。\n"+"\n".join(catalogue))
            return prefix + (("\n搜索命中\n"+search) if search else "")+warning+"\n"+"\n".join(blocks)
        prompt = format_view(views)
        overflow = max(0,size(prompt)-cap)
        if overflow:
            # Never silently truncate a source, strip a rule, or choose a semantic summary for D.
            kept = {ref:v for ref,v in views.items() if self.pages[ref].kind=="rule" or
                    self.pages[ref].key in self.pinned}
            prompt = format_view(kept, f"\n超出{overflow}字节。仅投递固定资料。可移出资料或分次读取，暂停业务。")
            if size(prompt)>cap:
                raise Fault("mandatory envelope exceeds registered capacity")
            views=kept
        self.last={ref:mode for ref,(mode,_) in views.items()}
        self.seen.update(ref for ref,mode in self.last.items() if mode in ("raw","read"))
        delivered=[{"ref":ref,"mode":mode,"sha256":digest(t),"bytes":size(t)}
                   for ref,(mode,t) in views.items()]
        report={"turn":turn,"bytes":size(prompt),"limit":cap,"overflow":overflow,
                "sha256":digest(prompt),"pages":delivered,"lookups":list(self.temporary),
                "pins":sorted(self.pinned),"items":len(self.latest),"search_bytes":size(search)}
        self.temporary.clear()
        self.snippets.clear()
        return prompt, report
