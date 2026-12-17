"""The fast path must produce the same durable state as the independent cold gate."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from acm.base import Invalid
from acm.pairgate import Run,init
from acm.pairlive import LiveRun
from acm.pairlive_bench import run_case
from tests.test_pairgate import plan,envelope


class HotRun(unittest.TestCase):
    def root(self):
        folder=TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        return Path(folder.name)/"run"

    def test_equal_packets_events_and_grades_including_restart(self):
        d=self.root()
        d.mkdir()
        cold=run_case(d/"cold",8,False)
        hot=run_case(d/"hot",8,True)
        for k in ("events","packets","report"):
            self.assertEqual(cold[k],hot[k])
        self.assertEqual(hot["replayed"],9) # fourth accept completed, fifth reserve pending
        self.assertEqual(cold["replayed"],16*31)

    def test_stale_concurrent_snapshot_is_poisoned_but_one_ticket_remains(self):
        d=self.root()
        init(d,plan())
        a,b=LiveRun(d),LiveRun(d)
        one=a.reserve()
        with self.assertRaises(FileExistsError):
            b.reserve()
        with self.assertRaisesRegex(Invalid,"reopen"):
            b.report()
        fresh=LiveRun(d)
        self.assertEqual(fresh.report()["pending_ticket"]["id"],one["ticket"]["id"])
        with self.assertRaisesRegex(Invalid,"already pending"):
            fresh.reserve()
        fresh.accept(envelope(one,1))
        self.assertIsNone(fresh.report()["pending_ticket"])
        next_packet=fresh.reserve()
        self.assertNotEqual(next_packet["ticket"]["slot"],one["ticket"]["slot"])
        fresh.accept(envelope(next_packet,2))
        self.assertTrue(fresh.report()["closed"])
        self.assertEqual(fresh.report(),Run(d).report())

    def test_disk_error_never_returns_unrecorded_packet(self):
        d=self.root()
        init(d,plan())
        z=LiveRun(d)
        with patch.object(z,"_append",side_effect=OSError("simulated disk failure")):
            with self.assertRaises(OSError):
                z.reserve()
        with self.assertRaisesRegex(Invalid,"reopen"):
            z.report()
        fresh=LiveRun(d)
        self.assertEqual(fresh.report()["reservation_count"],0)
        self.assertIsNotNone(fresh.reserve())

    def test_live_receipt_validation_unknown_reserve_and_detached_packet(self):
        d=self.root()
        init(d,plan())
        z=LiveRun(d)
        packet=z.reserve()
        packet["ticket"]["configuration"]["model"]="not from the run"
        self.assertEqual(z.report()["pending_ticket"]["configuration"]["model"],"scripted-fixture")
        with self.assertRaisesRegex(Invalid,"transport changed"):
            z.accept(envelope(packet,1))
        current=z.report()["pending_ticket"]["id"]
        z.abandon(current,"provider-unconfirmed")
        self.assertEqual(z.report()["unobserved_reserved_tokens"],15000)
        self.assertEqual(z.report(),Run(d).report())
