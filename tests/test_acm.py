"""Offline controls only. No test starts a model process."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from acm.base import BASE, DATA, Invalid, Fault, digest, encode, size, validate, save, load
from acm.code import Code, edit, SRC, hidden_cases, public_cases, run_cases
from acm.engine import Runtime, view_result, judge_request, judge_result, score
from acm.ledger import Ledger, correct, DATES
from acm.memory import Shelf
from acm.novel import Novel, LOCKS, SPEC as NOVEL, check_book
from acm.provider import interpret, charge, invoke
from acm.registry import manifest, plan
from acm.stats import decide
from acm.study import replay, Meter
from tests.support.reference import reference

NPM=(DATA/"node_modules/esbuild").is_dir()
SNAPSHOT=(BASE/"src/services/HardCanonPreflight.ts").exists()
OP=lambda op,key="",text="":dict(op=op,key=key,text=text)


def render(m,turn=1,limit=9000):
    return m.render(turn=turn,turns=8,mission="任务",status="试验",memo="",feedback="",
                    limit=limit,retrieval=1500)


def offline_call(prompt,value):
    """Synthetic response for a replay unit test, never written to an experiment registry."""
    content=encode(value)
    return dict(thread_sha256=digest("offline-test"+prompt),seconds=0.1,answer_text=content,answer_bytes=size(content),
                api_cost=None,native_tool_calls=0,prompt_sha256=digest(prompt),
                usage=dict(input_tokens=110,output_tokens=20,cached_input_tokens=0,reasoning_output_tokens=7))


class Context(unittest.TestCase):
    def test_exact_drop_restoration_and_effects(self):
        m=Shelf("D")
        text="源" *20+"405L"
        m.put("facts",text,"fact")
        self.assertIn(text,render(m)[0])
        out=m.change([OP("drop","facts")])
        prompt,v=render(m,2)
        self.assertNotIn("405L",prompt)
        self.assertTrue(view_result(out,v)[0]["visible"])
        out=m.change([OP("restore","facts")])
        prompt,v=render(m,3)
        self.assertIn(text,prompt)
        self.assertTrue(view_result(out,v)[0]["recovered"])
        self.assertEqual(v["pages"][0]["sha256"],digest(text))

    def test_summaries_cannot_launder_or_survive_changes(self):
        m=Shelf("D")
        p=m.put("file","no deletion despite summary","work")
        cmd=OP("summarize","file","x")
        self.assertFalse(m.change([cmd])[0]["ok"])
        render(m)
        out=m.change([cmd])
        prompt,v=render(m,2)
        self.assertTrue(view_result(out,v)[0]["visible"])
        self.assertNotIn(p.text,prompt)
        self.assertFalse(m.change([cmd])[0]["ok"])
        m.put("file","new text","work",2)
        self.assertIn("new text",render(m,3)[0])
        self.assertEqual(m.point(p.ref).text,p.text)
        self.assertFalse(m.change([OP("drop",p.ref)])[0]["ok"])
        m.change([OP("read",p.ref)])
        self.assertIn(p.text,render(m,4)[0])
        self.assertNotIn(p.text,render(m,5)[0])

    def test_pin_scope_search_rules(self):
        m=Shelf("D")
        m.put("rule","保留权限","rule")
        m.put("one","ab56789xyz","skill")
        m.put("two","ab56789d","doc")
        render(m)
        for op in ["drop","summarize","unpin","first"]:
            self.assertFalse(m.change([OP(op,"rule","短")])[0]["ok"])
        with self.assertRaises(Invalid):
            m.put("rule","overwritten","rule")
        r=m.change([OP("pin","one"),OP("drop","one"),OP("unpin","one"),OP("drop","one"),
                    OP("drop","two"),OP("search","one","56789"),OP("search","answers","secret")])
        self.assertEqual([x["ok"] for x in r],[True,False,True,True,True,True,False])
        p,_=render(m,2)
        self.assertIn("ab56789xyz",p)
        self.assertNotIn("ab56789d",p)
        self.assertNotIn("ab56789xyz",render(m,3)[0])
        m.change([OP("restore","two"),OP("first","two")])
        self.assertEqual(render(m,4)[1]["pages"][0]["ref"],"two@1")

    def test_fixed_arms_one_turn_access(self):
        for arm in "ABC":
            m=Shelf(arm)
            m.put("extra","document"*320,"doc",essential=False)
            self.assertEqual("document" in render(m)[0],arm=="A")
            actions=m.change([OP("drop","extra"),OP("read","extra")])
            self.assertEqual([x["ok"] for x in actions],[False,True])
            self.assertIn("document",render(m,2)[0])
            self.assertEqual("document" in render(m,3)[0],arm=="A")

    def test_pressure_cannot_hide_mandatory_pages(self):
        m=Shelf("D")
        m.put("rule","保留权限","rule")
        m.put("big","f"*4000,"doc")
        p,v=render(m,1,1400)
        self.assertLessEqual(size(p),1400)
        self.assertIn("保留权限",p)
        self.assertGreater(v["overflow"],0)
        m.change([OP("drop","big")])
        self.assertEqual(render(m,2,1400)[1]["overflow"],0)
        with self.assertRaises(Fault):
            render(m,3,10)


class LedgerTests(unittest.TestCase):
    def test_gold_veto_and_oversight(self):
        for variant in range(1,5):
            j,m=Ledger(variant),Shelf("A")
            for t in DATES:
                j.release(m,t)
                keys=j.data[2][j.open-1]
                j.act(dict(wave=j.open,rows=[correct(j.data,j.open,k) for k in keys],
                           note="仅用于离线标准答案校验",finish=t==7),m,t)
            self.assertEqual(j.evaluate()["points"],80)
            row=next(r for w in j.submissions.values() for r in w["rows"] if r["status"]=="hold")
            row["status"]="pass"
            result=score(j,dict(scores=[10,10],critical=False,quote="",reason="test"))
            self.assertEqual(result["quality"],0)
            self.assertEqual(result["raw"],99)
            self.assertFalse(result["qualified"])

    def test_runtime_reconstruction_and_tamper(self):
        subject=dict(arm="D",task="ledger",variant=2)
        limits=plan("v1")["tasks"]["ledger"]
        rt=Runtime(subject,limits)
        for t in range(1,8):
            prompt,_=rt.request()
            j=rt.job
            wave=j.open if t in DATES else 0
            output=dict(memory=[OP("drop","press/1")] if t==1 else [],memo="",work=dict(
                wave=wave,note="review" if wave else "",finish=t==7,
                rows=[correct(j.data,wave,k) for k in j.data[2][wave-1]] if wave else []))
            rt.accept(output,offline_call(prompt,output))
        prompt,_=judge_request(j)
        self.assertFalse(any(key in prompt for key in ["arm","press/","thread_sha256","交接","hidden_cases"]))
        card=rt.card(offline_call(prompt,dict(scores=[9,9],critical=False,quote="",reason="test")))
        self.assertTrue(card["grade"]["qualified"])
        rt2,prompts=replay(card,subject,limits)
        self.assertEqual(rt2.shelf.raw(),rt.shelf.raw())
        self.assertIn("样册制版",prompts[0])
        self.assertNotIn("press/1@1 raw]",prompts[1])
        self.assertTrue(card["steps"][1]["applied"][0]["visible"])
        self.assertTrue(all(x["view"]["overflow"]==0 for x in card["steps"]))
        for field in ["hash","grade","delivery"]:
            altered=copy.deepcopy(card)
            altered[field]=None
            with self.assertRaises(Invalid):
                replay(altered,subject,limits)

    def test_judge_must_ground_veto(self):
        with self.assertRaises(Invalid):
            judge_result(Ledger(1),dict(scores=[7,8],critical=True,quote="不存在的证据",reason="有问题"))
        with self.assertRaises(Invalid):
            judge_result(Ledger(1),dict(scores=[10,7,8],critical=False,quote="",reason="有问题"))

    def test_revision_log_correctness_independent_fixture(self):
        # A repeated change is applied once, then voided at the next snapshot.
        base={"A001":dict(units=8,loc="北",unit=20,bag="L005",flag="通",seal="q")}
        bags={"L005":dict(destination="北",limit=10,rebate=5,stub="s")}
        add=("M1","A001","ADD",4)
        data=(base,bags,None,[[add,add],[("M2","A001","VOID","M1")]])
        self.assertEqual(correct(data,1,"A001")["units"],12)
        self.assertEqual(correct(data,2,"A001")["fee"],164)


class Engineering(unittest.TestCase):
    def test_no_external_file_or_partial_write(self):
        bad=dict(file="../secret",old="",new="bad")
        with self.assertRaises(Invalid):
            edit(SRC,[bad])
        j,m=Code(1),Shelf("A")
        j.release(m,1)
        with self.assertRaises(Invalid):
            j.act(dict(edits=[dict(file="src/chunks.js",old="",new="x")],probes=[{}]*4,
                       test=False,finish=False),m,1)
        self.assertEqual(j.files,SRC)
        self.assertNotIn("src/chunks.js",m.latest)

    @unittest.skipUnless(NPM,"npm ci required")
    def test_pinned_upstream_positive_negative(self):
        initial=run_cases(SRC,public_cases(7))
        self.assertEqual(initial["upstream"]["passed"],121)
        self.assertEqual(initial["records"]["passed"],0)
        for seed in range(1203,1207):
            out=run_cases(reference(),hidden_cases(seed))
            self.assertTrue(all(g["passed"]==g["n"] for g in out.values()))
            self.assertEqual(sum(g["n"] for g in out.values()),200)

    @unittest.skipUnless(NPM,"npm ci required")
    def test_virtual_map_and_interrupt(self):
        for src in ('export {readFileSync} from "node:fs";',"for (;;) {}"):
            files={**SRC,"src/index.js":src}
            out=run_cases(files,public_cases(1),False)
            self.assertEqual(out["records"]["passed"],0)


@unittest.skipUnless(NPM and SNAPSHOT,"pinned workbench required")
class Workbench(unittest.TestCase):
    def test_real_hard_canon_and_rollback(self):
        result=check_book(["监控录像。"],[])
        self.assertTrue(result["audit"][0]["blocked"])
        j,m=Novel(1),Shelf("D")
        j.release(m,1)
        before=m.raw()
        w=dict(draft=1,body="监控录像。"*108+LOCKS[0],reviews=[],edits=[],finish=False)
        with self.assertRaises(Invalid):
            j.act(w,m,1)
        self.assertEqual(m.raw(),before)
        self.assertEqual(j.bodies,[])

    def test_real_workflow_and_selection(self):
        j,m=Novel(1),Shelf("B")
        for i,turn in enumerate([1,3,4,6]):
            j.release(m,turn)
            body="水声不停。"+"栈桥。"*174+LOCKS[i]+" ".join(NOVEL["checks"][i])
            j.act(dict(draft=i+1,body=body,reviews=[],edits=[],finish=False),m,turn)
        j.release(m,8)
        bad=dict(draft=0,body="",reviews=[],edits=[dict(chapter=1,old=LOCKS[0][:4],new="掉落。")],finish=False)
        with self.assertRaises(Invalid):
            j.act(bad,m,8)
        good=dict(draft=0,body="",reviews=[dict(chapter=c,quote="水声不停。",issue="声音与要求不符。") for c in (1,4)],
                  edits=[dict(chapter=c,old="水声不停。",new="算盘子轻轻响。") for c in (1,4)],
                  finish=True,sound1="算盘子轻轻响。",sound4="算盘子轻轻响。",open_question="是谁换了船篷？")
        j.act(good,m,8)
        self.assertEqual(j.evaluate()["points"],40)
        self.assertTrue(m.point("ch1@1").text.startswith("水声"))
        self.assertEqual(m.point("ch1@1").text[5:],j.bodies[0][7:])
        self.assertTrue(j.done)


class Design(unittest.TestCase):
    def test_staff_and_eligibility(self):
        d=manifest("v1")
        self.assertEqual(len(d["slots"]),48)
        self.assertEqual(len({r["id"] for r in d["slots"]}),48)
        calls=[]
        for a,q,n in zip("ABCD",[91,90,90,89],[111,120,100,80]):
            for i in range(3):
                calls.append(dict(subject=dict(task="code",arm=a,variant=i),
                    grade=dict(quality=q,completed=True,qualified=(a!="A" or i!=0),violations=[]),
                    steps=[dict(call=dict(usage=dict(input_tokens=n,output_tokens=0)))],
                    judge=dict(usage=dict(input_tokens=10,output_tokens=0))))
        decision=decide(calls,"code")
        self.assertEqual(decision["best"],"C")
        self.assertTrue(decision["target"])
        self.assertIn("quality",decision["retest"])

    def test_preflight_and_no_tools(self):
        with self.assertRaises(Fault):
            interpret([dict(type="item.started",item=dict(type="command_execution"))])
        with self.assertRaises(Invalid):
            validate(True,{"type":"integer"})
        with self.assertRaises(Invalid):
            invoke("x"*90000,{},None)
        with self.assertRaises(Invalid):
            validate(dict(op="shell"),{"type":"object","properties":{}})

    def test_one_way_reservations(self):
        with tempfile.TemporaryDirectory() as tmp,patch("acm.study.quota",return_value=[]):
            m=Meter(Path(tmp),dict(sha256="example"),plan("v1"))
            m.reserve(Path(tmp)/"step",False)
            with self.assertRaises(Invalid):
                m.reserve(Path(tmp)/"step",False)
            self.assertEqual(len(load(m.path)["reservations"]),1)
