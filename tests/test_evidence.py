"""Offline fixtures for accounting, request attribution, and conditional quota gates."""
from copy import deepcopy
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from acm.archive import audit_registry, export, rebuild, report_directory, verify_report
from acm.base import Invalid, REPORTS, TRACES, digest, fingerprint, save
from acm.decompose import split
from acm.engine import Runtime, judge_request
from acm.evidence import field_observations, recovery_events, per_trial
from acm.explorer import membership,presentation,document,verify_document
from acm.portable import audit
from acm.ledger import correct
from acm.protocols import conditions, plan, replay, verify
from acm.study import request_record
from acm.synthesis import calibration,handoff,matched,totals
from tests.test_acm import OP, offline_call, render
from tests.test_rounds import ordinary
from acm.memory import Shelf


def partial_bundle():
    """Generate a deliberately incomplete synthetic run in memory only."""
    lock=verify("v2",snapshot=False)
    slot=next(s for s in lock["slots"] if s["arm"]=="E" and s["phase"]=="primary")
    card=ordinary(slot)
    rt,prompts=replay(card,slot,card["limits"],name="v2")
    sid=slot["id"]
    packets=[(f"turn-{i:02}",p,rt.schema,row["call"])
             for i,(p,row) in enumerate(zip(prompts,card["steps"],strict=True),1)]
    packets.append(("judge",*judge_request(rt.job),card["judge"]))
    measured={}
    for tag,prompt,schema,call in packets:
        measured[f"{sid}/{tag}/attempt-1"]=dict(thread=call["thread_sha256"],usage=call["usage"],
            prompt=digest(prompt),reply=digest(call["answer_text"]),seconds=call["seconds"],
            packet=fingerprint(request_record(prompt,schema)))
    meter=dict(registration=lock["sha256"],started="2026-01-01T00:00:00+00:00",
               reservations=[dict(request=path,extra=False) for path in measured],
               windows=[dict(at=i,windows=[dict(used_percent=50)]) for i in range(0,len(packets),4)])
    return lock,dict(protocol="v2",seal=lock["sha256"],meter=meter,status="halted",primary_decisions=None,
                     observed=measured,extras=[],cards=[card],missing={},timing={sid:dict(seconds=10)},
                     end=dict(utc="2026-01-01T00:00:12+00:00"))


class Auditing(TestCase):
    def test_local_archive_round_trip_and_raw_tamper(self):
        """Exercise raw disk I/O in a throwaway directory with synthetic data only."""
        lock,bundle=partial_bundle()
        card=bundle["cards"][0]
        slot=card["subject"]
        sid=slot["id"]
        rt,prompts=replay(card,slot,card["limits"],name="v2")
        with TemporaryDirectory() as tmp, patch("acm.archive.TRACES",Path(tmp)), \
                patch("acm.archive.verify",return_value=lock), redirect_stdout(StringIO()):
            base=Path(tmp)/"v2"/"local"
            folder=base/sid
            save(base/"meter.json",bundle["meter"])
            save(base/"halted.json",bundle["end"])
            for name,value in dict(card=card,submission=card["delivery"],sources=rt.shelf.raw(),
                                   timing=bundle["timing"][sid],allocation=dict(subject=slot)).items():
                save(folder/(name+".json"),value)
            def record(tag,prompt,schema,call):
                dest=folder/tag/"attempt-1"
                save(dest/"input.json",request_record(prompt,schema))
                save(dest/"usage.json",call)
                save(dest/"events.json",[
                    dict(type="thread.started",thread_id="offline-test"+prompt),
                    dict(type="item.completed",item=dict(type="agent_message",text=call["answer_text"])),
                    dict(type="turn.completed",usage=call["usage"])])
            for i,(step,prompt) in enumerate(zip(card["steps"],prompts,strict=True),1):
                tag=f"turn-{i:02}"
                record(tag,prompt,rt.schema,step["call"])
                save(folder/tag/"result.json",step)
            record("judge",*judge_request(rt.job),card["judge"])
            export("v2","local")
            self.assertTrue((base/"report/evidence.json.gz").is_file())
            self.assertEqual(audit("v2","local")["complete_cards"],1)
            verify_report("v2","local","local")
            save(folder/"judge/attempt-1/events.json",[])
            from acm.base import Fault
            with self.assertRaises(Fault):
                verify_report("v2","local","local")
            (base/"report/scores.csv").write_text("wrong",encoding="utf8")
            with self.assertRaisesRegex(Invalid,"checksum"):
                audit("v2","local")

    def test_new_resamples_do_not_publish_over_original_files(self):
        for name in ("v1","v2","limit"):
            self.assertEqual(report_directory(name),REPORTS/name)
            self.assertEqual(report_directory(name,"rerun"),TRACES/name/"rerun"/"report")
            for run in ("../main","..",r"x\y","",":"):
                with self.assertRaises(Invalid):
                    report_directory(name,run)

    def test_archived_calibration_is_separate(self):
        calls=calibration()
        self.assertEqual(len({x["thread_sha256"] for x in calls}),4)
        self.assertTrue(all(x["api_cost"] is None for x in calls))

    def test_matched_uses_original_comparator_and_counts_failures(self):
        lock,bundle=partial_bundle()
        with patch("acm.archive.verify",return_value=lock):
            seed=rebuild(bundle)[0][0]
        rows=[]
        for i in range(1,5):
            for a in "ABCDE":
                r=deepcopy(seed)
                r.update(variant=i,arm=a,phase="primary" if i<4 else "retest",qualified=i!=2,completed=i!=2)
                r["worker"]["tokens"]=100 if a=="B" else 120
                rows.append(r)
        d=dict(decisions={"ledger":dict(primary=dict(best="B"),combined=dict(best="A"))})
        data=matched(rows,d)
        self.assertEqual(data["primary"]["control"]["worker_per_qualified"],150)
        self.assertEqual(data["combined"]["selected"],{"ledger":"B"})
        self.assertEqual(data["combined"]["arms"]["E"]["worker_ratio"],1.2)
        self.assertIsNone(totals([r for r in rows if r["variant"]==2])["total_per_qualified"])
        with self.assertRaises(Invalid):
            matched(rows[:-1],d)

    def test_registry_rejects_corrupt_or_unregistered_sessions(self):
        lock,original=partial_bundle()
        def check(bundle):
            audit_registry(bundle,lock,plan("v2"))
        check(original)
        wrong=deepcopy(original)
        wrong["status"]="ended"
        with self.assertRaises(Invalid):
            check(wrong)
        wrong=deepcopy(original)
        wrong["meter"]["windows"].pop(1)
        with self.assertRaises(Invalid):
            check(wrong)
        wrong=deepcopy(original)
        proofs=list(wrong["observed"].values())
        proofs[0]["thread"]=proofs[1]["thread"]
        with self.assertRaises(Invalid):
            check(wrong)
        wrong=deepcopy(original)
        wrong["cards"][0]["steps"][0]["memory"]=[]
        with self.assertRaises(Invalid):
            check(wrong)
        wrong=deepcopy(original)
        wrong["meter"]["reservations"][0]["extra"]=True
        with self.assertRaises(Invalid):
            check(wrong)

    def test_rebuild_binds_schema_and_system_and_tracks_incomplete_run(self):
        lock,bundle=partial_bundle()
        with patch("acm.archive.verify",return_value=lock):
            rows,result=rebuild(bundle)
            self.assertEqual(result["measured"]["count"],9)
            self.assertEqual(result["decisions"],{})
            self.assertEqual(rows[0]["whole_tokens"],9*130)
            next(iter(bundle["observed"].values()))["packet"]=digest("wrong system")
            with self.assertRaisesRegex(Invalid,"system"):
                rebuild(bundle)

    def test_unauthenticated_view_cannot_replace_prompts_or_grades(self):
        lock,bundle=partial_bundle()
        card=bundle["cards"][0]
        slot=card["subject"]
        with patch("acm.archive.verify",return_value=lock):
            trials,_=rebuild(bundle)
        rt,prompts=replay(card,slot,card["limits"],name="v2")
        points=per_trial(card,bundle["timing"][slot["id"]])
        view=presentation(card,points,trials[0]["fields"],prompts,judge_request(rt.job)[0])
        payload=dict(preview=False,seal=lock["sha256"],name="v2",rows=[view])
        self.assertEqual(verify_document(document(payload),bundle,trials),9)
        with self.assertRaises(Invalid):
            verify_document(b"modified"+document(payload),bundle,trials)
        view["summary"]["quality"]=0
        with self.assertRaises(Invalid):
            verify_document(document(payload),bundle,trials)
        view["turns"][0]["prompt"]+="extra answer"
        with self.assertRaisesRegex(Invalid,"prompt"):
            verify_document(document(payload),bundle,trials)

    def test_session_cost_split_includes_extra_turns_and_cache(self):
        _,bundle=partial_bundle()
        a=bundle["cards"][0]
        b=deepcopy(a)
        b["steps"].pop()
        b["steps"][0]["call"]["usage"]["input_tokens"]-=5
        b["steps"][1]["call"]["usage"]["cached_input_tokens"]=27
        b["steps"][2]["call"]["usage"]["input_tokens"]+=13
        self.assertEqual(split(a,b),dict(first=5,later=-13,unpaired=110,output=20,total=122,
                                         cache=-27,judge=0,call_delta=1))


class Fields(TestCase):
    def test_handoff_is_only_source_if_the_literal_is_absent_everywhere_else(self):
        import json
        prev=dict(rejected=[],call=dict(answer_text=json.dumps({"memo":"A1234 B5678"})))
        card=dict(steps=[prev,{}],delivery={"1":{"rows":[dict(id="row",seal="A1234",stub="B5678")]}})
        fields=[dict(correct=True,turn=2,wave=1,id="row",field=k,present=True,original_sha256=digest(v))
                for k,v in [("seal","A1234"),("stub","B5678")]]
        trial=dict(id="fixture",arm="E",variant=1,fields=fields)
        result=handoff(card,trial,["first","上次交接：A1234 B5678\n上次回执：\n[copy raw]\nB5678"])
        self.assertEqual((result["in_previous_memo"],result["only_in_previous_memo"]),(2,1))
        self.assertTrue(result["events"][0]["only_in_memo"])
        self.assertFalse(result["events"][1]["only_in_memo"])

    def test_catalogue_agrees_with_real_search_and_rejects_drift(self):
        shelf=Shelf("D")
        shelf.put("limits","Do not edit","rule")
        shelf.put("item","M9031","fact")
        render(shelf)
        receipts=shelf.change([OP("drop","item"),OP("search","item","M9031")])
        prompt,view=render(shelf,turn=2)
        m=membership(prompt,view,receipts)
        self.assertEqual(m["item"],["1","off",True,False])
        self.assertEqual(m["limits"],["1","raw",False,True])
        with self.assertRaises(Invalid):
            membership(prompt.replace("item@1 fact 5 off","item@1 fact 5 raw"),view,receipts)

    def test_only_hit_with_literal_counts_and_repeat_hits_do_not_multiply(self):
        slot=dict(task="ledger",variant=1,arm="D",id="fixture")
        rt=Runtime(slot,plan("v1")["tasks"]["ledger"])
        key=rt.job.data[2][0][0]
        other=key[0]+("001" if int(key[1:])>10 else "024")
        book="book/"+key[0]
        prompts=[]
        for turn,ops in enumerate([[OP("drop",book)],
                [OP("search",book,other),OP("search",book,key),OP("search",book,key)],[]],1):
            prompt,_=rt.request()
            prompts.append(prompt)
            w=dict(wave=0,rows=[],note="",finish=False)
            if turn==3:
                w.update(wave=1,rows=[correct(rt.job.data,1,k) for k in rt.job.data[2][0]],note="fixture")
            value=dict(memory=ops,memo="",work=w)
            rt.accept(value,offline_call(prompt,value))
        card=dict(steps=rt.steps)
        def returns():
            return next(x for x in field_observations(card,rt,prompts)
                        if x["id"]==key and x["field"]=="seal")["returns"]
        self.assertEqual(returns(),[dict(op="search",turn=3)])
        # One hit in the same book is unrelated. A literal elsewhere in the request is insufficient.
        rt.steps[1]["memory"]=rt.steps[1]["memory"][:1]
        rt.steps[2]["applied"]=rt.steps[2]["applied"][:1]
        self.assertEqual(returns(),[])

    def test_a_new_drop_cannot_cause_an_earlier_restore(self):
        item=dict(ref="ref@1",mode="raw")
        drop=dict(op="drop",ok=True,ref=item["ref"])
        load=dict(op="read",ref=item["ref"],visible=True,recovered=True)
        def step(n,ops,applied,pages):
            return dict(view=dict(turn=n,pages=pages),memory=ops,applied=applied)
        steps=[step(1,[drop],[],[item]),step(2,[],[],[]),step(3,[drop],[load],[item])]
        self.assertEqual(recovery_events(dict(steps=steps))[0]["previously_reduced_at"],1)


class Limits(TestCase):
    def test_combined_gate_accounts_for_both_reserves_and_prior_pressure(self):
        def eligible(normal=731,technical=15,percent=71,paused=False,missing=False):
            rows=[dict(extra=False)]*normal+[dict(extra=True)]*technical
            one=dict(status="ended",missing={},meter=dict(reservations=rows))
            two=dict(status="ended",missing={"id":"failure"} if missing else {},meter=dict(reservations=[]),
                     cards=[dict(subject=dict(arm="E"),steps=[dict(view=dict(overflow=int(paused)))])])
            return conditions([one,two],[dict(used_percent=percent)] if percent is not None else [])["eligible"]
        self.assertTrue(eligible())
        for kw in [dict(normal=732),dict(technical=16),dict(percent=72),dict(percent=None),
                   dict(paused=True),dict(missing=True)]:
            with self.subTest(kw=kw):
                self.assertFalse(eligible(**kw))

    def test_locked_capacity_schedule_is_paired_and_really_constrained(self):
        from acm.rounds import DispatchTrial
        lock=verify("limit",snapshot=False)
        self.assertEqual(sorted(s["variant"] for s in lock["slots"]),[1,2,3])
        for s in lock["slots"]:
            limits=plan("limit")["tasks"]["ledger"]
            compact=DispatchTrial(s,limits)
            compact.request()
            self.assertFalse(compact.view["overflow"])
            full=DispatchTrial({**s,"arm":"A"},limits)
            full.request()
            self.assertEqual(full.shelf.raw(),compact.shelf.raw())
            self.assertGreater(full.view["overflow"],0)
            self.assertLessEqual(full.view["bytes"],24000)
            self.assertTrue(all(full.shelf.point(p["ref"]).kind=="rule" for p in full.view["pages"]))
