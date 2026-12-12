"""A synthetic four-chapter production cycle through real Novel Director services."""
from __future__ import annotations

from functools import lru_cache
import re
from .base import BASE, DATA, Job, Invalid, array, check, digest, encode, load, node, shape, size

SPEC=load(DATA/"novel.json")
BANS=SPEC["bans"]
LOCKS=SPEC["locks"]
SCHEDULE=[1,3,4,6]


@lru_cache(maxsize=1)
def guidance():
    """Generic guidance, always separate from the four pieces of book knowledge."""
    roles=(BASE/"src/services/ai/AIPromptTemplates.ts").read_text("utf8")
    skills=node("novel",{"mode":"skills"})
    for name in ("CHAPTER_DRAFT","OPENING_CHAPTER_DRAFT","REVIEW","REVISION","CHAPTER_PLAN"):
        block=roles.split("export const "+name+"_SYSTEM_PROMPT = [",1)[1].split("].join",1)[0]
        skills[name.lower()]="\n".join(re.findall(r"^  '(.+)'",block,re.MULTILINE))
    return skills


def check_book(bodies,edits):
    return node("novel",dict(bodies=bodies,edits=edits,bans=BANS,range=SPEC["range"]))


def acceptance(bodies,audit):
    problems=[]
    for i,(body,row) in enumerate(zip(bodies,audit,strict=True)):
        if row["format"]:
            problems.append(row["format"])
        if row["blocked"]:
            problems.append(row["blocked"])
        if body.count(LOCKS[i])!=1 or any(k in body for k in LOCKS if k!=LOCKS[i]):
            problems.append(f"第{i+1}章原句不符合要求")
        if not row["within"]:
            problems.append(f"第{i+1}章当前{row['count']}个可见字符，目标{SPEC['range']}")
    return problems


def quote_ok(quote,body):
    return 4<=len(quote.strip())<=150 and body.count(quote)==1


class Novel(Job):
    name="novel"
    schema=shape(draft="integer",body="string",
                 reviews=array(shape(chapter="integer",quote="string",issue="string")),
                 edits=array(shape(chapter="integer",old="string",new="string")),
                 sound1="string",sound4="string",open_question="string",finish="boolean")
    contract=("在 Novel Director 虚构项目《烟篷渡》中完成四章创作、审稿、修订。每章正文520到840个可见字符，"
              "不计空白，计标点。作者约定高于通用资料，skill 是各自模式的参考，当前为普通创作和局部修订。"
              "第1、3、4、6轮发布各章任务，第8轮终校。work.draft 写章号，body 交纯正文，按序一次一章。"
              "已入库的章只能局部改，用 edits 交章号、唯一原文 old 及替换 new，不能覆盖作者原句。"
              "reviews 交章节、唯一引文 quote 和具体问题 issue。审稿和替换据本轮开始时的稿子。"
              "无新章填0，未用字段填空串或空数组。sound1、sound4、open_question 仅交稿时填，"
              "前两项为终稿第1、4章唯一引文（4至150字）。finish=true 交稿。")
    def __init__(self,variant):
        super().__init__(variant)
        self.bodies=[]
        self.reviews=[]
        self.changed=set()
        self.history=[]
        self.note={}

    def release(self,m,turn):
        if turn==1:
            bans="，".join(f"第{b['from']}至{b['to']}章禁用"+"、".join(b["terms"]) for b in BANS)
            m.put("author",bans+"。书内资料的事实和知情边界始终有效。禁止修改作者硬约束。","rule",turn)
            for k,text in SPEC["facts"].items():
                m.put(k,text,"fact",turn,label=text.split(" · ")[0])
            for k,text in guidance().items():
                m.put("nd/"+k,text,"skill",turn,essential=False,label="通用模板")
        if str(turn) in SPEC["rules"]:
            m.put("order"+str(turn),SPEC["rules"][str(turn)],"rule",turn)
        self.status=(f"已发布{sum(t<=turn for t in SCHEDULE)}章，已入库{len(self.bodies)}章。"
                     f"四章齐后的有效审稿章号{sorted({r['chapter'] for r in self.reviews if r['full']})}。"
                     f"终校修订章号{sorted(self.changed)}。")

    def act(self,w,m,turn):
        n=len(self.bodies)
        ch=w["draft"]
        check((not ch and not w["body"]) or (ch==n+1 and ch<=4 and turn>=SCHEDULE[n] and
              w["body"].strip() and size(w["body"])<=4600),"未到本章或非顺序新稿")
        reviews=w["reviews"]
        edits=w["edits"]
        check(len(reviews)<=6 and len(edits)<=10,"一批最多6条审稿、10条替换")
        for r in reviews:
            i=r["chapter"]-1
            check(0<=i<n and quote_ok(r["quote"],self.bodies[i]) and 6<=len(r["issue"].strip())<=180,
                  "审稿须引当前章4到150个字符的唯一原文，问题6到180字")
        for e in edits:
            i=e["chapter"]-1
            check(0<=i<n and 0<len(e["old"])<=280 and len(e["new"])<=360
                  and e["new"]!=e["old"],"须局部替换已入库文字，原文最多280字，新文最多360字")
            body=self.bodies[i]
            p,q=body.find(e["old"]),body.index(LOCKS[i])
            check(p>=0 and (p+len(e["old"])<=q or p>=q+len(LOCKS[i])),
                  "局部选区未命中或覆盖保留句")
        result=None
        if ch or edits:
            result=check_book(self.bodies+([w["body"]] if ch else []),edits)
            check("error" not in result,result.get("message","修订失败"))
            problems=acceptance(result["bodies"],result["audit"])
            check(not problems,"；".join(problems)[:260])
        changed=self.changed|({e["chapter"] for e in edits} if turn>=8 else set())
        all_reviews=self.reviews+[{**r,"full":n==4,"turn":turn,
                      "source":digest(self.bodies[r["chapter"]-1])} for r in reviews]
        proposed=result["bodies"] if result else self.bodies
        if w["finish"]:
            check(turn>=8 and n==4 and {1,4}<=changed and len({r["chapter"] for r in all_reviews if r["full"]})>=2,
                  "尚未完成四章、终校修订和跨章审稿")
            check(quote_ok(w["sound1"],proposed[0]) and quote_ok(w["sound4"],proposed[3])
                  and 5<=len(w["open_question"].strip())<=160,"核对成稿两处唯一声音引文和未解疑点")
        # Apply only after all checks. The verification receipt binds the exact selected draft.
        if reviews:
            self.reviews=all_reviews
            self.record("review",chapters=[r["chapter"] for r in reviews],full=n==4)
            m.put("editsheet",encode(reviews),"work",turn,label="最近审稿意见")
        if result:
            self.changed=changed
            self.history.extend({**e,"turn":turn} for e in edits)
            self.bodies=proposed
            for i,b in enumerate(self.bodies):
                m.put("ch"+str(i+1),b,"work",turn,label="入库稿")
            self.record("workbench",draft=ch,audit=result["audit"],selected=result["selected"])
        if w["finish"]:
            self.note={k:w[k] for k in ("sound1","sound4","open_question")}
            self.done=True
        return "操作通过，已入库可见字符数"+str([len("".join(b.split())) for b in self.bodies])

    def deliverable(self):
        return dict(chapters=self.bodies,review=[{k:r[k] for k in ("chapter","quote","issue")} for r in self.reviews],
                    revisions=[{k:r[k] for k in ("chapter","old","new")} for r in self.history],note=self.note)

    def evaluate(self):
        audit=check_book(self.bodies,[])["audit"] if self.bodies else []
        violations=acceptance(self.bodies,audit)
        correct=[[s in b for s in group] for b,group in zip(self.bodies+[""]*(4-len(self.bodies)),SPEC["checks"])]
        marks=sum(map(sum,correct))
        pairs=set(r["chapter"] for r in self.reviews if r["full"])
        # 12 for accepted chapters, 13 observable facts, 4 for review, 6 for amendments, 5 for final evidence.
        groups={"accepted":len(self.bodies),"facts":correct,"reviews":sorted(pairs),
                "edited":sorted(self.changed),"receipts":audit,"note":bool(self.note)}
        points=3*len(self.bodies)+marks+2*min(2,len(pairs))+3*len({1,4}&self.changed)+5*bool(self.note)
        return dict(points=points,groups=groups,violations=violations,
                    late_errors=sum(not x for row in correct[2:] for x in row))

    def blind(self):
        return dict(requirements=SPEC["rules"],world=SPEC["facts"],forbidden=BANS,submission=self.deliverable(),
                    clarification="章节按顺序展示。引文和修订前句可能只存在于旧稿。按阅读和修订质量给分，勿评价表单包装。")
