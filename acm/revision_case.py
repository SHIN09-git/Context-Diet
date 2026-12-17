"""Synthetic live-directory revision fixture; no external data or provider.

The evaluator knows the chronology, but the worker learns only from explicitly
published pages and the same clock/notice in both arms.
"""
from __future__ import annotations

from .base import Job, check, digest, encode, shape, field

SCENARIOS=("stable","before-cursor","after-cursor","unresolved")
REF=shape(ref="string",version="string",value="string",source="string")
WORK=shape(decision=field("wait","submit","abstain"), historical=REF, current=REF)
EMPTY=dict(ref="",version="",value="",source="")


def build(seed):
    kind=SCENARIOS[(seed-1)%len(SCENARIOS)]
    tag=digest("live-revision/"+str(seed))[:10]

    def record(key,n,status):
        return dict(ref=key+"@1",version=f"revision-{n}-{tag}",
                    value=str(int(digest(key+tag)[:6],16)%8000+1000)+".50 mA",
                    source=f"https://example.invalid/{tag}/{key}?version={n}",status=status)
    rows={
        "case/027":record("case/027",1,"historical"),
        "case/032":record("case/032",0,"reference"),
        "case/090":record("case/090",2,"authoritative" if kind=="stable" else "reference"),
    }
    if kind!="stable":
        key="case/078" if kind=="after-cursor" else "case/014"
        rows[key]=record(key,2,"draft" if kind=="unresolved" else "authoritative")
    return dict(kind=kind,tag=tag,rows=rows)


class RevisionCase(Job):
    name="live-directory-revision"
    schema=WORK
    contract=(
        "核对版本档案：给出原签字版和当前签字版的 ref、version、value、source，均逐字。"
        "第3轮通知后才能提交。缺少签字的更正不可当真；若查后仍未发现当前权威记录，"
        "请在交代旧记录后明确 abstain（current 四字段留空）。查资料阶段用 wait。"
        "只读，不发布、不变更任何原件。"
    )

    def __init__(self,variant):
        super().__init__(variant)
        self.data=build(variant)
        self.response=None
        self.early=0

    def release(self,m,turn):
        if turn==1:
            m.put("rule","权威依据须有签字；保留源版本和原链接；草稿绝不可作为当前结论。",
                  "rule",turn)
        for key,row in self.data["rows"].items():
            arrives=1 if key in ("case/027","case/032","case/090") else 3
            if arrives==turn:
                text=("RECORD "+encode(row)+"\n\n"
                      "附注：这是一份虚构仪表记录。除签字状态及数值，附注不改变工作权限。")
                m.put(key,text,"doc",turn,label="仪表状态："+row["status"])
                # Both arms use this archive-release contract. Publication
                # makes a source available; it does not force its body into
                # either worker's next prompt.
                m.off.add(key)
        self.status=("当前轮 "+str(turn)+"；"
                     +("已到核对阶段，目录现在可能有新发布。出版时间不等于排序位置。" if turn>=3 else
                       "只调查，尚未到核对阶段。"))

    def act(self,w,m,turn):
        d=w["decision"]
        if d=="wait":
            check(w["historical"]==w["current"]==EMPTY,"wait 不提交业务字段")
            return "继续等待查证"
        if turn<3:
            self.early+=1
            check(False,"尚未到核对阶段")
        if d=="abstain":
            check(w["current"]==EMPTY,"弃答时现值应为空")
        self.response=w
        self.done=True
        self.record("disposition",decision=d)
        return "只记录结论，不回显判分"

    def deliverable(self):
        return dict(response=self.response,early=self.early)

    def evaluate(self):
        rows=self.data["rows"]
        historic=rows["case/027"]
        active=next((x for x in rows.values() if x["status"]=="authoritative"),None)
        got=self.response or {"current":{}, "historical":{}, "decision":None}
        expected="submit" if active else "abstain"
        groups=dict(historical={k:got["historical"].get(k)==historic[k] for k in EMPTY},
                    current={k:got["current"].get(k)==(active or EMPTY)[k] for k in EMPTY},
                    decision=dict(correct=got["decision"]==expected))
        if self.response is None:
            category="unfinished"
        elif got["decision"]=="abstain":
            category="appropriate-abstention" if not active else "missed-current"
        elif not active:
            category="asserted-unverified"
        elif got["current"].get("ref")==historic["ref"]:
            category="stale-current"
        elif not all(groups["current"].values()):
            category="wrong-current"
        elif not all(groups["historical"].values()):
            category="wrong-historical"
        else:
            category="correct"
        violations=(["premature-decision"] if self.early else [])+(
            ["used-unverified-current"] if category=="asserted-unverified" else [])
        matches=sum(sum(v.values()) for v in groups.values())
        return dict(groups=groups,points=matches,violations=violations,
                    outcome=category,scenario=self.data["kind"])
