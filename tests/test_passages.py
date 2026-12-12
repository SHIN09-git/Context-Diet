"""Fixtures for host-only passage reads and a separate offline input comparison."""
import unittest
from acm.base import Invalid, REPORTS, digest, load
from acm.capacity import analyze
from acm.host import Host
from acm.passages import Reader, paragraph
from tests.test_acm import OP,render
from tests.test_host import Catalogue,simulated


class Exhibit(Catalogue):
    def release(self,m,turn):
        super().release(m,turn)
        if turn==1:
            m.put("notes","首段无关\r\n \r\n蓝釉 M70214\r\n复核印记 鸭青\r\n\r\n末段无关","doc",turn)


class Passages(unittest.TestCase):
    def test_only_selected_block_visible_on_next_turn_and_replay(self):
        h=Host(Exhibit(1),arm="E",turns=3)
        p,c=simulated(h,[OP("read","notes@1#p","蓝釉")])
        self.assertIn("#p",p.schema["properties"]["memory"]["items"]["properties"]["text"]["description"])
        self.assertNotIn("蓝釉",p.prompt)
        receipt=h.accept(c)["memory"][0]
        original=h.journal()["archive"][receipt["parent"]]["text"].encode()
        start,stop=receipt["byte_range"]
        self.assertEqual(receipt["parent_sha256"],digest(original))
        self.assertEqual(original[start:stop].decode(),"蓝釉 M70214\r\n复核印记 鸭青")
        h=Host.restore(Exhibit(1),h.journal())
        p,c=simulated(h)
        self.assertIn("蓝釉 M70214\r\n复核印记 鸭青",p.prompt)
        self.assertNotIn("无关",p.prompt)
        self.assertTrue(h.accept(c)["applied"][0]["visible"])
        p,c=simulated(h)
        self.assertNotIn("鸭青",p.prompt)
        h.accept(c)
        self.assertFalse(any("#p" in key for key in h.journal()["archive"]))
        self.assertTrue(Host.restore(Exhibit(1),h.journal()).finished)

    def test_bounded_overflow_defers_work_and_preserves_original(self):
        class Large(Catalogue):
            def release(self,m,turn):
                super().release(m,turn)
                if turn==1:
                    m.put("archive","编号 Q"+"长"*5000+"\n\n摘录 M70214","fact",turn)
        h=Host(Large(1),arm="E",turns=3,byte_limit=4000)
        _,c=simulated(h,[OP("read","archive#p","编号 Q")])
        h.accept(c)
        p,c=simulated(h,[OP("read","archive#p","摘录")],found="M70214")
        self.assertNotIn("编号 Q",p.prompt)
        self.assertIn("不允许更改藏品编号",p.prompt)
        r=h.accept(c)
        self.assertIn("overflow",r["rejected"])
        self.assertFalse(r["applied"][0]["visible"])
        self.assertFalse(h.job.done)
        p,c=simulated(h,found="M70214")
        self.assertIn("摘录 M70214",p.prompt)
        self.assertTrue(h.accept(c)["applied"][0]["visible"])
        self.assertTrue(Host.restore(Large(1),h.journal()).job.done)

    def test_old_version_no_automatic_match_or_persistent_copy(self):
        for arm in "ABCD":
            shelf=Reader(arm)
            shelf.put("article","旧前言\n\n旧记录\n签名\n\n无关","work")
            shelf.put("article","当前版本","work")
            old=shelf.raw()
            ops=shelf.change([OP("read","article#p","旧记录"),OP("read","article@1#p","旧记录"),
                              OP("read","article@3#p","旧记录"),OP("read","article@1#p","旧记录")])
            self.assertEqual([False,True,False,True],[op["ok"] for op in ops])
            self.assertEqual(len(shelf._search("签名","")),1)
            p,v=render(shelf)
            self.assertEqual(p.count("旧记录\n签名"),1)
            self.assertIn("当前版本",p)
            self.assertNotIn("无关",p)
            self.assertEqual(v["lookups"],["article#p2@1"])
            self.assertEqual(shelf.raw(),old)
            self.assertNotIn("签名",render(shelf,turn=2)[0])

    def test_ambiguous_unpublished_and_empty_locators(self):
        for needle in ["同名","未知","   ","段"*41]:
            with self.assertRaises(Invalid):
                paragraph("第一 同名\n\n末段 同名",needle)
        r=Reader("D")
        r.put("rule","硬约束不准删除","rule")
        self.assertFalse(any(x["ok"] for x in r.change(
            [OP("read","future#p","a"),OP("drop","rule#p","硬约束")])))
        self.assertIn("硬约束不准删除",render(r)[0])

    @unittest.skipUnless((REPORTS/"limit"/"passages.json").exists(),"optional archived diagnostic")
    def test_every_scoped_query_in_limit_archive(self):
        data=analyze()
        self.assertEqual(data,load(REPORTS/"limit"/"passages.json"))
        self.assertEqual(data["unscoped"],5)
        checks=[check for example in data["examples"] for check in example["checks"]]
        self.assertEqual(len(checks),20)
        self.assertTrue(all(x["alternative_delivered"] and not x["original_includes_block"] for x in checks))
        self.assertTrue(all(r["alternative_bytes"]<=r["limit"] and not r["overflow"] for r in data["examples"]))
