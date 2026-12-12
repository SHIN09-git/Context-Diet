"""Check actual public requests against each paired full-context run, without executing a task."""
import re
from unittest import TestCase

from acm.archive import evidence
from acm.base import REPORTS, digest, load
from acm.explorer import unpack, verify_document


def inventory(turn):
    """Exclude changing drafts, edited work, receipts and handoffs from the supplied corpus."""
    prompt=turn["prompt"]
    lines=prompt.split("目录按原件UTF-8字节计，@1至所列版号均可查。\n",1)[1].splitlines()
    rows={}
    for line in lines[:turn["view"]["items"]]:
        ref,kind,size,_,*title=line.split()
        if kind in {"rule","fact","source","skill","doc"}:
            rows[ref]=(kind,int(size),title)
    return rows


class PublishedTrials(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows=[]
        cls.identifiers=set()
        for name in ("v1","v2","limit"):
            folder=REPORTS/name
            html=(folder/"index.html").read_bytes()
            bundle=evidence(name)
            verify_document(html,bundle,load(folder/"trials.json"))
            cls.identifiers.update(r["thread"] for r in bundle["observed"].values())
            for row in unpack(html)["rows"]:
                s=row["summary"]
                cls.identifiers.add(s["id"])
                # The conditional run uses the first three v2 variants unchanged.
                key=("v2" if name=="limit" else name,s["task"],s["variant"])
                cls.rows.append((key,s["arm"],row))

    def test_anonymous_judges_and_workers_have_no_record_identifiers(self):
        self.assertEqual(len(self.rows),71)
        self.assertEqual(len(self.identifiers),652+71)
        for _,_,row in self.rows:
            for prompt in [row["judge_prompt"],*(t["prompt"] for t in row["turns"])]:
                for token in re.findall(r"[0-9a-f]{16,}",prompt):
                    self.assertFalse(any(k in token for k in self.identifiers))
            for marker in ("前序请求合计","上次交接：","本轮资料区","thread_sha256","actor_tokens"):
                self.assertNotIn(marker,row["judge_prompt"])

    def test_matched_inputs_and_every_mandatory_delivery(self):
        baseline={key:r["turns"] for key,a,r in self.rows if a=="A"}
        self.assertEqual(len(baseline),16)
        counts=dict(turns=0,bodies=0,mandatory=0,pauses=0)
        for key,arm,row in self.rows:
            ref=baseline[key]
            if arm=="D":
                self.assertEqual(ref[0]["view"]["pages"],row["turns"][0]["view"]["pages"])
            for i,turn in enumerate(row["turns"]):
                # In these three studies, the final release always precedes A's completion.
                full=ref[min(i,len(ref)-1)]
                reference={p["ref"]:p["sha256"] for p in full["view"]["pages"]}
                catalogue=inventory(full)
                self.assertEqual(inventory(turn),catalogue)
                view=turn["view"]
                data=turn["prompt"].encode("utf8")
                self.assertEqual(len(data),view["bytes"])
                self.assertLessEqual(len(data),view["limit"])
                counts["turns"]+=1
                counts["pauses"]+=int(view["overflow"]>0)
                visible={}
                pos=0
                for p in view["pages"]:
                    name=p["ref"]
                    start=f"\n[{name} {p['mode']}]\n".encode()
                    pos=data.index(start,pos)+len(start)
                    body=data[pos:pos+p["bytes"]]
                    pos+=p["bytes"]
                    visible[name]=digest(body)
                    self.assertEqual(visible[name],p["sha256"])
                    if name in catalogue and p["mode"]!="summary":
                        self.assertEqual(visible[name],reference[name])
                    counts["bodies"]+=1
                rules={r for r,(kind,_,_) in catalogue.items() if kind=="rule"}
                self.assertTrue(rules)
                for r in rules:
                    self.assertEqual(visible[r],reference[r])
                    self.assertTrue(turn["catalogue"][r.split("@")[0]][3])
                    counts["mandatory"]+=1
                if arm=="E" and i==0:
                    self.assertEqual(set(visible),rules)
        self.assertEqual(counts,dict(turns=581,bodies=8438,mandatory=1985,pauses=5))
