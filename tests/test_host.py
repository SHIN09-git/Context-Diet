"""Host contract checks with deterministic in-memory fixtures only."""
from copy import deepcopy
import json
import unittest

from acm.base import Job, Invalid, Fault, check, digest, encode, fingerprint, shape
from acm.code import Code
from acm.host import CompatibleCode, Host, task_schema
from acm.novel import Novel
from acm.ledger import Ledger
from tests.test_acm import OP,offline_call,NPM
from tests.support.reference import reference


class Catalogue(Job):
    name="catalogue"
    schema=shape(found="string")
    contract="核对展品编号。"
    def release(self,m,turn):
        if turn==1:
            m.put("hard","不允许更改藏品编号","rule",turn)
            m.put("inventory","瓷盘原编号 M70214 ，左下有一处残缺。","fact",turn)
            m.put("advice","馆藏说明撰写建议","skill",turn)
    def act(self,w,m,turn):
        if w["found"]:
            check(w["found"]=="M70214","未核对")
            self.done=True
        return "已核对" if self.done else "等待核对"
    def deliverable(self):
        return dict(complete=self.done)


def simulated(host,actions=None,found=""):
    p=host.request()
    reply=dict(memory=actions or [],memo="",work=dict(found=found))
    return p,offline_call(p.prompt,reply)


class Transfer(unittest.TestCase):
    def test_reject_out_of_contract_work_before_memory_or_business_changes(self):
        class Limited(Catalogue):
            schema=shape(found={"type":"string","maxLength":2})
        h=Host(Limited(1))
        _,call=simulated(h,[OP("drop","advice")],found="M70214")
        with self.assertRaisesRegex(Invalid,"schema bounds"):
            h.accept(call)
        self.assertFalse(h.job.done)
        self.assertFalse(h.shelf.off)
        self.assertTrue(h.journal()["failed"])

    def test_nested_bounds_and_unsupported_contracts(self):
        class Nested(Catalogue):
            schema=shape(found={"type":"array","minItems":1,"maxItems":2,
                                "items":{"type":"integer","minimum":-5,"maximum":5}})
            def act(self,w,m,turn):
                self.done=True
                return "done"
        for v in ([],[1,2,3],[-6],[0,6]):
            h=Host(Nested(1))
            _,call=simulated(h,found=v)
            with self.assertRaisesRegex(Invalid,"schema bounds"):
                h.accept(call)
            self.assertFalse(h.job.done)
        h=Host(Nested(1))
        _,call=simulated(h,found=[-5,5])
        h.accept(call)
        self.assertTrue(Host.restore(Nested(1),h.journal()).job.done)
        for spec in ({"type":"string","pattern":"abc"},
                     {"type":"integer","minimum":9,"maximum":8},
                     {"type":"array","maxItems":-1,"items":{"type":"string"}}):
            class Unsupported(Catalogue):
                schema=shape(found=spec)
            with self.assertRaises(Invalid):
                Host(Unsupported(1))

    def test_unrenderable_envelope_is_terminal(self):
        h=Host(Catalogue(1),byte_limit=200)
        with self.assertRaisesRegex(Fault,"mandatory envelope"):
            h.request()
        self.assertTrue(h.finished)
        self.assertTrue(h.journal()["failed"])
        self.assertFalse(h.steps)
        with self.assertRaises(Invalid):
            h.request()
        with self.assertRaises(Invalid):
            Host.restore(Catalogue(1),h.journal())

    def test_directory_start_is_restorable_for_an_unregistered_job(self):
        host=Host(Catalogue(7),arm="E",turns=3)
        p,c=simulated(host,[OP("pin","inventory"),OP("read","advice")])
        self.assertIn("不允许更改藏品编号",p.prompt)
        self.assertNotIn("M70214",p.prompt)
        self.assertNotIn("馆藏说明撰写建议",p.prompt)
        host.accept(c)
        host=Host.restore(Catalogue(7),host.journal())
        p,c=simulated(host,[OP("drop","inventory")])
        self.assertIn("M70214",p.prompt)
        self.assertIn("馆藏说明撰写建议",p.prompt)
        self.assertFalse(host.accept(c)["memory"][0]["ok"])
        p,c=simulated(host,found="M70214")
        self.assertNotIn("馆藏说明撰写建议",p.prompt)
        self.assertIn("M70214",p.prompt)
        host.accept(c)
        self.assertTrue(Host.restore(Catalogue(7),host.journal()).job.done)

    def test_custom_job_and_restore(self):
        host=Host(Catalogue(7),turns=4)
        p,c=simulated(host,[OP("summarize","inventory","瓷盘"),OP("drop","hard")])
        self.assertIn("M70214",p.prompt)
        row=host.accept(c)
        self.assertFalse(row["memory"][1]["ok"])
        row["memory"].clear()
        journal=json.loads(encode(host.journal()))
        h2=Host.restore(Catalogue(7),journal)
        p,c=simulated(h2,[OP("restore","inventory")])
        self.assertNotIn("M70214",p.prompt)
        self.assertIn("不允许更改藏品编号",p.prompt)
        h2.accept(c)
        p,c=simulated(h2,found="M70214")
        self.assertIn("M70214",p.prompt)
        h2.accept(c)
        self.assertTrue(h2.finished)
        with self.assertRaises(Invalid):
            h2.request()
        self.assertEqual(host.journal(),journal)
        self.assertTrue(Host.restore(Catalogue(7),h2.journal()).finished)

    def test_fail_closed_for_mismatched_provider_or_archive(self):
        host=Host(Catalogue(1),turns=3)
        _,c=simulated(host)
        with self.assertRaises(Invalid):
            host.request()
        with self.assertRaises(Invalid):
            Host.restore(Catalogue(1),host.journal())
        c["prompt_sha256"]=digest("wrong prompt")
        with self.assertRaises(Invalid):
            host.accept(c)
        self.assertTrue(host.finished)
        host=Host(Catalogue(1))
        _,c=simulated(host)
        host.accept(c)
        bad=host.journal()
        bad["archive"]["inventory@1"]["text"]="altered"
        bad["sha256"]=fingerprint({k:v for k,v in bad.items() if k!="sha256"})
        with self.assertRaises(Invalid):
            Host.restore(Catalogue(1),bad)
        _,second=simulated(host)
        second["thread_sha256"]=c["thread_sha256"]
        with self.assertRaises(Invalid):
            host.accept(second)

    def test_caps_visible_and_not_backported(self):
        for j,field,limit in [(Novel(1),"edits",10),(Novel(1),"reviews",6),
                               (CompatibleCode(1),"probes",3),(Ledger(1),"rows",5)]:
            obj=task_schema(j)["properties"]
            self.assertEqual(obj["work"]["properties"][field]["maxItems"],limit)
            self.assertNotIn("maxItems",j.schema["properties"][field])
        self.assertNotIn("drop",task_schema(Novel(1),"A")["properties"]["memory"]["items"]["properties"]["op"]["enum"])

    @unittest.skipUnless(NPM,"npm ci required")
    def test_new_code_adapter_compares_legacy_in_the_sandbox(self):
        j=CompatibleCode(1)
        h=Host(j,byte_limit=88000)
        j.files=reference()
        p=h.request()
        response=dict(memory=[],memo="",work=dict(edits=[],finish=False,test=False,probes=[
            dict(chunks=['"a"','zq,abc'],delimiter=",",objects=False)]))
        r=h.accept(offline_call(p.prompt,response))
        self.assertEqual(r["actions"][0]["op"],"upstream_examples")
        self.assertEqual(r["actions"][0]["results"][0]["original"]["rows"],[["a","q","abc"]])
