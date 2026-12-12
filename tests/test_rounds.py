"""Independent tests of the opt-in experiment and the published audit path."""
import copy
import json
import unittest

from acm.actions import transitions
from acm.archive import audit_registry,compress,read_blob,safe
from acm.base import DATA, Invalid, check, digest, load, fingerprint
from acm.dispatch import DATES,Dispatch,Directory,Indexed,truth
from acm.engine import judge_request
from acm.evidence import field_observations,per_trial
from acm.memory import Shelf
from acm.portable import audit_grade
from acm.rounds import DispatchTrial,contrast,plan,registration,replay
from acm.compatibility import compatible_probes,ORIGINAL,registration as diagnostic
from tests.support.dispatch_reference import extract
from tests.test_acm import offline_call,OP,NPM

SPEC=plan("v2")
LIMITS=SPEC["tasks"]["ledger"]


def ordinary(slot):
    """Mocked boundary, for testing replay arithmetic only. No files or usage series are published."""
    rt=DispatchTrial(slot,LIMITS)
    for t in range(1,9):
        prompt,_=rt.request()
        wave=rt.job.open
        memo=""
        if t in DATES:
            keys=rt.job.data[2][wave-1]
            actions=[OP("read","book/"+k) for k in sorted({x[0] for x in keys})]
            if t==1:
                actions.append(OP("read","delta1"))
            work=dict(wave=0,rows=[],note="",finish=False)
        else:
            actions=[]
            work=dict(wave=wave,rows=list(extract(rt.shelf,wave).values()),note="offline test",finish=t==8)
        value=dict(memory=actions,memo=memo,work=work)
        rt.accept(value,offline_call(prompt,value))
    prompt,_=judge_request(rt.job)
    return rt.card(offline_call(prompt,dict(scores=[8,8],critical=False,reason="offline test",quote="")))


class DispatchTests(unittest.TestCase):
    def test_public_ledger_is_sufficient(self):
        for variant in [1,2,3,4,100,500]:
            j=Dispatch(variant)
            m=Shelf("A")
            for turn in DATES:
                j.release(m,turn)
                self.assertEqual(truth(j.data,j.open),extract(m,j.open))
                self.assertNotIn("wave"+str(j.open+1),m.latest)
                self.assertNotIn("delta"+str(j.open+1),m.latest)

    def test_same_sources_distinct_first_views(self):
        for variant in range(1,5):
            views={}
            for arm in "ABCDE":
                slot=dict(task="ledger",variant=variant,arm=arm)
                rt=DispatchTrial(slot,LIMITS)
                rt.request()
                views[arm]=rt
            self.assertEqual(len({fingerprint(r.shelf.raw()) for r in views.values()}),1)
            self.assertEqual(views["A"].shelf.last,views["D"].shelf.last)
            self.assertTrue(all(views["E"].shelf.point(k).kind=="rule" for k in views["E"].shelf.last))
            relevant={"book/"+k[0]+"@1" for k in views["C"].job.data[2][0]}
            self.assertEqual(relevant,{k for k in views["C"].shelf.last if k.startswith("book/")})
            self.assertTrue(all("grey/1@1" not in views[a].shelf.last for a in "BCE"))
            self.assertTrue(all(r.view["overflow"]==0 for r in views.values()))

    def test_versioned_directory_starts_empty_only_once(self):
        m=Directory()
        m.put("ch","choice","fact",1)
        self.assertIn("ch",m.off)
        m.put("answer","submission","work",1)
        m.put("delta","follow up","fact",3)
        self.assertNotIn("answer",m.off)
        self.assertNotIn("delta",m.off)

    def test_five_arm_replay_and_grading(self):
        cards=[]
        for slot in registration(False)["slots"]:
            c=ordinary(slot)
            self.assertEqual(c["grade"]["quality"],96)
            audit_grade(c)
            cards.append(c)
        outcomes=contrast(cards)
        self.assertIn("combined",outcomes["ledger"])
        self.assertEqual(outcomes["ledger"]["primary"]["best"],"A")
        self.assertEqual(outcomes["ledger"]["full_start"]["primary"]["best"],"A")
        c=next(c for c in cards if c["subject"]["arm"]=="E")
        rt,prompts=replay(c,c["subject"],LIMITS,name="v2")
        self.assertNotIn("前置更正 11 ADD",prompts[0])
        self.assertGreater(len(prompts[1]),len(prompts[0]))
        self.assertEqual(len(field_observations(c,rt,prompts)),40)
        self.assertIn("first_load",[e["result"] for e in transitions(c)])
        altered=copy.deepcopy(c)
        altered["steps"][1]["view"]["bytes"]+=1
        with self.assertRaises(Invalid):
            replay(altered,c["subject"],LIMITS,name="v2")
        altered=copy.deepcopy(c)
        altered["grade"]["auto"]["points"]-=1
        with self.assertRaises(Invalid):
            audit_grade(altered)

    def test_clipping_actor_does_not_change_control_selection(self):
        cards=[]
        for slot in registration(False)["slots"]:
            quality={"A":89,"B":94,"C":96,"D":99,"E":100}[slot["arm"]]
            cards.append(dict(subject=slot,grade=dict(quality=quality,completed=True,qualified=True,violations=[]),
                             steps=[dict(call=dict(usage=dict(input_tokens=100,output_tokens=100)))],
                             judge=dict(usage=dict(input_tokens=100,output_tokens=100))))
        d=contrast(cards)["ledger"]
        self.assertEqual((d["primary"]["best"],d["primary"]["gap"]),("C",4))
        self.assertEqual(d["full_start"]["primary"]["gap"],3)
        self.assertFalse(d["primary"]["target"])

    def test_no_login_material(self):
        safe(dict(output="ship date"))
        for value in ("C:\\Users\\test\\secret","G:\\codexhome\\test","sk-"+"9"*45):
            with self.assertRaises(Invalid):
                safe({"value":value})


class Auxiliary(unittest.TestCase):
    @unittest.skipUnless(NPM,"npm ci required")
    def test_external_reference_pinned(self):
        self.assertEqual(load(DATA/"d3-diagnostic.lock.json")["protocol"],diagnostic())
        from acm.code import case
        self.assertEqual(compatible_probes(ORIGINAL,[case(['"x"zq,abc'])])[0]["original"]["rows"],[["x","q","abc"]])
