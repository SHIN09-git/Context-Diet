"""Offline test of the transport gate and durable accounting, never API usage."""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from acm.base import DATA, Invalid, digest, encode, fingerprint, load, size
from acm.dispatch import truth
from acm.ledger import DATES
from acm.pairgate import Run, frozen_plan, init


def plan(turns=1,**extra):
    p=load(DATA/"pairgate-sandbox.json")
    p.update(cases=[7103],profiles=["prior","paged"],turns=turns,input_per_call=14000,
             output_per_call=1000,total_tokens=turns*2*15000)
    p.update(extra)
    return p


def answer(work=None,memory=()):
    return dict(memory=list(memory),memo="",work=work or dict(wave=0,rows=[],note="",finish=False))


def envelope(packet,nonce,reply=None,*,source="scripted",terms=(110,20),elapsed=.05):
    t=packet["ticket"]
    raw=encode(reply or answer())
    return dict(ticket=t["id"],schema_sha256=t["schema_sha256"],system_sha256=t["system_sha256"],
                configuration=deepcopy(t["configuration"]),usage_source=source,
                call=dict(prompt_sha256=t["prompt_sha256"],thread_sha256=digest("offline"+str(nonce)),
                          answer_text=raw,answer_bytes=size(raw),api_cost=None,native_tool_calls=0,
                          seconds=elapsed,usage=dict(input_tokens=terms[0],output_tokens=terms[1],
                              cached_input_tokens=0,reasoning_output_tokens=0)))


class PairGate(unittest.TestCase):
    def root(self):
        t=TemporaryDirectory()
        self.addCleanup(t.cleanup)
        return Path(t.name)/"trial"

    def test_blind_packet_same_data_frozen_allocation_and_budget_preflight(self):
        p=plan(cases=[23,89],total_tokens=60000)
        a=frozen_plan(p)
        self.assertEqual(a,frozen_plan(p))
        self.assertEqual({s["variant"] for s in a["slots"]},{23,89})
        self.assertEqual(len(set(s["slot"] for s in a["slots"])),4)
        # Two arms for each case share a single hidden source fingerprint.
        self.assertEqual(set(a["case_sha256"]),{"23","89"})
        for changes in [dict(total_tokens=59999),dict(profiles=["prior","no-mode"]),
                        dict(turns=True),dict(cases=[23,23]),dict(configuration={"effort":"max","model":"test"})]:
            with self.assertRaises(Invalid):
                frozen_plan({**p,**changes})
        f=self.root()
        init(f,plan())
        packet=Run(f).reserve()
        self.assertNotIn("slot",packet["prompt"])
        self.assertNotIn("case_sha256",packet["prompt"])
        self.assertIn("rules@1",packet["prompt"])
        self.assertEqual(digest(packet["prompt"]),packet["ticket"]["prompt_sha256"])
        self.assertEqual(fingerprint(packet["schema"]),packet["ticket"]["schema_sha256"])

    def test_concurrent_reservation_and_restart_cannot_double_send(self):
        d=self.root()
        init(d,plan())
        first,competing=Run(d),Run(d)
        p=first.reserve()
        with self.assertRaisesRegex(Invalid,"fresh Run"):
            first.reserve()
        with self.assertRaises(FileExistsError):
            competing.reserve()
        after=Run(d)
        self.assertEqual(after.report()["pending_ticket"],p["ticket"])
        self.assertEqual(after.report()["reservation_count"],1)
        with self.assertRaisesRegex(Invalid,"already pending"):
            after.reserve()
        Run(d).accept(envelope(p,1))
        self.assertIsNone(Run(d).report()["pending_ticket"])

    def test_provenance_wrong_budget_and_cross_arm_thread_are_terminal_guarded(self):
        d=self.root()
        p=plan(kind="authorized-transport",configuration={"model":"research-model","effort":"maximum"})
        init(d,p)
        first=Run(d).reserve()
        token=first["ticket"]
        for update in (
            dict(configuration={"model":"other","effort":"maximum"}),
            dict(configuration={"model":"research-model","effort":"low"}),
            dict(schema_sha256="0"*64),
            dict(system_sha256="0"*64),
            dict(ticket="0"*64),
            dict(usage_source="scripted"),
        ):
            with self.assertRaises(Invalid):
                Run(d).accept({**envelope(first,1,source="provider-metered"),**update})
        for call in (dict(terms=(14001,0)),dict(terms=(110,1001)),dict(elapsed=121)):
            with self.assertRaises(Invalid):
                Run(d).accept(envelope(first,1,source="provider-metered",**call))
        self.assertEqual(Run(d).report()["pending_ticket"]["id"],token["id"])
        Run(d).accept(envelope(first,1,source="provider-metered"))
        second=Run(d).reserve()
        self.assertNotEqual(first["ticket"]["slot"],second["ticket"]["slot"])
        with self.assertRaisesRegex(Invalid,"session reused"):
            Run(d).accept(envelope(second,1,source="provider-metered"))
        Run(d).accept(envelope(second,2,source="provider-metered",terms=(90,10)))
        final=Run(d).report()
        self.assertEqual(final["settled_token_debit"],230)
        self.assertTrue(final["closed"])

    def test_pending_unobserved_is_reserved_even_when_lane_fails_closed(self):
        d=self.root()
        init(d,plan())
        one=Run(d).reserve()
        with self.assertRaises(Invalid):
            Run(d).abandon("not-ticket","provider-unconfirmed")
        Run(d).abandon(one["ticket"]["id"],"provider-unconfirmed")
        h=Run(d).report()
        self.assertEqual(h["settled_token_debit"],15000)
        self.assertEqual(h["unobserved_reserved_tokens"],15000)
        self.assertIsNone(h["pending_ticket"])
        self.assertFalse(h["closed"])
        two=Run(d).reserve()
        Run(d).accept(envelope(two,55))
        h=Run(d).report()
        self.assertEqual(h["settled_token_debit"],15130)
        self.assertEqual(h["reservation_count"],2)
        self.assertTrue(h["closed"])
        self.assertEqual({h["by_case"][7103 if 7103 in h["by_case"] else "7103"][m]["status"] for m in ["prior","paged"]},
                         {"unobserved","turn-limit"})

    def test_event_integrity_even_if_someone_rehashes_wrong_ticket(self):
        d=self.root()
        init(d,plan())
        Run(d).reserve()
        path=d/"events"/"000001.json"
        x=load(path)
        x["payload"]["schema_sha256"]="0"*64
        path.write_text(encode(x),encoding="utf8")
        with self.assertRaisesRegex(Invalid,"event chain"):
            Run(d)
        x["sha256"]=fingerprint({k:v for k,v in x.items() if k!="sha256"})
        path.write_text(encode(x),encoding="utf8")
        with self.assertRaisesRegex(Invalid,"does not replay"):
            Run(d)

    def test_fault_before_provider_keeps_paired_failure_and_zero_spend(self):
        d=self.root()
        init(d,plan(prompt_bytes=1000))
        self.assertIsNone(Run(d).reserve())
        report=Run(d).report()
        self.assertEqual(report["reservation_count"],0)
        self.assertEqual(report["settled_token_debit"],0)
        self.assertIsNone(report["pending_ticket"])
        self.assertEqual(len([k for k in report["by_case"][7103] if k!="paired"]),1)
        self.assertIsNone(Run(d).reserve())
        self.assertTrue(Run(d).report()["closed"])

    def test_real_task_qc_checks_delivered_business_state_on_both_arms(self):
        d=self.root()
        init(d,plan(turns=7))
        n=0
        while True:
            r=Run(d)
            if r.report()["closed"]:
                break
            job=r._get().job
            p=r.reserve()
            self.assertIsNotNone(p)
            t=p["ticket"]["turn"]
            w=dict(wave=0,rows=[],note="",finish=False)
            if t in DATES:
                wave=DATES.index(t)+1
                w=dict(wave=wave,rows=list(truth(job.data,wave).values()),
                       note="独立本地夹具为核对计分，非模型。",finish=wave==4)
            mem=[]
            if t==1 and r.slots[r.index]["profile"]=="paged":
                mem=[dict(op="catalog",key="book/",text='{"limit":3}')]
            if t==2:
                mem=[dict(op="read",key="book/A@1#p",text="单号 A001 ")]
            n+=1
            Run(d).accept(envelope(p,n,answer(w,mem)))
        result=Run(d).report()
        self.assertEqual((n,result["reservation_count"],result["settled_token_debit"]),(14,14,1820))
        self.assertEqual(result["kind"],"scripted")
        case=result["by_case"][7103]
        self.assertTrue(case["paired"])
        for r in (case["prior"],case["paged"]):
            self.assertTrue(r["done"])
            self.assertEqual((r["exact"],r["possible"],r["business_points"]),(100,100,80))
            self.assertFalse(r["violations"])
