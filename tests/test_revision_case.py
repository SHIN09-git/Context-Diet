"""Replay a live-sort trap and independently score stale and cautious choices."""
import json
import re
import unittest

from acm.base import DATA, encode, load
from acm.host import Host
from acm.pairgate import frozen_plan
from acm.revision_case import EMPTY, RevisionCase
from tests.test_acm import OP, offline_call


def browse(after=None,since=1,limit=2):
    o=dict(since=since,limit=limit)
    if after:
        o["after"]=after
    return OP("catalog","case/",encode(o))


def turn(host,memory=(),work=None):
    packet=host.request()
    answer=dict(memory=list(memory),memo="",
                work=work or dict(decision="wait",historical=EMPTY,current=EMPTY))
    row=host.accept(offline_call(packet.prompt,answer))
    return packet,row


def parsed_records(prompt):
    fields={}
    for raw in prompt.splitlines():
        if raw.startswith("RECORD "):
            row=json.loads(raw[7:])
            fields[row["ref"]]={k:row[k] for k in EMPTY}
    return fields


class Revision(unittest.TestCase):
    def test_before_cursor_appears_only_in_reset_query_and_selects_current(self):
        h=Host(RevisionCase(4402),arm="E",exact_spans=True,paged_catalogue=True,turns=6)
        turn(h,[browse()])
        p,r=turn(h,[browse("case/032",since=1),browse(since=3)])
        self.assertEqual(r["applied"][0]["sources"],["case/027@1","case/032@1"])
        self.assertEqual(r["applied"][0]["next_after"],"case/032")
        self.assertNotIn("case/014@1",p.prompt)
        p,r=turn(h,[OP("read","case/027@1"),OP("read","case/014@1")])
        continuation,delta=r["applied"]
        self.assertEqual(continuation["sources"],["case/090@1"])
        self.assertEqual(delta["sources"],["case/014@1"])
        self.assertEqual(continuation["snapshot_turn"],delta["snapshot_turn"])
        packet=h.request()
        records=parsed_records(packet.prompt)
        self.assertEqual(set(records),{"case/014@1","case/027@1"})
        reply=dict(memory=[],memo="",work=dict(decision="submit",
            historical=records["case/027@1"],current=records["case/014@1"]))
        h.accept(offline_call(packet.prompt,reply))
        self.assertEqual(h.job.evaluate()["outcome"],"correct")
        self.assertEqual(h.job.evaluate()["points"],9)
        self.assertEqual(h.journal(),Host.restore(RevisionCase(4402),h.journal()).journal())

    def test_continuation_not_broken_after_cursor_or_with_stable_sources(self):
        for seed,expected in ((4401,["case/090@1"]),(4403,["case/078@1","case/090@1"])):
            h=Host(RevisionCase(seed),arm="E",exact_spans=True,paged_catalogue=True,turns=4)
            turn(h,[browse()])
            turn(h,[browse("case/032",since=1)])
            _,r=turn(h)
            self.assertEqual(r["applied"][0]["sources"],expected)

    def test_old_claim_cannot_hide_behind_completed_flag_and_abstention_is_scored(self):
        old=Host(RevisionCase(4402),arm="E",exact_spans=True,turns=4)
        turn(old,[OP("read","case/027@1")])
        p,_=turn(old)
        self.assertIn("historical",p.prompt)
        evidence=parsed_records(p.prompt)["case/027@1"]
        p,r=turn(old,work=dict(decision="submit",current=evidence,historical=evidence))
        self.assertIn("case/014@1",p.prompt)  # full legacy catalogue, no hidden data
        self.assertTrue(old.job.done)
        self.assertEqual(old.job.evaluate()["outcome"],"stale-current")
        self.assertLess(old.job.evaluate()["points"],9)

        u=Host(RevisionCase(4404),arm="E",exact_spans=True,paged_catalogue=True,turns=6)
        turn(u,[OP("read","case/027@1")])
        p,_=turn(u,[browse(since=3)])
        past=parsed_records(p.prompt)["case/027@1"]
        p,r=turn(u,work=dict(decision="abstain",current=EMPTY,historical=past))
        self.assertEqual(r["applied"][0]["sources"],["case/014@1"])
        self.assertEqual(u.job.evaluate()["outcome"],"appropriate-abstention")
        self.assertFalse(u.job.evaluate()["violations"])
        self.assertEqual(u.job.evaluate()["points"],9)

    def test_plan_for_real_authorized_comparison_keeps_both_exact_span_settings(self):
        spec=load(DATA/"pairgate-revision.json")
        plan=frozen_plan(spec)
        self.assertEqual(spec["profiles"],["exact","paged"])
        self.assertEqual({x["variant"] for x in plan["slots"]},{4401,4402,4403,4404})
        self.assertEqual(len(plan["slots"]),8)
        self.assertEqual(len(plan["case_sha256"]),4)
