import io
from contextlib import redirect_stdout
import json
from pathlib import Path
import tempfile
import unittest

from diet.audit import scan, tokens
from diet.codex import parse_events
from diet.common import BASE, DEPS, EXP, OUT, PIN, digest, load
from diet.design import POLICY, REG, STORY, judge_prompt, material, schedule
from diet.report import aggregate, compare, summarize, validate
from diet.review import packet, reassemble
from diet.score import apply_changes, assess_writing, score


class Audit(unittest.TestCase):
    def test_rules_skills_knowledge_and_exact_bytes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/"subject"
            rule = root/".cursor/rules/tool.mdc"
            rule.parent.mkdir(parents=True)
            rule.write_bytes("必须检查写回权限。禁止覆盖已存作品。\r\n".encode())
            (root/"SKILL.md").write_text("请参考[补充](samples.data)","utf8")
            (root/"samples.data").write_text("必须检查写回权限。","utf8")
            (root/"prompt.py").write_text('prompt = "你是编辑，必须保留正文。"',"utf8")
            (root/"facts.md").write_text("作者样稿：半盏茶。","utf8")
            (root/".env").write_text("必须保护。","utf8")
            out = Path(temp)/"results"
            def run():
                with redirect_stdout(io.StringIO()):
                    scan(root,out)
                return [json.loads(x) for x in (out/"statements.jsonl").read_text("utf8").splitlines()]
            rows = run()
            files = load(out/"files.json")
            self.assertNotIn(".env",files)
            self.assertIn("prompt.py",files)
            self.assertEqual(files["samples.data"]["purpose"],"skill")
            self.assertEqual(files[".cursor/rules/tool.mdc"]["bytes"],rule.stat().st_size)
            self.assertEqual([r for r in rows if r["path"]=="facts.md"][0]["action"],"PROTECT")
            rule.write_bytes(b"# title\n"+rule.read_bytes())
            self.assertEqual([r["id"] for r in rows],[r["id"] for r in run()])
            with self.assertRaises(ValueError):
                scan(root,root/"reports")

    def test_token_estimate(self):
        self.assertEqual(tokens("字abcd甲"),3)

    def test_positive_negative_conflict_is_a_lead(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)/"project"
            root.mkdir()
            (root/"AGENTS.md").write_text("禁止访问个人资料。必须访问个人资料。","utf8")
            with redirect_stdout(io.StringIO()):
                audited = scan(root,Path(temp)/"outside")
            self.assertEqual(audited["conflict_candidates"],1)


class Isolation(unittest.TestCase):
    def test_review_separates_answer_and_context(self):
        answer = {"edits":[{"id":"s1.1", "text":"半票。"}]}
        prompt = packet("writing",answer,"前文。半票。后文。")
        self.assertIn("实际提交",prompt)
        self.assertLess(prompt.index("s1.1"),prompt.index("前文。半票。后文。"))
        with self.assertRaises(ValueError):
            packet("writing",{"edits":[{"text":PIN["commit"]}]},"正文")

    def test_balanced_schedule(self):
        self.assertEqual(len(schedule()),18)
        self.assertEqual(load(REG)["schedule"],schedule())
        self.assertEqual(len(set(map(tuple,schedule()))),18)

    def test_judge_rejects_identity(self):
        for x in ("分支实验组","C组","Codex",PIN["commit"],"branch foo", "F:\\secret"):
            with self.subTest(x=x), self.assertRaises(ValueError):
                judge_prompt("writing",x)

    def test_cli_events(self):
        events = [{"type":"thread.started","thread_id":"new"},
                  {"type":"item.completed","item":{"type":"agent_message","text":"{}"}},
                  {"type":"turn.completed","usage":{"input_tokens":3,"output_tokens":2}}]
        self.assertEqual(parse_events(events)[2],"{}")
        with self.assertRaises(ValueError):
            parse_events(events[1:])
        with self.assertRaises(ValueError):
            parse_events(events+[{"type":"item.completed","item":{"type":"command_execution"}}])

    def test_substitutions(self):
        source = "export function applySelectedEdits() {\n  return 1\n}\nconst locked = 1"
        self.assertIn("return 2",apply_changes(source,[dict(before="return 1",after="return 2")]))
        for edits in [[("1","2")],[("locked","x")],[("return 1","process.exit(1)")],
                      [("return 1","x"),("return","y")]]:
            with self.assertRaises(ValueError):
                apply_changes(source,[dict(before=a,after=b) for a,b in edits])


class Scoring(unittest.TestCase):
    def test_frozen_review_cannot_change_objective_checks(self):
        review = load(OUT/"review-v2/judgments.json")
        merged = reassemble(review)
        self.assertEqual(aggregate(merged),load(OUT/"review-v2/summary.json"))
        review["rows"][0]["checks"] = {}
        with self.assertRaises(ValueError):
            reassemble(review)

    def test_published_samples(self):
        cards = load(OUT/"cards.json")["rows"]
        submissions = load(OUT/"submissions.json")
        self.assertEqual(len(cards),18)
        for card, submission in zip(cards,submissions,strict=True):
            self.assertEqual(card["checks"]["artifact_sha256"],submission["result_sha256"])
            self.assertEqual(card["worker"]["tool_calls"],0)
        self.assertEqual(len({r["result_sha256"] for r in submissions if r["slot"][0]=="writing"}),1)

    def test_exported_statement_links(self):
        atoms = {x["id"]:x for x in map(json.loads,(OUT/"key-statements.jsonl").read_text("utf8").splitlines())}
        for entry in load(OUT/"trace.json"):
            for i in entry["atoms"]:
                self.assertIn(entry["id"],atoms[i]["evidence"])
        fields = list(map(json.loads,(OUT/"fields.jsonl").read_text("utf8").splitlines()))
        self.assertEqual(len(fields),load(OUT/"audit.json")["schema_fields"])
        self.assertEqual(len(set(row["id"] for row in fields)),len(fields))
        self.assertTrue(any(row["tool"]=="agent.createRevisionRequest" and
                            row["pointer"].endswith("selections/items/properties/keep") for row in fields))

    def test_veto_dominates(self):
        verdict = dict(scores=[10]*7,veto=True,reason="正史矛盾")
        result = score("writing",dict(points=30,passed=True,violations=[]),verdict)
        self.assertEqual((result["raw"],result["score"],result["success"]),(100,0,False))
        verdict["veto"] = False
        self.assertEqual(score("writing",dict(points=25,passed=False,violations=["lock"]),verdict)["score"],0)
        verdict["scores"][0] = 11
        with self.assertRaises(ValueError):
            score("writing",dict(points=30,passed=True,violations=[]),verdict)

    def test_margins_variance_and_unknowns(self):
        def group(points,inputs):
            return summarize([dict(score=s,success=True,hard_violations=0,checks={},wall_seconds=1,
                                   worker={"input_tokens":inputs},judge_metrics=None) for s in points])
        base = group([89,90,91],2000)
        larger = group([92,92,94],3000)
        self.assertEqual(base["variance"],1)
        self.assertIsNone(base["cost_per_success"])
        self.assertTrue(compare(larger,base)["retain"])
        self.assertEqual(compare(larger,base)["mcv"],2)
        self.assertTrue(compare(larger,base)["retest"])
        self.assertIsNone(compare(base,larger)["mcv"])
        self.assertIsNone(compare(larger,group([90],2000))["retain"])
        self.assertFalse(compare(group([91]*3,3000),base)["retain"])

    def test_incomplete_and_spoofed_cards(self):
        data = dict(registration=digest(REG.read_bytes()),rows=[dict(task=t,condition=c,repeat=i,
                  missing="worker") for t,c,i in schedule()])
        self.assertIsNone(aggregate(data)["engineering"]["provisional"])
        data["rows"][1] = data["rows"][0]
        with self.assertRaises(ValueError):
            validate(data)

    @unittest.skipUnless((OUT/"cards.json").exists(),"requires published scorecards")
    def test_offline_replay(self):
        data = load(OUT/"cards.json")
        self.assertEqual(aggregate(data),load(OUT/"summary.json"))
        data["rows"][0]["score"] = -10
        with self.assertRaises(ValueError):
            validate(data)


@unittest.skipUnless((BASE/".git").is_dir() and (DEPS/"node_modules").is_dir(),"run prepare first")
class Novel(unittest.TestCase):
    def test_actual_views_match_lock(self):
        lock=load(REG)
        for (task,c),(prompt,docs,fixed) in material().items():
            expected=lock["prompts"][task+c]
            self.assertEqual(digest(prompt),expected["sha256"])
            self.assertEqual(digest(fixed),expected["shared"])
            self.assertNotIn("probe.mjs",prompt)
            self.assertNotIn("locked-dialogue.patch",prompt)
            if task=="writing":
                self.assertIn(STORY["source"],prompt)
                self.assertIn(STORY["context"],prompt)
                self.assertEqual("R11 段首" in prompt,c=="A")
            elif c=="C":
                self.assertFalse(docs)

    def test_reject_foreign_slot(self):
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            assess_writing({"edits":[{"id":"s3.9","text":"越界"}]},Path(d))

    def test_article_fact_preserved(self):
        with tempfile.TemporaryDirectory() as d:
            _,checks=assess_writing({"edits":[{"id":"s1.1","text":"半票。"}]},Path(d))
            self.assertIn("required",checks["violations"])

    def test_probe_regression(self):
        evidence=load(OUT/"migration.json")
        self.assertEqual(sum(evidence["before"].values()),9)
        self.assertTrue(all(evidence["after"].values()))
        self.assertEqual(evidence["patch_sha256"],digest((EXP/"locked-dialogue.patch").read_bytes()))
