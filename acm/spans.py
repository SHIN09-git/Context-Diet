"""Opt-in, model-selected exact-span compression at the reusable Host boundary.

The study Shelf stays unchanged. Span metadata lives alongside its rendered
summary; it is never a new source, never permission, and never a semantic policy.
"""
from __future__ import annotations

from dataclasses import dataclass, replace
import json
import re

from .base import Invalid, check, digest, size
from .passages import Reader, paragraph


def action_schema(schema):
    """Keep the tool contract in one place rather than repeat it in each view."""
    action = schema["properties"]["memory"]["items"]["properties"]
    action["op"]["enum"].append("retain")
    action["text"]["description"] = (
        'read #p：原词唯一，≤120字节。retain：{"keep":[2,"原词"],"note":"","scope":"once"}。'
        '空行分段；至多16段。默认live，须见同版原文或缩减已留段。once仅下轮。'
    )


@dataclass(frozen=True)
class Span:
    index: int
    byte_start: int
    byte_end: int
    body_sha256: str

    def receipt(self):
        return dict(paragraph=self.index, byte_range=[self.byte_start, self.byte_end],
                    sha256=self.body_sha256)


@dataclass(frozen=True)
class Selection:
    ref: str
    source_sha256: str
    spans: tuple[Span, ...]
    body_sha256: str
    scope: str


def numbered_blocks(text):
    """Use the existing identical LF/CRLF blank-line convention.

    Locate blocks directly by offsets; no normalisation or splitting/rejoining.
    Consecutive delimiters and the empty tail still occupy their original index.
    """
    start = 0
    for i, sep in enumerate(re.finditer(r"\r?\n(?:[ \t]*\r?\n)+|\Z", text), 1):
        yield i, (start, sep.start())
        start = sep.end()


def unique_properties(pairs):
    obj = {}
    for field, val in pairs:
        check(field not in obj, "retain JSON 含重复字段")
        obj[field] = val
    return obj


class SpanReader(Reader):
    """Same Reader for ordinary moves, with one additional model decision."""

    def __init__(self, arm):
        super().__init__(arm)
        self._retained: dict[str, Selection] = {}
        self._once: dict[str, tuple[Selection, str]] = {}
        self._visible_live: dict[str, Selection] = {}

    def put(self, key, text, kind, turn=0, **options):
        p = super().put(key, text, kind, turn, **options)
        prev = self._retained.get(key)
        if prev is not None and p.ref != prev.ref:
            self._retained.pop(key, None)
        return p

    @staticmethod
    def _spec(text):
        check(size(text) <= 4800, "retain 指令过长")
        try:
            obj = json.loads(text, object_pairs_hook=unique_properties)
        except (json.JSONDecodeError, RecursionError):
            raise Invalid("retain 必须为 keep 与 note 的 JSON 对象") from None
        check(type(obj) is dict and {"keep", "note"} <= obj.keys() <= {"keep", "note", "scope"},
              "retain 只接收 keep、note 和可选 scope")
        scope = obj.get("scope","live")
        check(type(scope) is str and scope in ("live","once"), "retain scope 应为 live 或 once")
        check(type(obj["keep"]) is list and 1 <= len(obj["keep"]) <= 16,
              "retain 需指明 1 至 16 个原段")
        note = obj["note"]
        check(type(note) is str and not any(0xD800 <= ord(c) <= 0xDFFF for c in note),
              "retain 交接须为有效 Unicode 文字")
        for k in obj["keep"]:
            check(type(k) is int and k >= 1 or
                  type(k) is str and not any(0xD800 <= ord(c) <= 0xDFFF for c in k)
                  and k.strip() and size(k) <= 120, "段号从 1 开始，或给不超 120 字节的原文字串")
        return obj["keep"], note, scope

    def _one(self, op, key, text):
        if self.arm != "D":
            check(op != "retain", "固定资料策略不能 retain")
            return super()._one(op, key, text)
        if op != "retain":
            result = super()._one(op, key, text)
            if op in ("drop", "summarize", "restore", "pin"):
                self._retained.pop(self.point(key).key, None)
            return result
        p = self.point(key)
        keep, note, scope = self._spec(text)
        before = self.last.get(p.ref, "absent")
        selection = self._retained.get(p.key)
        raw = before in ("raw", "read") and p.ref in self.seen
        prior = before == "summary" and selection is not None and self._visible_live.get(p.ref) == selection
        if scope == "live":
            check(p.ref == self.latest[p.key], "旧版只允许原文读取")
            check(p.kind != "rule" and p.key not in self.pinned, "不能替换硬规则或固定页")
            # Accepted is not the same as delivered, including conflicting
            # choices within the same reply.
            check(raw or prior, "先收到当前原文或已保留段")
        else:
            check(p.kind != "rule", "硬规则已经原样投递")
        # One-turn selection follows the same archive authority as read/#p.
        allowed = {s.index for s in selection.spans} if scope == "live" and prior else None
        blocks = dict(numbered_blocks(p.text))
        chosen = {}
        for locator in keep:
            if type(locator) is int:
                idx = locator
            elif raw or scope == "once":
                idx, _, _ = paragraph(p.text, locator)
            else:
                # Do not query hidden portions or reveal whether they match.
                matches = [i for i in allowed if locator in p.text[slice(*blocks[i])]]
                check(len(matches) == 1, "保留段中无唯一命中；多读请先取原件")
                idx = matches[0]
            check(allowed is None or idx in allowed, "增加新段请先收到当前原文")
            check(idx in blocks and idx not in chosen and blocks[idx][1] > blocks[idx][0],
                  "段号无效、为空或重复")
            start, end = blocks[idx]
            body = p.text[start:end]
            byte_start = size(p.text[:start])
            span = Span(idx, byte_start, byte_start+size(body), digest(body))
            chosen[idx] = span, body

        parts = ["交接（模型）: "+note] if note else []
        spans = []
        for idx in sorted(chosen):
            span, body = chosen[idx]
            spans.append(span)
            parts.append(f"#{idx}\n{body}")
        content = "\n\n".join(parts)
        check(size(content) < size(p.text), "原段加交接的投递稿必须比原件小")
        result = Selection(p.ref, digest(p.text), tuple(spans), digest(content),scope)
        # No mutation occurs until every requested span, code point and size passes.
        if scope == "live":
            self.off.discard(p.key)
            self.summaries[p.key] = content
            self._retained[p.key] = result
        else:
            prior_once = self._once.get(p.ref)
            check(prior_once is None or prior_once[0] == result, "同版仅能提交一批一次性保留段")
            self._once[p.ref] = result, content
        return dict(ref=p.ref, before=before, source=result.source_sha256,
                    body_sha256=result.body_sha256, scope=scope,
                    spans=[s.receipt() for s in result.spans])

    def render(self, **kwargs):
        # Insert temporary references into the existing Reader's one-turn path.
        # No separate rendering or budget mechanism. Raw delivery wins when
        # already permanent, pinned, or separately requested. A live retained
        # version and additional one-turn spans can coexist.
        seen_once = {}
        for ref,(selection,body) in self._once.items():
            original = self.pages[ref]
            live = ref == self.latest[original.key] and original.key not in self.off
            if ref in self.temporary or live and original.key not in self.summaries:
                continue
            part = replace(original, key=original.key+"#sel", kind="doc", text=body)
            self._slices[part.ref] = part
            self.temporary.append(part.ref)
            seen_once[part.ref] = selection

        prompt, report = super().render(**kwargs)
        self._once = {}
        self._visible_live = {}
        for page in report["pages"]:
            ref = page["ref"]
            r = seen_once.get(ref)
            if r is None and page["mode"] == "summary":
                key = self.pages[ref].key
                r = self._retained.get(key)
            if r is not None and r.body_sha256 == page["sha256"]:
                if r.scope == "live":
                    self._visible_live[ref] = r
                page.update(parent=r.ref, parent_sha256=r.source_sha256, span_scope=r.scope,
                            spans=[s.receipt() for s in r.spans])
        # Arbitrary reads of synthetic refs remain impossible. There is no
        # need to grow an extra unbounded set of once-view ids.
        for ref in seen_once:
            self.seen.discard(ref)
        return prompt, report


def retained_effect(receipt, view):
    ref = receipt.get("ref")
    page = next((p for p in view["pages"]
                 if p.get("parent") == ref and p.get("span_scope") == receipt.get("scope")
                 and p["sha256"] == receipt.get("body_sha256")), {})
    visible = bool(receipt["ok"] and page
                   and page["parent_sha256"] == receipt["source"]
                   and page["spans"] == receipt["spans"])
    # Delivery of a complete original also supplies the requested paragraphs,
    # but is not counted as effective compression.
    full = any(p["ref"] == ref and p["mode"] in ("raw","read") and
               p["sha256"] == receipt.get("source") for p in view["pages"])
    return dict(op="retain", ref=ref, visible=visible,
                after=page.get("mode", "raw" if full else "absent"),
                recovered=bool(visible and receipt["scope"]=="once" and
                               receipt["before"] in ("summary","absent")),
                source_available=bool(visible or full))
