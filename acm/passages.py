"""An optional, literal, one-turn read for the reusable host. No study imports this code."""
from dataclasses import replace
import re

from .base import check, digest, size
from .dispatch import Directory
from .memory import Shelf


def paragraph(text, needle):
    """Return the unique blank-line-delimited block containing a user-chosen literal."""
    check(needle.strip() and size(needle)<=120,"段落定位词应为 1 至 120 字节的原文")
    start=0
    found=None
    for number,sep in enumerate(re.finditer(r"\r?\n(?:[ \t]*\r?\n)+|\Z",text),1):
        end=sep.start()
        if text.find(needle,start,end)>=0:
            check(found is None,"多个段落命中，请补充定位原文")
            found=(number,start,end)
        start=sep.end()
    check(found is not None,"该版没有匹配的段落")
    return found


class Reader(Shelf):
    """Resolve slices before rendering but never publish derived pages into the archive."""
    def __init__(self,arm):
        super().__init__(arm)
        self._slices={}

    def _one(self,op,key,text):
        if op!="read" or not key.endswith("#p"):
            return super()._one(op,key,text)
        original=self.point(key[:-2])
        n,start,stop=paragraph(original.text,text)
        body=original.text[start:stop]
        offset=size(original.text[:start])
        # '#' is forbidden in real page keys. A passage never replaces a complete
        # source, even when its parent is a rule or has been summarized or pinned.
        part=replace(original,key=f"{original.key}#p{n}",kind="doc",text=body)
        self._slices[part.ref]=part
        if part.ref not in self.temporary:
            self.temporary.append(part.ref)
        return dict(ref=part.ref,before=self.last.get(part.ref,"absent"),source=digest(body),
                    parent=original.ref,parent_sha256=digest(original.text),
                    byte_range=[offset,offset+size(body)])

    def render(self,**kwargs):
        check(self._slices.keys().isdisjoint(self.pages),"derived key collision")
        pending=self._slices
        self.pages.update(pending)
        try:
            result=super().render(**kwargs)
        finally:
            for ref in pending:
                self.pages.pop(ref)
        self._slices={}
        return result


class DirectoryReader(Directory,Reader):
    """Keep the directory-first release policy and the same read interface."""
