"""Exact provenance checks at the optional Host business boundary."""
import unittest

from acm.base import Invalid, digest, encode
from acm.exactproof import ProvenanceHost
from acm.exactproof_bench import CASES, Quotes, claim, simulate, submit
from acm.host import Host
from acm.span_bench import op


class Proofs(unittest.TestCase):
    def test_as_of_history_is_not_stale_current_and_replays(self):
        j=Quotes(41)
        h=ProvenanceHost(j,turns=4)
        submit(h,[op("read","draft@1")])
        c=claim("draft@1",j.past,"as_of")
        packet,row,_=submit(h,(),[c],c)
        record=row["proofs"][0]
        self.assertTrue(record["ok"])
        self.assertFalse(record["current"])
        b=h.journal()["archive"]["draft@1"]["text"].encode()
        start,end=record["byte_range"]
        self.assertEqual(digest(b[start:end]),record["quote_sha256"])
        self.assertEqual(b[start:end].decode(),j.past)
        self.assertIn(j.present,packet.prompt)
        self.assertIn(j.past,packet.prompt)
        self.assertEqual(j.records,[dict(ref="draft@1",scope="as_of",turn=2)])
        self.assertEqual(ProvenanceHost.restore(Quotes(41),h.journal()).journal(),h.journal())
        with self.assertRaises(Invalid):
            Host.restore(Quotes(41),h.journal())

    def test_same_reply_read_is_not_current_evidence_and_then_recovers(self):
        j=Quotes(42)
        h=ProvenanceHost(j,turns=4)
        c=claim("vault@1",j.sealed)
        p,r,_=submit(h,[op("read","vault@1#p",j.sealed)],[c],c)
        self.assertIn("work",r["rejected"])
        self.assertEqual(r["proofs"][0]["reason"],"source-not-delivered")
        self.assertTrue(r["memory"][0]["ok"])
        self.assertNotIn(j.sealed,p.prompt)
        self.assertFalse(j.records)
        p,r,_=submit(h,(),[c],c)
        self.assertIn(j.sealed,p.prompt)
        self.assertTrue(r["proofs"][0]["ok"])
        self.assertTrue(r["proofs"][0]["current"])
        self.assertEqual(len(j.records),1)

    def test_proofs_require_a_version_and_a_unique_visible_quote(self):
        class Twice(Quotes):
            def release(self,m,turn):
                super().release(m,turn)
                if turn==1:
                    m.put("repeat","abc\n\nabc","doc",turn)
        j=Twice(3)
        h=ProvenanceHost(j,turns=3)
        claims=[claim("repeat@1","abc"),claim("draft",j.past)]
        _,row,_=submit(h,(),claims)
        self.assertEqual([r["reason"] for r in row["proofs"]],
                         ["not-unique-visible-quote","version-required"])

    def test_as_of_evidence_does_not_satisfy_authors_current_requirement(self):
        j=Quotes(43)
        h=ProvenanceHost(j,turns=4)
        submit(h,[op("read","draft@1")])
        historical=claim("draft@1",j.past,"as_of")
        work_current=claim("draft@1",j.past,"current")
        _,r,_=submit(h,(),[historical],work_current)
        self.assertTrue(r["proofs"][0]["ok"])
        self.assertIn("work",r["rejected"])
        self.assertIn("缺少",r["feedback"])
        self.assertFalse(j.records)

    def test_retained_source_part_proves_bytes_but_not_a_note_or_omitted_part(self):
        j=Quotes(44)
        h=ProvenanceHost(j,exact_spans=True,turns=6)
        submit(h)
        body=encode(dict(keep=[1],note=j.made))
        submit(h,[op("retain","draft@2",body)])
        c=claim("draft@2",j.present)
        p,r,_=submit(h,(),[c],c)
        self.assertTrue(r["proofs"][0]["ok"])
        self.assertIn(j.made,p.prompt)
        fake=claim("draft@2",j.made)
        _,r,_=submit(h,(),[fake],fake)
        self.assertEqual(r["proofs"][0]["reason"],"quote-not-delivered")
        off=claim("draft@2","沿用模板")
        _,r,_=submit(h,(),[off],off)
        self.assertEqual(r["proofs"][0]["reason"],"quote-not-delivered")
        self.assertEqual(len(j.records),1)

    def test_frozen_case_taxonomy_has_success_and_refusal_in_actual_work(self):
        reasons=[None,None,"obsolete-version","source-not-delivered","source-not-delivered"]
        for i,k in enumerate(CASES):
            a=simulate(21,k,False)
            b=simulate(21,k,True)
            self.assertTrue(a["initial"])
            self.assertEqual(b["initial"],i<2)
            self.assertEqual(b["reason"],reasons[i])
            self.assertEqual(b["recovered"],i>=2)
