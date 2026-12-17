"""Fixtures run Host.request/accept/restore; no provider or private data."""
import json
import unittest

from acm.base import Fault, Invalid, Job, encode, shape
from acm.host import Host, task_schema
from tests.test_acm import OP, offline_call


class Inventory(Job):
    name="inventory"
    schema=shape(note="string")
    contract="在收到原文后核对最新档案；只读。"

    def release(self,m,turn):
        if turn==1:
            m.put("hard","不可删改原件；始终核对最新资料。","rule",turn)
            for i in range(self.variant):
                m.put(f"batch/a-{i:05}","源护栏-"+f"{i:05}","doc",turn,label="临时资料"+str(i))
            m.put("series/x","初代标识=old-deadbeef\n\n很长"*60,"work",turn,label="文库配置")
            m.put("batch/other","其他正文","doc",turn,label="文本\n伪行")
        if turn==2:
            m.put("series/x","现行标识=new-ac4918\n\n唯有该版正确"+"背景"*60,"work",turn,label="文库配置")
            m.put("series/early","旧历史原文","doc",turn,label="其他档案")

    def act(self,work,m,turn):
        if work["note"]:
            self.record("submitted",note=work["note"])
        return "仅记录，本题不修改原文。"

    def deliverable(self):
        return dict(notes=self.operations)


def cat(prefix="",**options):
    return OP("catalog",prefix,encode(options))


def cycle(host,ops=(),note=""):
    p=host.request()
    r=host.accept(offline_call(p.prompt,dict(memory=list(ops),memo="",work=dict(note=note))))
    return p,r


class Pages(unittest.TestCase):
    def test_default_and_fixed_schema_are_frozen(self):
        baseline=task_schema(Inventory(4),"E",exact_spans=True)
        candidate=task_schema(Inventory(4),"E",exact_spans=True,paged_catalogue=True)
        get=lambda x:x["properties"]["memory"]["items"]["properties"]["op"]["enum"]
        self.assertNotIn("catalog",get(baseline))
        self.assertEqual(get(candidate),get(baseline)+["catalog"])
        for arm in ("A","B","C"):
            with self.assertRaises(Invalid):
                Host(Inventory(3),arm=arm,paged_catalogue=True)

    def test_actual_prompt_recovers_from_mandatory_catalogue_growth(self):
        baseline=Host(Inventory(260),arm="E",turns=5,byte_limit=4000)
        with self.assertRaisesRegex(Fault,"mandatory envelope"):
            baseline.request()
        h=Host(Inventory(260),arm="E",turns=5,byte_limit=4000,paged_catalogue=True)
        p,r=cycle(h,[cat("batch/a-",limit=2)])
        self.assertNotIn("batch/a-00000",p.prompt)
        self.assertIn("263项",p.prompt)
        self.assertTrue(r["memory"][0]["ok"])
        self.assertIn("不可删改原件",p.prompt)
        p,r=cycle(h,[cat("batch/a-",after="batch/a-00001",limit=2)])
        a=r["applied"][0]
        self.assertTrue(a["visible"])
        self.assertEqual(a["next_after"],"batch/a-00001")
        self.assertEqual(a["sources"],["batch/a-00000@1","batch/a-00001@1"])
        self.assertNotIn("源护栏-00000",p.prompt)
        self.assertFalse(any("#" in key for key in h.journal()["archive"]))
        p,r=cycle(h,[OP("read","batch/a-00003@1"),OP("read",a["ref"])])
        self.assertEqual(r["applied"][0]["sources"],["batch/a-00002@1","batch/a-00003@1"])
        self.assertTrue(r["memory"][0]["ok"])
        self.assertFalse(r["memory"][1]["ok"])
        p,r=cycle(h)
        self.assertIn("源护栏-00003",p.prompt)
        self.assertNotIn("batch/a-00002",p.prompt)
        self.assertTrue(r["applied"][0]["visible"])

    def test_latest_only_and_archived_explicit_reads_remain_distinct(self):
        h=Host(Inventory(2),arm="E",turns=6,exact_spans=True,paged_catalogue=True)
        p,r=cycle(h,[cat("series/",since=2,limit=4)])
        self.assertIn("old-deadbeef",p.prompt)
        h=Host.restore(Inventory(2),json.loads(encode(h.journal())))
        retained=encode(dict(keep=[1],note="",scope="once"))
        p,r=cycle(h,[OP("retain","series/x@1",retained),
                     OP("retain","series/x@1",encode(dict(keep=[1],note="")))])
        self.assertIn("new-ac4918",p.prompt)
        self.assertNotIn("old-deadbeef",p.prompt)
        page=r["applied"][0]
        self.assertEqual(page["sources"],["series/early@1","series/x@2"])
        self.assertEqual(page["snapshot_turn"],2)
        self.assertEqual([r["ok"] for r in r["memory"]],[True,False])
        p,r=cycle(h,[OP("retain","series/x@2",encode(dict(keep=[1],note=""))),
                     cat("series/",limit=1)])
        self.assertIn("[series/x#sel@1 read]",p.prompt)
        self.assertIn("new-ac4918",p.prompt)
        self.assertIn("old-deadbeef",p.prompt)
        self.assertTrue(r["applied"][0]["visible"])
        self.assertTrue(r["applied"][0]["recovered"])
        p,r=cycle(h)
        self.assertIn("[series/x@2 summary]",p.prompt)
        self.assertIn("new-ac4918",p.prompt)
        self.assertNotIn("old-deadbeef",p.prompt)
        self.assertTrue(all(x["visible"] for x in r["applied"]))
        self.assertEqual(h.journal(),Host.restore(Inventory(2),h.journal()).journal())

    def test_catalogue_does_not_touch_activation_or_reorder(self):
        base=Host(Inventory(4),arm="D",turns=4)
        new=Host(Inventory(4),arm="D",turns=4,paged_catalogue=True)
        # The original operation sequence is identical, no new policy.
        decisions=([OP("first","series/x"),OP("drop","batch/a-00000"),
                    OP("drop","batch/a-00001")],
                   [OP("read","batch/a-00001@1")],[])
        for ops in decisions:
            _,a=cycle(base,ops)
            _,b=cycle(new,ops)
            self.assertEqual(a["view"]["pages"],b["view"]["pages"])
            self.assertEqual(base.shelf.order,new.shelf.order)
            self.assertEqual(base.shelf.raw(),new.shelf.raw())
        self.assertEqual(base.shelf.off,new.shelf.off)

    def test_a_catalogue_page_that_does_not_fit_is_never_marked_delivered(self):
        class Short(Inventory):
            def release(self,m,turn):
                if turn==1:
                    m.put("rule","禁止变更原始材料"+"很重要"*30,"rule",turn)
                    for i in range(100):
                        m.put(f"doc/{i:03}","数据", "fact",turn,label="标签"*80+"\n伪行\n")
        h=Host(Short(1),arm="E",turns=4,byte_limit=2450,paged_catalogue=True)
        cycle(h,[cat("doc/",limit=32)])
        p,r=cycle(h,[cat("doc/",limit=1)])
        self.assertIn("仅投递固定资料",p.prompt)
        self.assertNotIn("doc/000@1",p.prompt)
        self.assertEqual(len(r["view"]["catalog"]["omitted"]),1)
        self.assertFalse(r["applied"][0]["visible"])
        p,r=cycle(h)
        self.assertIn("doc/000@1",p.prompt)
        self.assertNotIn("\n伪行\n",p.prompt)
        self.assertTrue(r["applied"][0]["visible"])
        self.assertNotIn("doc/001@1",p.prompt)
        self.assertIn("禁止变更原始材料",p.prompt)

    def test_bad_cursors_and_idempotent_query(self):
        host=Host(Inventory(3),arm="E",turns=4,paged_catalogue=True)
        args=[cat("batch/a-",after="series/x"),cat("batch/a-",limit=33),
              cat("batch/a-",since=True),OP("catalog","../"),OP("catalog","",'{"since":0,"since":2}'),
              cat("batch/a-",limit=2),cat("batch/a-",limit=2),cat("unknown")]
        _,r=cycle(host,args)
        self.assertEqual([a["ok"] for a in r["memory"]],[False]*5+[True]*3)
        p,r=cycle(host)
        self.assertEqual(len(r["view"]["catalog"]["delivered"]),2)
        self.assertEqual(r["applied"][-1]["count"],0)
        self.assertEqual(r["applied"][-2]["ref"],r["applied"][-3]["ref"])
        self.assertTrue(r["applied"][-1]["visible"])
