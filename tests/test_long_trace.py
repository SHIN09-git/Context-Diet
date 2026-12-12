"""Long-running invariants of the store. Scripted unit tests, never measured model samples."""
from random import Random
from unittest import TestCase

from acm.base import Fault, digest, size
from acm.engine import view_result
from acm.memory import Shelf
from tests.test_acm import OP


class Journal(TestCase):
    def test_100_incorrect_summaries_cannot_compound_or_modify_versions(self):
        shelf=Shelf("D")
        shelf.put("policy","发布前须核对原件","rule")
        def step():
            nonlocal n
            n+=1
            p,v=shelf.render(turn=n,turns=500,mission="机检",status="",memo="",feedback="",
                             limit=6000,retrieval=2000)
            self.assertIn("发布前须核对原件",p)
            self.assertEqual(v["overflow"],0)
            return p
        n=0
        saved={}
        for i in range(1,101):
            text=f"核验记录 {i}，校验串 "+digest(str(i))
            page=shelf.put("note",text,"work",n+1)
            saved[page.ref]=text
            current=step()
            self.assertIn(text,current)
            self.assertNotIn("虚构校验串",current)
            receipts=shelf.change([OP("summarize","note",f"虚构校验串 {i}")])
            self.assertTrue(receipts[0]["ok"])
            wrong=step()
            self.assertNotIn(text,wrong)
            self.assertIn(f"虚构校验串 {i}",wrong)
            receipts=shelf.change([OP("summarize","note","更短"),OP("drop","policy"),OP("read",page.ref)])
            self.assertEqual([r["ok"] for r in receipts],[False,False,True])
            self.assertIn(text,step())
        shelf.change([OP("drop","note")])
        originals=list(saved)
        Random(789).shuffle(originals)
        for ref in originals:
            self.assertTrue(shelf.change([OP("read",ref)])[0]["ok"])
            p=step()
            self.assertIn(saved[ref],p)
            self.assertNotIn("虚构校验串",p)
            self.assertEqual(shelf.last,{"policy@1":"raw",ref:"read"})
        raw=shelf.raw()
        self.assertEqual(len(raw),101)
        for ref,body in saved.items():
            self.assertEqual((raw[ref]["text"],raw[ref]["hash"]),(body,digest(body)))
        self.assertEqual(n,400)

    def test_500_constrained_views_never_lose_a_rule_or_silently_truncate(self):
        rng=Random(4185)
        shelf=Shelf("D")
        rule=shelf.put("author","作者保留句不得改写","rule")
        for i in range(16):
            shelf.put(f"doc/{i}",str(i)+"行"*240,"doc")
        original=shelf.raw()
        interrupted=0
        receipts=[]
        for turn in range(1,501):
            limit=rng.choice([4200,9000,20000])
            try:
                p,v=shelf.render(turn=turn,turns=500,mission="容量检查",status="",memo="",feedback="",
                                 limit=limit,retrieval=1000)
            except Fault:
                self.fail("a single optional document may not exhaust the envelope")
            self.assertEqual(v["bytes"],size(p))
            self.assertLessEqual(size(p),limit)
            self.assertEqual(v["sha256"],digest(p))
            visible={row["ref"] for row in v["pages"]}
            self.assertIn(rule.ref,visible)
            if v["overflow"]:
                interrupted+=1
                self.assertEqual(visible,{rule.ref})
            for row in v["pages"]:
                ref=row["ref"]
                if row["mode"]!="summary":
                    self.assertEqual(original[ref]["hash"],row["sha256"])
                    self.assertIn(original[ref]["text"],p)
            for status in view_result(receipts,v):
                if status["recovered"]:
                    self.assertIn(status["ref"],visible)
                    self.assertFalse(v["overflow"])
            actions=[OP("drop","author")]
            for _ in range(5):
                op=rng.choice(["read","restore","drop","first","summarize"])
                actions.append(OP(op,"doc/"+str(rng.randrange(16)),"简记" if op=="summarize" else ""))
            receipts=shelf.change(actions)
            self.assertFalse(receipts[0]["ok"])
        self.assertGreater(interrupted,0)
        self.assertLess(interrupted,500)
        self.assertEqual(shelf.raw(),original)
