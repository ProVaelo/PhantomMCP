"""Offline tests for Eric's decisions (b), (c), (d) of 2026-11-23 6:28 PM. Nothing spent, no network.

Run from phantom-eval/:  ../.venv/bin/python -m unittest discover -s tests -v
"""
import argparse
import asyncio
import collections
import contextlib
import datetime
import io
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import evalkit  # noqa: E402
import judge  # noqa: E402
import report  # noqa: E402
import run_arms  # noqa: E402

SENTENCE = "Do not say how you found the answer, and do not mention tools, searches or sources."
OLD_PROMPT = (
    "You answer questions about Phantom's developer documentation (the Phantom crypto wallet). "
    "Answer in at most 150 words. Be specific: give exact names, values and steps when you know them. "
    "If you have tools, you may use them. If you do not know, say that you do not know. Do not guess."
)
VALID_B = {"tools": sorted(evalkit.ARM_B_TOOLS),
           "mcp_servers": [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]}
EST = evalkit.EST


def at(h, m=0, day=24):
    return lambda: datetime.datetime(2026, 11, day, h, m, tzinfo=EST)


# ---------- (b) one sentence, identical in both arms ----------

class DecisionB(unittest.TestCase):
    def test_sentence_added_rest_unchanged(self):
        self.assertEqual(evalkit.ANSWER_SYSTEM, OLD_PROMPT + " " + SENTENCE)
        self.assertTrue(evalkit.ANSWER_SYSTEM.isascii())

    def test_both_arms_get_the_same_system_and_user_prompt(self):
        seen = {}

        async def fake(prompt, **kw):
            seen.setdefault("calls", []).append((kw["system"], prompt, kw.get("mcp")))
            return {"cost_usd": 0.0, "cost_known": True, "error": None, "answer": "x", "tool_calls": [],
                    "init": dict(VALID_B)}

        jobs = run_arms.make_jobs([{"id": "q001", "question": "Which method signs?"}], ["claude-opus-5-5"],
                                  ["A", "B"], cap=0.1)
        runner = run_arms.make_runner("http", "h" * 64, 10)
        with mock.patch.object(run_arms, "run_agent", fake), contextlib.redirect_stdout(io.StringIO()):
            for job in jobs:
                asyncio.run(runner(job))
        (sys_a, user_a, mcp_a), (sys_b, user_b, mcp_b) = seen["calls"]
        self.assertEqual(sys_a, sys_b)
        self.assertEqual(sys_a, evalkit.ANSWER_SYSTEM)
        self.assertEqual(user_a, user_b)
        self.assertIsNone(mcp_a)                     # the only difference is the MCP server
        self.assertIsNotNone(mcp_b)

    def test_T7_judge_text_still_blind(self):
        text = (judge.JUDGE_SYSTEM + judge.judge_prompt(
            {"question": "Q?", "reference_answer": "R", "quote": "Some quote text here."}, "Use opt1.")).lower()
        for word in ["haiku", "sonnet", "opus", "claude", "arm a", "arm b", "mcp", "phantom-docs", "tool call",
                     "cost", "session", SENTENCE.lower()]:
            self.assertNotIn(word, text, word)


# ---------- (c) the Sonnet second judge ----------

def answers_file(path, per_cell=30):
    for m in evalkit.MODELS:
        for arm in evalkit.ARMS:
            for i in range(1, per_cell + 1):
                k = f"q{i:03d}|{m}|{arm}"
                r = {"key": k, "qid": f"q{i:03d}", "model": m, "arm": arm, "answer": f"answer {i}",
                     "error": None, "cost_usd": 0.01, "tool_calls": []}
                if arm == "B":
                    r["init"] = dict(VALID_B)
                evalkit.append_jsonl(path, r)


class DecisionC(unittest.TestCase):
    def test_100_stratified_and_fixed(self):
        answers = {}
        with tempfile.TemporaryDirectory() as tmp:
            a = pathlib.Path(tmp) / "answers.jsonl"
            answers_file(a)
            answers = judge.latest_answers(str(a))
        with contextlib.redirect_stdout(io.StringIO()):
            p1 = judge.stratified_pick(answers, 100, judge.SECOND_SEED)
            p2 = judge.stratified_pick(answers, 100, judge.SECOND_SEED)
        self.assertEqual([r["key"] for r in p1], [r["key"] for r in p2])        # fixed seed
        cells = collections.Counter((r["model"], r["arm"]) for r in p1)
        self.assertEqual(len(p1), 100)
        self.assertEqual(sorted(cells.values()), [16, 16, 17, 17, 17, 17])
        self.assertEqual(set(cells), set(judge.CELLS))

    def run_second(self, root, total_usd=5.0):
        a = root / "runs" / "answers.jsonl"
        calls = []

        async def fake(prompt, **kw):
            calls.append((kw["model"], kw["system"], prompt))
            return {"cost_usd": 0.01, "cost_known": True, "error": None,
                    "answer": '{"grade": "CORRECT", "reason": "r"}', "model": kw["model"]}

        qs = {f"q{i:03d}": {"question": f"Q{i}", "reference_answer": "R", "quote": "Quote text long enough."}
              for i in range(1, 31)}
        ns = argparse.Namespace(answers=str(a), total_usd=total_usd, per_agent_usd=0.2, concurrency=4, seed=11,
                                blind_sample=None, second_judge=True)
        # run_jobs calls evalkit.deadline_ok with the real clock, so patch it too: without this the test fails
        # on any day after the Nov 24, 2026 deadline (checker, 2026-11-24)
        with mock.patch.multiple(judge, RUNS=root / "runs", HERE=root, run_agent=fake, need_key=lambda: None,
                                 deadline_ok=lambda *x, **k: True, load_questions=lambda: qs), \
                mock.patch.object(evalkit, "deadline_ok", lambda *x, **k: True), \
                contextlib.redirect_stdout(io.StringIO()) as buf:
            asyncio.run(judge.judge_all(ns))
        return calls, buf.getvalue()

    def test_second_judge_run(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "runs").mkdir()
            answers_file(root / "runs" / "answers.jsonl")
            opus = root / "runs" / "judgments.jsonl"
            evalkit.append_jsonl(opus, {"key": "x", "grade": "WRONG", "cost_usd": 4.9})   # Opus spend: not carried
            calls, out = self.run_second(root)
            self.assertEqual(len(calls), 100)
            self.assertEqual({c[0] for c in calls}, {evalkit.SECOND_JUDGE_MODEL})
            self.assertEqual({c[1] for c in calls}, {judge.JUDGE_SYSTEM})                 # same blind prompt
            sonnet = root / "runs" / "judgments_sonnet.jsonl"
            self.assertEqual(len(evalkit.read_jsonl(sonnet)), 100)
            self.assertEqual(len(evalkit.read_jsonl(opus)), 1)                            # Opus file untouched
            self.assertIn("carried from judgments_sonnet.jsonl: $0.00", out)
            calls2, out2 = self.run_second(root)                                          # resume: nothing redone
            self.assertEqual(calls2, [])
            self.assertIn("carried from judgments_sonnet.jsonl: $1.00", out2)

    def test_second_judge_has_its_own_cap(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "runs").mkdir()
            answers_file(root / "runs" / "answers.jsonl")
            # each fake grading costs $0.01; one more may start only while spent + $0.20 cap <= $0.50
            calls, out = self.run_second(root, total_usd=0.5)
            self.assertLess(len(calls), 100)
            self.assertLessEqual(len(calls) * 0.01, 0.5 + 1e-9)
            self.assertIn("STOPPED by the total cap", out)
            spent = evalkit.spent_in(root / "runs" / "judgments_sonnet.jsonl")
            self.assertLessEqual(spent, 0.5 + 1e-9)

    def test_report_agreement_and_opus_of_record(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = pathlib.Path(tmp)
            (here / "runs").mkdir()
            a = here / "runs" / "answers.jsonl"
            answers_file(a, per_cell=2)
            keys = [r["key"] for r in evalkit.read_jsonl(a)]
            for k in keys:
                evalkit.append_jsonl(here / "runs" / "judgments.jsonl", {"key": k, "grade": "CORRECT"})
            for k, g in zip(keys[:4], ["CORRECT", "CORRECT", "PARTLY", "WRONG"]):
                evalkit.append_jsonl(here / "runs" / "judgments_sonnet.jsonl", {"key": k, "grade": g})
            with mock.patch.object(report, "HERE", here), mock.patch.object(report, "FROZEN", here / "nq"), \
                    mock.patch.object(report, "CHECKER_CSV", here / "nc"), \
                    mock.patch.object(report, "BLIND_MAP", here / "nm"):
                text = report.render(str(a))
            section = text.split(f"### Opus judge versus {evalkit.SECOND_JUDGE_MODEL}")[1].split("## Errors")[0]
            self.assertIn("- 4 answers graded by both", section)
            self.assertIn("Exact agreement on four grades: 50%", section)
            self.assertIn("Agreement on CORRECT versus not: 50%", section)
            self.assertIn("Opus CORRECT, Sonnet PARTLY: 1", section)
            # results tables use Opus only: every cell strict 1.000 despite Sonnet's PARTLY/WRONG
            table = text.split("## Arm B minus Arm A")[0]
            for m in evalkit.MODELS:
                for arm in evalkit.ARMS:
                    self.assertIn(f"| {m} | {arm} | 1.000 | 1.000 | 2 |", table)
            self.assertIn("### Opus judge versus the checker (Claude Fable 5.2), grades approved by Eric", text)


# ---------- (d) go/no-go and the hard deadline ----------

class DecisionD(unittest.TestCase):
    def test_deadline_ok(self):
        self.assertTrue(evalkit.deadline_ok(330, at(12)))
        self.assertTrue(evalkit.deadline_ok(330, at(18, 54)))
        self.assertFalse(evalkit.deadline_ok(330, at(18, 55)))
        self.assertFalse(evalkit.deadline_ok(0, at(19, 0)))
        self.assertTrue(evalkit.deadline_ok(330, at(23, 0, day=23)))

    def test_go_no_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "answers.jsonl"
            self.assertIsNone(run_arms.go_no_go(out, ["A", "B"], clock=at(11, 59)))
            msg = run_arms.go_no_go(out, ["A", "B"], clock=at(12, 0))
            self.assertIn("ask Eric", msg)
            self.assertIn("60 questions", msg)
            self.assertIsNone(run_arms.go_no_go(out, ["A"], clock=at(13)))          # Arm A only: no gate
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                self.assertIsNone(run_arms.go_no_go(out, ["B"], "Eric 12:10: 60 questions", clock=at(13)))
            self.assertIn("Eric 12:10: 60 questions", buf.getvalue())
            evalkit.append_jsonl(out, {"key": "q001|claude-opus-5-5|B", "arm": "B"})  # B started before noon
            self.assertIsNone(run_arms.go_no_go(out, ["A", "B"], clock=at(13)))

    def test_run_jobs_stops_at_deadline(self):
        calls = []

        async def runner(job):
            calls.append(job["key"])
            return {"cost_usd": 0.0}

        with tempfile.TemporaryDirectory() as tmp:
            jobs = [{"key": f"k{i}", "lane": "A", "cap": 0.1} for i in range(3)]
            ran, skipped, stopped = asyncio.run(evalkit.run_jobs(
                jobs, runner, out_path=pathlib.Path(tmp) / "x.jsonl", budget=evalkit.Budget(10), lanes={"A": 1},
                margin_s=330, clock=at(18, 56)))
        self.assertEqual((ran, stopped, calls), (0, "deadline", []))

    def test_scripts_refuse_after_deadline(self):
        ns = argparse.Namespace(probe=True, pilot=False, full=False, check=None, timeout=300, transport="http",
                                probe_model="claude-haiku-5-5", late_ok=None)
        with mock.patch.object(run_arms, "deadline_ok", lambda *a, **k: False), \
                mock.patch.object(run_arms, "run_agent", side_effect=AssertionError("agent started")):
            with self.assertRaises(SystemExit) as cm:
                asyncio.run(run_arms.main_async(ns))
        self.assertIn("DEADLINE", str(cm.exception))
        ns2 = argparse.Namespace(answers="runs/answers.jsonl", total_usd=1, per_agent_usd=0.2, concurrency=1,
                                 seed=1, blind_sample=None, second_judge=False)
        with mock.patch.object(judge, "deadline_ok", lambda *a, **k: False), \
                mock.patch.object(judge, "run_agent", side_effect=AssertionError("agent started")):
            with self.assertRaises(SystemExit):
                asyncio.run(judge.judge_all(ns2))

    def test_full_run_refused_after_go_no_go(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "answers.jsonl"
            ns = argparse.Namespace(probe=False, pilot=False, full=True, check=None, models="claude-haiku-5-5",
                                    arms="A,B", limit=None, total_usd=5, per_agent_usd=0.2, concurrency_a=1,
                                    transport="http", probe_model="claude-haiku-5-5", timeout=10,
                                    questions_total=100, late_ok=None)
            late = lambda *a, **k: "GO/NO-GO: ... ask Eric"   # noqa: E731
            with mock.patch.multiple(run_arms, FULL_OUT=out, HERE=pathlib.Path(tmp), go_no_go=late,
                                     deadline_ok=lambda *a, **k: True, need_key=lambda: None,
                                     load_questions=lambda: ([{"id": "q001", "question": "Q"}], "h" * 64),
                                     run_agent=mock.Mock(side_effect=AssertionError("agent started"))):
                with self.assertRaises(SystemExit) as cm:
                    asyncio.run(run_arms.main_async(ns))
            self.assertIn("ask Eric", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
