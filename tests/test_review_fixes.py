"""Offline tests for fixes 11-15 (code review, session 346576bf-e2f5-4600-8b0f-9b9f464e06bb, 2026-11-23).
Nothing spent, no network. Run from phantom-eval/:  ../.venv/bin/python -m unittest discover -s tests -v
"""
import argparse
import asyncio
import contextlib
import csv
import io
import json
import pathlib
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import evalkit  # noqa: E402
import judge  # noqa: E402
import make_questions  # noqa: E402
import report  # noqa: E402
import run_arms  # noqa: E402

VALID_B = {"tools": sorted(evalkit.ARM_B_TOOLS),
           "mcp_servers": [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]}
M = "claude-opus-5-5"


def ans(key, error=None, sid=None, **kw):
    qid, model, arm = key.split("|")
    r = {"key": key, "qid": qid, "model": model, "arm": arm, "error": error, "answer": None if error else "a b c",
         "cost_usd": 0.01, "tool_calls": [], "session_id": sid or f"s-{key}"}
    if arm == "B":
        r["init"] = dict(VALID_B)
    r.update(kw)
    return r


class Env:
    """A temporary phantom-eval layout with questions.json, answers and judgments, and report.py pointed at it."""

    def __init__(self, n_questions=4):
        self.tmp = tempfile.TemporaryDirectory()
        self.here = pathlib.Path(self.tmp.name)
        (self.here / "runs").mkdir()
        self.frozen = self.here / "questions.json"
        items = [{"id": f"q{i:03d}", "question": f"Q{i}", "reference_answer": "R", "quote": "Quote text."}
                 for i in range(1, n_questions + 1)]
        self.frozen.write_text(json.dumps({"count": n_questions, "items": items}))
        self.answers = self.here / "runs" / "answers.jsonl"
        self.judgments = self.here / "runs" / "judgments.jsonl"
        self.patch = mock.patch.multiple(report, HERE=self.here, FROZEN=self.frozen,
                                         FROZEN_HASH=self.here / "questions.sha256", CHECKER_CSV=self.here / "e.csv",
                                         BLIND_MAP=self.here / "m.json")

    def __enter__(self):
        self.patch.start()
        return self

    def __exit__(self, *exc):
        self.patch.stop()
        self.tmp.cleanup()

    def answer(self, key, grade=None, **kw):
        r = ans(key, **kw)
        evalkit.append_jsonl(self.answers, r)
        if grade:
            evalkit.append_jsonl(self.judgments, {"key": key, "grade": grade, "answer_session_id": r["session_id"]})
        return r

    def render(self, first=None):
        return report.render_full(str(self.answers), first)


def cell(text, model, arm):
    header = [c.strip() for c in [x for x in text.splitlines() if x.startswith("| Model | Arm |")][0]
              .strip("|").split("|")]
    line = [x for x in text.splitlines() if x.startswith(f"| {model} | {arm} |")][0]
    return dict(zip(header, [c.strip() for c in line.strip("|").split("|")]))


def paired(text, model):
    part = text.split("Arm B minus Arm A")[1].split("## Judge agreement")[0]
    header = [c.strip() for c in [x for x in part.splitlines() if x.startswith("| Model | Paired")][0]
              .strip("|").split("|")]
    line = [x for x in part.splitlines() if x.startswith(f"| {model} |")][0]
    return dict(zip(header, [c.strip() for c in line.strip("|").split("|")]))


# ---------- Fix 11: full cross product, PENDING, refusal to write ----------

class Fix11Pending(unittest.TestCase):
    def test_retry_and_never_run_are_pending_and_in_n(self):
        with Env() as e:
            for q in ("q001", "q002", "q003", "q004"):
                e.answer(f"{q}|{M}|A", grade="CORRECT")
            e.answer(f"q001|{M}|B", grade="CORRECT")
            e.answer(f"q002|{M}|B", error="result subtype error_max_turns")     # one failure: retry state
            # q003, q004 B never run
            text, incomplete = e.render()
            b = cell(text, M, "B")
            self.assertEqual((b["N"], b["Correct"], b["Pending"], b["Strict"]), ("4", "1", "3", "0.250"))
            self.assertEqual(cell(text, M, "A")["N"], "4")
            self.assertTrue(incomplete)
            self.assertIn(f"{M} B: 3 pending, 0 ungraded", text)
            # the warning sits directly above BOTH tables
            lines = text.splitlines()
            for header in ("| Model | Arm | Strict", "| Model | Paired"):
                i = next(n for n, x in enumerate(lines) if x.startswith(header))
                self.assertTrue(lines[i - 2].startswith("WARNING: incomplete results"), lines[i - 2])
            # paired: only q001 is final in both arms; 3 left out
            p = paired(text, M)
            self.assertEqual((p["Paired"], p["Left out"]), ("1", "3"))

    def test_models_never_run_are_all_pending(self):
        with Env(n_questions=2) as e:
            for q in ("q001", "q002"):
                for arm in "AB":
                    e.answer(f"{q}|{M}|{arm}", grade="CORRECT")
            text, incomplete = e.render()
            h = cell(text, "claude-haiku-5-5", "A")
            self.assertEqual((h["N"], h["Pending"], h["Strict"]), ("2", "2", "0.000"))
            self.assertTrue(incomplete)

    def test_complete_run_has_no_warning(self):
        with Env(n_questions=1) as e:
            for m in evalkit.MODELS:
                for arm in "AB":
                    e.answer(f"q001|{m}|{arm}", grade="CORRECT")
            text, incomplete = e.render()
            self.assertFalse(incomplete)
            self.assertNotIn("WARNING", text)

    def test_first_n_for_the_pilot(self):
        with Env(n_questions=4) as e:
            for m in evalkit.MODELS:
                for arm in "AB":
                    e.answer(f"q001|{m}|{arm}", grade="CORRECT")
            self.assertTrue(e.render()[1])                    # 3 of 4 questions never run
            text, incomplete = e.render(first=1)
            self.assertFalse(incomplete)
            self.assertIn("this report covers the first 1", text)

    def test_write_refuses_unless_allow_incomplete(self):
        with Env() as e:
            e.answer(f"q001|{M}|A", grade="CORRECT")
            base = ["report.py", "--answers", str(e.answers), "--write"]
            with mock.patch.object(sys, "argv", base), contextlib.redirect_stdout(io.StringIO()):
                with self.assertRaises(SystemExit) as cm:
                    report.main()
            self.assertIn("NOT WRITTEN", str(cm.exception))
            self.assertFalse((e.here / "RESULTS.md").exists())
            with mock.patch.object(sys, "argv", base + ["--allow-incomplete"]), \
                    contextlib.redirect_stdout(io.StringIO()):
                report.main()
            self.assertIn("WARNING: incomplete results", (e.here / "RESULTS.md").read_text())

    def test_cap_stop_imbalance_is_visible_not_hidden(self):
        # review 2: lane A races ahead of lane B; a cap stop leaves B with fewer items
        with Env(n_questions=4) as e:
            jobs = run_arms.make_jobs([{"id": f"q{i:03d}", "question": "Q"} for i in range(1, 5)], [M],
                                      ["A", "B"], cap=0.1)

            async def runner(job):
                await asyncio.sleep(0.05 if job["arm"] == "B" else 0.0)
                return dict(ans(job["key"]), cost_usd=0.1)

            asyncio.run(evalkit.run_jobs(jobs, runner, out_path=e.answers, budget=evalkit.Budget(0.55),
                                         lanes={"A": 4, "B": 1}))
            done = collections_counter(evalkit.read_jsonl(e.answers))
            self.assertGreater(done["A"], done["B"])          # the imbalance the comment used to deny
            for r in evalkit.read_jsonl(e.answers):
                evalkit.append_jsonl(e.judgments, {"key": r["key"], "grade": "CORRECT",
                                                   "answer_session_id": r["session_id"]})
            text, incomplete = e.render()
            self.assertTrue(incomplete)
            p = paired(text, M)
            self.assertEqual(int(p["Paired"]), done["B"])     # pairs only questions final in both arms
            self.assertEqual(int(p["Left out"]), 4 - done["B"])

    def test_comment_corrected(self):
        src = (HERE / "run_arms.py").read_text()
        self.assertNotIn("stays balanced", src.replace("does NOT keep a stopped run balanced", ""))


def collections_counter(rows):
    import collections
    return collections.Counter(r["arm"] for r in rows)


# ---------- Fix 12: one writer per file; stale judgments ----------

LOCK_HOLDER = textwrap.dedent("""
    import sys, time
    sys.path.insert(0, sys.argv[1])
    import evalkit
    with evalkit.exclusive_lock(sys.argv[2]):
        print("held", flush=True)
        time.sleep(30)
""")


class Fix12Lock(unittest.TestCase):
    def hold(self, out):
        proc = subprocess.Popen([sys.executable, "-c", LOCK_HOLDER, str(HERE), str(out)], stdout=subprocess.PIPE,
                                text=True)
        self.assertEqual(proc.stdout.readline().strip(), "held")
        return proc

    def test_second_writer_exits_at_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "answers.jsonl"
            proc = self.hold(out)
            try:
                with self.assertRaises(SystemExit) as cm:
                    with evalkit.exclusive_lock(out):
                        self.fail("lock acquired twice")
                self.assertIn("LOCKED", str(cm.exception))
                self.assertIn("nothing was spent", str(cm.exception))
            finally:
                proc.kill()
                proc.wait()
            with evalkit.exclusive_lock(out):                 # free again once the holder is gone
                pass

    def test_run_arms_second_start_spends_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "answers.jsonl"
            proc = self.hold(out)
            ns = argparse.Namespace(probe=False, pilot=False, full=True, check=None, models=M, arms="A",
                                    limit=None, total_usd=5, per_agent_usd=0.2, concurrency_a=1, transport="http",
                                    probe_model=M, timeout=10, questions_total=100, late_ok=None)
            try:
                with mock.patch.multiple(run_arms, FULL_OUT=out, HERE=pathlib.Path(tmp),
                                         deadline_ok=lambda *a, **k: True, need_key=lambda: None,
                                         load_questions=lambda: ([{"id": "q001", "question": "Q"}], "h" * 64),
                                         run_agent=mock.Mock(side_effect=AssertionError("agent started"))):
                    with self.assertRaises(SystemExit) as cm:
                        asyncio.run(run_arms.main_async(ns))
                self.assertIn("LOCKED", str(cm.exception))
            finally:
                proc.kill()
                proc.wait()
            self.assertFalse(out.exists())

    def test_judge_and_writer_take_the_lock(self):
        src_j = (HERE / "judge.py").read_text()
        src_m = (HERE / "make_questions.py").read_text()
        self.assertIn("with exclusive_lock(out):", src_j)
        self.assertEqual(src_m.count("with exclusive_lock(LOG):"), 2)          # paid writers and --recollect

    def test_judge_second_start_spends_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "runs").mkdir()
            a = root / "runs" / "answers.jsonl"
            evalkit.append_jsonl(a, ans(f"q001|{M}|A"))
            proc = self.hold(root / "runs" / "judgments.jsonl")
            ns = argparse.Namespace(answers=str(a), total_usd=2, per_agent_usd=0.2, concurrency=1, seed=1,
                                    blind_sample=None, second_judge=False)
            try:
                with mock.patch.multiple(judge, RUNS=root / "runs", HERE=root, deadline_ok=lambda *x, **k: True,
                                         need_key=lambda: None, load_questions=lambda: {},
                                         run_agent=mock.Mock(side_effect=AssertionError("agent started"))):
                    with self.assertRaises(SystemExit) as cm:
                        asyncio.run(judge.judge_all(ns))
                self.assertIn("LOCKED", str(cm.exception))
            finally:
                proc.kill()
                proc.wait()


class Fix12Stale(unittest.TestCase):
    def test_judgment_stores_answer_session_and_is_tied_to_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "runs").mkdir()
            a = root / "runs" / "answers.jsonl"
            evalkit.append_jsonl(a, ans(f"q001|{M}|A", sid="sess-1"))
            seen = []

            async def fake(prompt, **kw):
                seen.append(prompt)
                return {"cost_usd": 0.01, "error": None, "answer": '{"grade": "CORRECT", "reason": "r"}'}

            ns = argparse.Namespace(answers=str(a), total_usd=2, per_agent_usd=0.2, concurrency=1, seed=1,
                                    blind_sample=None, second_judge=False)
            qs = {"q001": {"question": "Q", "reference_answer": "R", "quote": "Quote text."}}
            # run_jobs calls evalkit.deadline_ok with the real clock, so patch it too (checker, 2026-11-24)
            with mock.patch.multiple(judge, RUNS=root / "runs", HERE=root, deadline_ok=lambda *x, **k: True,
                                     need_key=lambda: None, load_questions=lambda: qs, run_agent=fake), \
                    mock.patch.object(evalkit, "deadline_ok", lambda *x, **k: True), \
                    contextlib.redirect_stdout(io.StringIO()):
                asyncio.run(judge.judge_all(ns))
            rec = evalkit.read_jsonl(root / "runs" / "judgments.jsonl")[-1]
            self.assertEqual(rec["answer_session_id"], "sess-1")
            self.assertNotIn("sess-1", seen[0])                                 # never shown to the judge

    def test_judged_keys_rules(self):
        answers = {"k": {"session_id": "new"}}
        self.assertEqual(judge.judged_keys([{"key": "k", "grade": "CORRECT", "answer_session_id": "old"}], answers),
                         set())                                                 # stale: grade again
        self.assertEqual(judge.judged_keys([{"key": "k", "grade": "CORRECT", "answer_session_id": "new"}], answers),
                         {"k"})
        self.assertEqual(judge.judged_keys([{"key": "k", "grade": "CORRECT"}], answers), {"k"})   # pilot legacy
        two_fails = [{"key": "k", "grade": None, "answer_session_id": "new"}] * 2
        self.assertEqual(judge.judged_keys(two_fails, answers), {"k"})

    def test_report_flags_stale_and_counts_it_ungraded(self):
        with Env(n_questions=1) as e:
            for m in evalkit.MODELS:
                for arm in "AB":
                    e.answer(f"q001|{m}|{arm}", grade="CORRECT")
            # an Opus grade written for an earlier answer of this key
            evalkit.append_jsonl(e.judgments, {"key": f"q001|{M}|A", "grade": "WRONG",
                                               "answer_session_id": "an-older-session"})
            text, incomplete = e.render()
            self.assertIn("STALE: 1 Opus judgments", text)
            self.assertIn(f"q001|{M}|A", text.split("STALE:")[1].splitlines()[0])
            self.assertEqual(cell(text, M, "A")["Ungraded"], "1")
            self.assertTrue(incomplete)


# ---------- Fix 13: append after a partial last line ----------

class Fix13Append(unittest.TestCase):
    def test_partial_line_loses_only_itself(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, {"key": "k1", "cost_usd": 0.1})
            with out.open("a") as fh:
                fh.write('{"key": "k2", "cost_usd": 0.2, "answer": "cut of')     # killed mid-write, no newline
            evalkit.append_jsonl(out, {"key": "k3", "cost_usd": 0.3})
            with contextlib.redirect_stderr(io.StringIO()):
                rows = evalkit.read_jsonl(out)
            self.assertEqual([r["key"] for r in rows], ["k1", "k3"])
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertAlmostEqual(evalkit.spent_in(out), 0.4)
            self.assertTrue(out.read_text().endswith("\n"))

    def test_no_blank_lines_in_normal_use(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            for i in range(3):
                evalkit.append_jsonl(out, {"i": i})
            self.assertEqual(out.read_text().count("\n"), 3)
            self.assertNotIn("\n\n", out.read_text())


# ---------- Fix 14: the second judge's sample is saved once ----------

class Fix14Sample(unittest.TestCase):
    def test_saved_and_reused(self):
        with tempfile.TemporaryDirectory() as tmp:
            runs = pathlib.Path(tmp) / "runs"
            runs.mkdir()
            a = runs / "answers.jsonl"
            answers = {}
            for m in evalkit.MODELS:
                for arm in evalkit.ARMS:
                    for i in range(1, 31):
                        k = f"q{i:03d}|{m}|{arm}"
                        answers[k] = {"key": k, "qid": f"q{i:03d}", "model": m, "arm": arm, "answer": "x"}
            with mock.patch.object(judge, "RUNS", runs), contextlib.redirect_stdout(io.StringIO()) as buf:
                first = judge.second_sample(str(a), answers, 100, 29)
                self.assertTrue((runs / "answers_second_sample.json").exists())
                # answers change before a restart: one item leaves, more arrive; the same keys come back
                answers2 = dict(answers)
                gone = sorted(first)[0]
                del answers2[gone]
                for i in range(31, 60):
                    k = f"q{i:03d}|{M}|B"
                    answers2[k] = {"key": k, "qid": f"q{i:03d}", "model": M, "arm": "B", "answer": "x"}
                second = judge.second_sample(str(a), answers2, 100, 999)      # different seed: ignored
            self.assertEqual(set(second), set(first) - {gone})
            self.assertIn("reusing 100 keys", buf.getvalue())
            self.assertIn("no longer answered", buf.getvalue())
            self.assertEqual(judge.second_sample_path("runs/pilot_answers.jsonl", runs).name,
                             "pilot_answers_second_sample.json")


# ---------- Fix 15: Arm B tools only from valid records ----------

class Fix15Tools(unittest.TestCase):
    def test_invalid_record_tools_not_listed(self):
        with Env(n_questions=1) as e:
            e.answer(f"q001|{M}|B", grade="CORRECT")
            bad = ans(f"q001|{M}|B", init={"tools": sorted(evalkit.ARM_B_TOOLS) + ["Bash"],
                                           "mcp_servers": VALID_B["mcp_servers"]})
            evalkit.append_jsonl(e.answers, bad)
            text, _ = e.render()
            self.assertNotIn("`Bash`", text)
            for t in evalkit.ARM_B_TOOLS:
                self.assertIn(f"`{t}`", text)


# ---------- review 9: the blind CSV test with distinct answers ----------

class Review9Blind(unittest.TestCase):
    def test_blind_csv_rows_match_their_mapped_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            a = root / "answers.jsonl"
            texts = {}
            for m in evalkit.MODELS:
                for arm in evalkit.ARMS:
                    for i in range(1, 11):
                        k = f"q{i:03d}|{m}|{arm}"
                        texts[k] = f"answer for {i} number {len(texts)}"        # every answer distinct
                        evalkit.append_jsonl(a, dict(ans(k), answer=texts[k]))
            qs = {f"q{i:03d}": {"question": f"Question {i}", "reference_answer": "R", "quote": "Quote text."}
                  for i in range(1, 11)}
            ns = argparse.Namespace(answers=str(a), blind_sample=30, seed=11)
            with mock.patch.multiple(judge, ERIC_CSV=root / "e.csv", BLIND_MAP=root / "m.json",
                                     load_questions=lambda: qs), contextlib.redirect_stdout(io.StringIO()):
                judge.blind_sample(ns)
            mapping = json.loads((root / "m.json").read_text())
            rows = list(csv.DictReader((root / "e.csv").open()))
            self.assertEqual(len(rows), 30)
            for row in rows:
                key = mapping[row["blind_id"]]
                self.assertEqual(row["answer"], texts[key])
                self.assertEqual(row["question"], qs[key.split("|")[0]]["question"])
                for word in ("haiku", "sonnet", "opus", "|a", "|b"):
                    self.assertNotIn(word, " ".join(row.values()).lower())


if __name__ == "__main__":
    unittest.main()
