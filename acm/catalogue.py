"""Paged, model-directed source inventory for the opt-in reusable Host.

The sealed study renderer is reused without changing its delivery or overflow
rules. Archive and activation order are unchanged. Directory result pages are
ephemeral and cannot be addressed as sources.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
import re

from .base import Invalid, check, digest, encode, size
from .memory import Page
from .spans import unique_properties

KEY_FRAGMENT = re.compile(r"[A-Za-z0-9_./-]{0,61}")


def catalogue_schema(schema):
    fields = schema["properties"]["memory"]["items"]["properties"]
    fields["op"]["enum"].append("catalog")
    fields["text"]["description"] += (
        ' catalog：key 为可空前缀，text 可空或 {"after":"上页末键","since":0,"limit":8}。'
        "since 含本轮，指最低发布轮；目录一次性，下一轮按已发布版本列出。"
    )


@dataclass(frozen=True)
class Query:
    prefix: str
    after: str
    since: int
    limit: int

    def fields(self):
        return dict(prefix=self.prefix, after=self.after, since=self.since, limit=self.limit)

    @property
    def sha256(self):
        return digest(encode(self.fields()))


def parse_query(prefix, text):
    check(KEY_FRAGMENT.fullmatch(prefix) and ".." not in prefix, "catalog 前缀格式不对")
    check(size(text) <= 480, "catalog 选项过长")
    try:
        options = json.loads(text, object_pairs_hook=unique_properties) if text.strip() else {}
    except (json.JSONDecodeError, RecursionError):
        raise Invalid("catalog 选项须为 JSON 对象") from None
    check(type(options) is dict and options.keys() <= {"after", "since", "limit"},
          "catalog 只接收 after / since / limit")
    after = options.get("after", "")
    check(type(after) is str and KEY_FRAGMENT.fullmatch(after)
          and ".." not in after and (not after or after.startswith(prefix)), "catalog 游标不属于此范围")
    since = options.get("since", 0)
    limit = options.get("limit", 8)
    check(type(since) is int and 0 <= since <= 256, "since 应为 0 至 256 的轮号")
    check(type(limit) is int and 1 <= limit <= 32, "每页请取 1 至 32 项")
    return Query(prefix, after, since, limit)


def short_label(label, cap=112):
    value = label.encode("utf-8")
    if len(value) <= cap:
        return label
    return value[:cap-3].decode("utf-8", "ignore") + "…"


class CatalogueMixin:
    """Maintains no interests, relevance score, or autonomous selection policy."""

    def __init__(self, *args):
        super().__init__(*args)
        self._requests: dict[str, Query] = {}

    def _one(self, op, key, text):
        if op != "catalog":
            return super()._one(op, key, text)
        check(self.arm=="D", "此策略不支持分页目录")
        query = parse_query(key, text)
        ref = query.sha256
        check(ref in self._requests or len(self._requests)<4, "每轮最多四个不同目录页")
        self._requests[ref] = query
        return dict(query_sha256=ref, query=query.fields())

    def _page(self, query, sorted_keys, turn, i):
        # Only source entries published to this shelf are in 'latest'. It is
        # not a filesystem or even an index of unpublished future material.
        keys = (k for k in sorted_keys
                if k.startswith(query.prefix) and k>query.after and self.current(k).turn>=query.since)
        from itertools import islice
        hits = list(islice(keys, query.limit+1))
        more = len(hits)>query.limit
        keys = hits[:query.limit]
        # No duplicate key needed in the row: ref is version-qualified.
        rows = []
        for k in keys:
            p = self.current(k)
            mode = ("off" if p.key in self.off else "summary" if p.key in self.summaries else "raw")
            rows.append(encode([p.ref,p.kind,p.turn,size(p.text),mode,short_label(p.label)]))
        cursor = keys[-1] if more else None
        text = "目录页 "+encode(dict(**query.fields(), turn=turn, next_after=cursor))
        text += "\n[版本, 类别, 发布轮, 原文字节, 常驻状态, 标签]\n" + "\n".join(rows)
        p = Page("catalog#"+str(i), text, "doc", turn, turn, False, "")
        meta = dict(query_sha256=query.sha256, count=len(rows), next_after=cursor,
                    snapshot_turn=turn, sources=[self.latest[k] for k in keys])
        return p, meta

    def render(self, **kwargs):
        whole = self.order
        # Self-directed D/E has exactly this selection. Temporarily omitting
        # off names changes its directory, never its active set. 'read',
        # 'retain' and 'search' still operate on the same immutable archive.
        check(self.arm=="D","pagination is only for model-directed hosts")
        self.order = [k for k in whole if k not in self.off]
        queries = self._requests
        pages = {}
        turn = kwargs["turn"]
        released = len(self.latest)
        kwargs["mission"] += f"\n已发布{released}项资料；目录只列常驻。用 catalog 按需查看其余。"
        try:
            if queries:
                ks = sorted(self.latest)
                for i,q in enumerate(queries.values(),1):
                    p,meta = self._page(q,ks,turn,i)
                    pages[p.ref]=meta
                    self._slices[p.ref]=p
                    self.temporary.append(p.ref)
            prompt, view = super().render(**kwargs)
        finally:
            self.order = whole
        self._requests = {}
        sent = []
        # A capacity pause omits every optional catalogue copy. Report what
        # actually passed the transport gate, even for metadata-only work.
        for row in view["pages"]:
            ref = row["ref"]
            if ref in pages:
                row["catalog"]=pages[ref]
                sent.append(ref)
        for ref in pages:
            self.seen.discard(ref)
        view["catalog"]=dict(requested=list(queries), delivered=sent,
                             omitted=sorted(set(pages)-set(sent)), published=released,
                             active=len(whole)-sum(k in self.off for k in whole))
        return prompt,view


def catalogue_effect(receipt, view):
    q=receipt.get("query_sha256")
    page=next((p for p in view["pages"] if p.get("catalog",{}).get("query_sha256")==q and q),None)
    if page:
        return dict(op="catalog", ref=page["ref"], visible=True, after=page["mode"],
                    recovered=False, **page["catalog"])
    return dict(op="catalog", ref=None, visible=False, after="absent", recovered=False,
                query_sha256=q)
