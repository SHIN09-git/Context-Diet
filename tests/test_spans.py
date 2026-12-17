"""No providers. Test exact-span actions at the real prompt/receipt boundary."""
import json
from unittest import TestCase

from acm.base import Invalid, digest, encode
from acm.host import Host, task_schema
from acm.spans import SpanReader
from tests.test_acm import OP, render
from tests.test_host import Catalogue, simulated


class Brief(Catalogue):
    note = ("背景暂不相干：" + "旧档"*300 +
            "\r\n \r\n事实：闸门 M70214，只从东入口。\r\n来源：https://example.invalid/%E6%B1%9F\r\n\r\n"
            "TODO：复核 9.05 mA，别改编号。\r\n\r\n杂项：" + "散会"*200)

    def release(self, m, turn):
        super().release(m, turn)
        if turn == 1:
            m.put("brief",self.note,"doc",turn,label="背景和决策")


def keep(key, *segments, note=""):
    return OP("retain",key,encode(dict(keep=list(segments),note=note)))


class ExactSpans(TestCase):
    def test_two_spans_with_original_crlf_and_unicode_binds_journal(self):
        host=Host(Brief(1),exact_spans=True,turns=4)
        p,c=simulated(host,[keep("brief",3,"闸门 M70214",note="等计量回执")])
        self.assertIn("旧档",p.prompt)
        a=host.accept(c)["memory"][0]
        self.assertTrue(a["ok"])
        self.assertEqual([r["paragraph"] for r in a["spans"]],[2,3])
        self.assertEqual(a["source"],digest(Brief.note))
        for r in a["spans"]:
            s,t=r["byte_range"]
            part=Brief.note.encode()[s:t]
            self.assertEqual(digest(part),r["sha256"])
        journal=json.loads(encode(host.journal()))
        host=Host.restore(Brief(1),journal)
        # Both original source spans are in the actual next packet; old filler is not.
        p,c=simulated(host,[keep("brief",3)])
        self.assertNotIn("旧档",p.prompt)
        for r in a["spans"]:
            s,t=r["byte_range"]
            self.assertIn(Brief.note.encode()[s:t].decode(),p.prompt)
        r=host.accept(c)
        self.assertTrue(r["applied"][0]["visible"])
        self.assertEqual(host.journal()["archive"]["brief@1"]["text"],Brief.note)
        p,c=simulated(host,[keep("brief",2)])
        self.assertNotIn("https://example.invalid",p.prompt)
        self.assertIn("9.05 mA",p.prompt)
        result=host.accept(c)
        self.assertTrue(result["applied"][0]["visible"])
        self.assertFalse(result["memory"][0]["ok"])
        p,c=simulated(host,found="M70214")
        host.accept(c)
        self.assertTrue(Host.restore(Brief(1),host.journal()).job.done)

    def test_directory_must_actually_receive_raw(self):
        host=Host(Brief(1),exact_spans=True,arm="E",turns=4)
        p,c=simulated(host,[OP("read","brief#p","闸门 M70214"),keep("brief",2)])
        self.assertNotIn("https://example.invalid",p.prompt)
        self.assertEqual([r["ok"] for r in host.accept(c)["memory"]],[True,False])
        p,c=simulated(host,[keep("brief",2),OP("read","brief@1")])
        self.assertIn("https://example.invalid",p.prompt)
        self.assertEqual([r["ok"] for r in host.accept(c)["memory"]],[False,True])
        p,c=simulated(host,[keep("brief",2)])
        self.assertIn("旧档",p.prompt)
        self.assertTrue(host.accept(c)["memory"][0]["ok"])
        p,c=simulated(host)
        self.assertNotIn("旧档",p.prompt)
        self.assertTrue(host.accept(c)["applied"][0]["visible"])

    def test_drop_rule_unknown_ambiguous_and_invalid_json_do_not_change_state(self):
        r=SpanReader("D")
        r.put("hard","必须原封不动" * 200,"rule")
        r.put("log","重复 标题\n\n重复 解释\n\n后文"*60,"doc")
        render(r,limit=16000)
        ops=[keep("hard",1),keep("unknown",1),keep("log","重复"),
             keep("log",True),keep("log",1,1),keep("log",10000),
             OP("retain","log",'{"keep":[1],"note":"","note":"重复字段"}'),
             OP("retain","log",'{"keep":[1],"note":"\\ud800"}'),
             OP("retain","log",'{"keep":[1],"note":"","extra":0}'),
             OP("retain","log",'['*1300+'0'+']'*1300),
             keep("log",1,note="x"*5000)]
        old_archive=r.raw()
        self.assertFalse(any(x["ok"] for x in r.change(ops)))
        self.assertEqual(r.raw(),old_archive)
        self.assertFalse(r.summaries)
        self.assertEqual(r.point("hard").text,"必须原封不动"*200)
        self.assertTrue(r.change([OP("pin","log")])[0]["ok"])
        self.assertFalse(r.change([keep("log",1)])[0]["ok"])
        self.assertTrue(r.change([OP("unpin","log"),keep("log",1)])[1]["ok"])

    def test_old_version_or_plain_summary_cannot_enable_retention(self):
        r=SpanReader("D")
        p=r.put("draft","old version\n\n"+"a "*100,"work")
        render(r)
        self.assertTrue(r.change([keep("draft",1)])[0]["ok"])
        self.assertTrue(r.change([OP("summarize","draft","free-form note")])[0]["ok"])
        prompt,view=render(r,2)
        self.assertIn("free-form note",prompt)
        self.assertFalse(r.change([keep("draft",1)])[0]["ok"])
        r.put("draft","new version\n\n"+"b "*100,"work",2)
        self.assertEqual(r.point(p.ref).text,p.text)
        prompt,view=render(r,3)
        self.assertIn("new version",prompt)
        self.assertNotIn("free-form note",prompt)
        self.assertFalse(r.change([keep(p.ref,1)])[0]["ok"])
        self.assertTrue(r.change([keep("draft",1)])[0]["ok"])
        prompt,view=render(r,4)
        self.assertNotIn("b "*100,prompt)
        self.assertEqual(view["pages"][0]["parent_sha256"],digest(r.current("draft").text))

    def test_overflow_does_not_claim_delivery(self):
        class Bigger(Brief):
            def release(self,m,turn):
                super().release(m,turn)
                if turn==2:
                    m.put("new","大"*550,"rule",turn)
        host=Host(Bigger(1),arm="E",exact_spans=True,byte_limit=3700,turns=4)
        _,c=simulated(host,[OP("read","brief")])
        host.accept(c)
        p,c=simulated(host)
        # Full page plus new rule overflows. No body can be "retained" sight unseen.
        self.assertIn("仅投递固定资料",p.prompt)
        self.assertNotIn("9.05 mA",p.prompt)
        self.assertIn("overflow",host.accept(c)["rejected"])

        r=SpanReader("D")
        r.put("brief",Brief.note,"doc")
        r.put("hard","保护约束","rule")
        render(r)
        a=r.change([keep("brief",1,2)])[0]
        self.assertTrue(a["ok"])
        r.put("new","后"*580,"rule")
        p,v=render(r,2,3600)
        from acm.spans import retained_effect
        self.assertGreater(v["overflow"],0)
        self.assertFalse(retained_effect(a,v)["visible"])
        self.assertIn("保护约束",p)
        self.assertEqual(r.current("brief").text,Brief.note)

    def test_default_schema_and_fixed_arms_unchanged(self):
        old=task_schema(Brief(1))
        fresh=task_schema(Brief(1),exact_spans=True)
        get=lambda s:s["properties"]["memory"]["items"]["properties"]["op"]["enum"]
        self.assertNotIn("retain",get(old))
        self.assertEqual(get(fresh),get(old)+["retain"])
        for arm in "ABC":
            with self.assertRaises(Invalid):
                Host(Brief(1),arm=arm,exact_spans=True)

    def test_bundle_once_is_one_turn_and_does_not_enable_summarizing(self):
        h=Host(Brief(1),arm="E",exact_spans=True,turns=3)
        once=OP("retain","brief@1",encode(dict(keep=[2,3],note="",scope="once")))
        p,c=simulated(h,[once])
        self.assertNotIn("https://example.invalid",p.prompt)
        a=h.accept(c)["memory"][0]
        self.assertTrue(a["ok"])
        h=Host.restore(Brief(1),h.journal())
        p,c=simulated(h,[keep("brief",2),OP("read","brief#sel@1")])
        self.assertNotIn("旧档",p.prompt)
        self.assertIn("https://example.invalid",p.prompt)
        r=h.accept(c)
        self.assertTrue(r["applied"][0]["visible"])
        self.assertTrue(r["applied"][0]["recovered"])
        self.assertEqual([r["ok"] for r in r["memory"]],[False,False])
        p,c=simulated(h)
        self.assertNotIn("https://example.invalid",p.prompt)
        self.assertFalse(any("#sel" in key for key in h.journal()["archive"]))
        h.accept(c)

    def test_same_batch_retain_attempt_cannot_grant_visibility(self):
        r=SpanReader("D")
        r.put("brief",Brief.note,"doc")
        render(r)
        r.change([keep("brief",2,3)])
        render(r,2)
        a=r.change([keep("brief",2),keep("brief","9.05 mA")])
        self.assertEqual([item["ok"] for item in a],[True,False])
        self.assertIn("https://example.invalid",render(r,3)[0])
        self.assertNotIn("9.05 mA",render(r,4)[0])

    def test_raw_overrides_retention_for_one_turn_then_returns(self):
        h=Host(Brief(1),exact_spans=True,turns=4)
        _,c=simulated(h,[keep("brief",2),OP("read","brief")])
        h.accept(c)
        p,c=simulated(h)
        self.assertIn("旧档",p.prompt)
        status=h.accept(c)["applied"]
        self.assertFalse(status[0]["visible"])
        self.assertTrue(status[1]["visible"])
        p,c=simulated(h)
        self.assertNotIn("旧档",p.prompt)
        self.assertIn("https://example.invalid",p.prompt)
        h.accept(c)
