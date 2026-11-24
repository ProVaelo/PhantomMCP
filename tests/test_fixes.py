"""Offline tests for the fixes of 2026-11-23, 6:00 PM (claude.ai checker). No network, no API key, nothing spent.

Run from phantom-eval/:  ../.venv/bin/python -m unittest discover -s tests -v
The Timeout test starts a FAKE local CLI (a sleeping Python script), never the real one.
"""
import argparse
import asyncio
import contextlib
import io
import json
import os
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

HERE = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(HERE))

import evalkit  # noqa: E402
import judge  # noqa: E402
import make_questions  # noqa: E402
import report  # noqa: E402
import run_arms  # noqa: E402

FENCED_QUOTE = "```bash\nnpm install @phantom/browser-sdk\n```"
B07_LIKE = json.dumps([
    {"source_file": "s/a.md", "question": "How do you install the browser SDK?", "reference_answer": "npm install",
     "quote": FENCED_QUOTE, "kind": "steps"},
    {"source_file": "s/a.md", "question": "Which mode is the default?", "reference_answer": "PRIVATE",
     "quote": "* **PRIVATE**: Invited team members only (max 20)", "kind": "value"},
])


# ---------- Fix 1: extract_json and --recollect ----------

class Fix1ExtractJson(unittest.TestCase):
    def test_array_whose_quote_contains_a_fence(self):
        got = evalkit.extract_json(B07_LIKE)
        self.assertEqual(len(got), 2)
        self.assertEqual(got[0]["quote"], FENCED_QUOTE)

    def test_outer_fence_with_inner_fence(self):
        got = evalkit.extract_json("```json\n" + B07_LIKE + "\n```")
        self.assertEqual(len(got), 2)

    def test_text_before_json_still_works(self):
        self.assertEqual(evalkit.extract_json('Here you go: {"grade": "CORRECT"} thanks'), {"grade": "CORRECT"})

    def test_fence_not_at_start_is_not_used_as_a_cut(self):
        # the old regex took the text between the first two fence marks ("bash\nnpm ...") and failed
        text = B07_LIKE + "\n\nNote: one quote above contains ``` marks."
        self.assertEqual(len(evalkit.extract_json(text)), 2)

    @unittest.skipUnless((HERE / "runs" / "make_questions.jsonl").exists(), "no local make_questions log")
    def test_real_b07_answer_now_parses(self):
        rows = evalkit.read_jsonl(HERE / "runs" / "make_questions.jsonl")
        b07 = [r for r in rows if r.get("batch") == "b07"]
        self.assertTrue(b07)
        items = evalkit.extract_json(b07[-1]["answer"])
        self.assertIsInstance(items, list)
        self.assertEqual(len(items), 10)


class Fix1Recollect(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = pathlib.Path(self.tmp.name)
        self.corpus = root / "corpus"
        (self.corpus / "s").mkdir(parents=True)
        (self.corpus / "s" / "a.md").write_text(
            "# A\n\nInstall:\n\n" + FENCED_QUOTE + "\n\n* **PRIVATE**: Invited team members only (max 20)\n")
        (self.corpus / "s" / "b.md").write_text("# B\n\nThe signMessage method returns a signature object.\n")
        self.log, self.draft, self.rej = root / "mq.jsonl", root / "draft.json", root / "rej.json"
        b01_items = [{"source_file": "s/b.md", "question": "What does signMessage return?",
                      "reference_answer": "a signature", "quote": "The signMessage method returns a signature object.",
                      "kind": "api-name"}]
        # b01 parsed fine; b02 was lost by the old parser (items None) but its answer is valid JSON
        evalkit.append_jsonl(self.log, {"batch": "b01", "files": ["s/b.md"], "items": b01_items,
                                        "answer": json.dumps(b01_items), "session_id": "s1", "cost_usd": 0.2})
        evalkit.append_jsonl(self.log, {"batch": "b02", "files": ["s/a.md"], "items": None,
                                        "parse_error": "no JSON found", "answer": B07_LIKE, "session_id": "s2",
                                        "cost_usd": 0.18})
        # the draft written before the fix: only b01, with id q001
        self.draft.write_text(json.dumps([dict(b01_items[0], quote=evalkit.squash(b01_items[0]["quote"]),
                                               id="q001", batch="b01", writer_session="s1")]))
        self.patch = mock.patch.multiple(make_questions, LOG=self.log, DRAFT=self.draft, REJECTED=self.rej,
                                         CORPUS=self.corpus, HERE=root)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_recollect_recovers_lost_batch_keeps_ids_and_starts_no_agent(self):
        log_before = self.log.read_bytes()
        with mock.patch.object(make_questions, "run_agent", side_effect=AssertionError("agent started")), \
                contextlib.redirect_stdout(io.StringIO()):
            make_questions.recollect()
        items = json.loads(self.draft.read_text())
        self.assertEqual([it["id"] for it in items], ["q001", "q002", "q003"])
        self.assertEqual(items[0]["batch"], "b01")
        self.assertEqual({it["batch"] for it in items[1:]}, {"b02"})
        self.assertEqual(json.loads(self.rej.read_text()), [])
        self.assertEqual(self.log.read_bytes(), log_before)          # the log is never rewritten

    def test_paid_mode_does_not_rerun_recovered_batch(self):
        recs = make_questions.logged_batches(evalkit.read_jsonl(self.log))
        self.assertEqual([r["batch"] for r in recs if r["items"] is not None], ["b01", "b02"])

    def test_exact_duplicate_never_costs_an_existing_id(self):
        dup = json.loads(B07_LIKE)
        dup.append({"source_file": "s/a.md", "question": "What does signMessage return?",
                    "reference_answer": "x", "quote": "* **PRIVATE**: Invited team members only (max 20)",
                    "kind": "value"})
        with mock.patch.object(make_questions, "validate", wraps=make_questions.validate):
            recs = [{"batch": "b00", "files": ["s/a.md"], "items": dup, "session_id": "s0"}] + \
                   [r for r in make_questions.logged_batches(evalkit.read_jsonl(self.log)) if r["batch"] == "b01"]
            with contextlib.redirect_stdout(io.StringIO()):
                make_questions.collect(recs)
        items = json.loads(self.draft.read_text())
        kept = {it["question"]: it for it in items}
        self.assertEqual(kept["What does signMessage return?"]["id"], "q001")
        self.assertEqual(kept["What does signMessage return?"]["batch"], "b01")


# ---------- Fix 2: one retry, then NO_ANSWER ----------

VALID_B_INIT = {"tools": sorted(evalkit.ARM_B_TOOLS),
                "mcp_servers": [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]}


def ans(key, error=None, answer="a", cost=0.01, **kw):
    qid, model, arm = key.split("|")
    base = {"key": key, "qid": qid, "model": model, "arm": arm, "error": error,
            "answer": None if error else answer, "cost_usd": cost, "tool_calls": []}
    if arm == "B":
        base["init"] = dict(VALID_B_INIT)        # a valid Arm B record (fix 7)
    return dict(base, **kw)


class Fix2Retry(unittest.TestCase):
    K = "q001|claude-opus-5-5|B"

    def test_status(self):
        st = evalkit.item_status([ans(self.K, error="result subtype error_max_turns")])
        self.assertEqual(st[self.K][0], "retry")
        st = evalkit.item_status([ans(self.K, error="e1"), ans(self.K, error="e2")])
        self.assertEqual(st[self.K][0], "no_answer")
        st = evalkit.item_status([ans(self.K, error="e1"), ans(self.K)])
        self.assertEqual(st[self.K][0], "answered")

    def test_finished_keys_after_two_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, ans(self.K, error="e1"))
            self.assertNotIn(self.K, run_arms.finished_keys(out))         # one retry allowed
            evalkit.append_jsonl(out, ans(self.K, error="e2"))
            self.assertIn(self.K, run_arms.finished_keys(out))            # final now: never paid for again

    def test_at_most_one_retry_through_run_jobs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            calls = []

            async def failing(job):
                calls.append(job["key"])
                return {"error": "result subtype error_max_turns", "answer": None, "cost_usd": 0.05}

            jobs = run_arms.make_jobs([{"id": "q001", "question": "Q?"}], ["claude-opus-5-5"], ["B"], cap=0.1)
            for _ in range(4):                                             # four starts
                asyncio.run(evalkit.run_jobs(jobs, failing, out_path=out, budget=evalkit.Budget(10),
                                             lanes={"B": 1}, done_keys=run_arms.finished_keys(out)))
            self.assertEqual(len(calls), 2)

    def test_judge_never_sees_no_answer(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            for r in (ans(self.K, error="e1"), ans(self.K, error="e2"), ans("q002|claude-opus-5-5|B"),
                      ans("q003|claude-opus-5-5|B", error="e1")):
                evalkit.append_jsonl(out, r)
            self.assertEqual(set(judge.latest_answers(str(out))), {"q002|claude-opus-5-5|B"})

    def test_report_scores_no_answer_as_zero_in_both_tables(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = pathlib.Path(tmp)
            (here / "runs").mkdir()
            a, j = here / "runs" / "answers.jsonl", here / "runs" / "judgments.jsonl"
            m = "claude-opus-5-5"
            for q in ("q001", "q002"):
                evalkit.append_jsonl(a, ans(f"{q}|{m}|A"))
                evalkit.append_jsonl(j, {"key": f"{q}|{m}|A", "grade": "CORRECT", "cost_usd": 0.001})
            evalkit.append_jsonl(a, ans(f"q001|{m}|B"))
            evalkit.append_jsonl(j, {"key": f"q001|{m}|B", "grade": "CORRECT", "cost_usd": 0.001})
            evalkit.append_jsonl(a, ans(f"q002|{m}|B", error="result subtype error_max_turns"))
            evalkit.append_jsonl(a, ans(f"q002|{m}|B", error="result subtype error_max_turns"))
            with mock.patch.object(report, "HERE", here), mock.patch.object(report, "FROZEN", here / "nq"), \
                    mock.patch.object(report, "CHECKER_CSV", here / "nc"), \
                    mock.patch.object(report, "BLIND_MAP", here / "nm"):
                text = report.render(str(a))
            # per-arm table: B scored 2 items, 1 correct, 1 NO_ANSWER, score 0.5
            # per-arm table: strict first, then half-credit, then N, C, P, W, R, NO_ANSWER, ungraded
            self.assertIn(f"| {m} | B | 0.500 | 0.500 | 2 | 1 | 0 | 0 | 0 | 1 | 0 |", text)
            self.assertIn(f"| {m} | A | 1.000 | 1.000 | 2 | 2 | 0 | 0 | 0 | 0 | 0 |", text)
            # paired table: both questions paired, strict B - A = -0.5; NO_ANSWER A 0, B 1
            self.assertIn(f"| {m} | 2 | 0 | 1.000 | 0.500 | -0.500 |", text)
            self.assertIn("| 0 | 1 | ", text.split("Arm B minus Arm A")[1])
            self.assertIn("1 final NO_ANSWER", text)


# ---------- Fix 3: the total cap spans restarts ----------

class Fix3Carry(unittest.TestCase):
    def test_spent_in(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            self.assertEqual(evalkit.spent_in(out), 0.0)
            for c in (0.1, None, 0.25):
                evalkit.append_jsonl(out, {"key": "k", "cost_usd": c})
            self.assertAlmostEqual(evalkit.spent_in(out), 0.35)

    def args(self, **kw):
        base = dict(probe=False, pilot=False, full=True, check=None, models="claude-haiku-5-5", arms="A",
                    limit=None, total_usd=0.5, per_agent_usd=0.2, concurrency_a=1, transport="http",
                    probe_model="claude-haiku-5-5", timeout=10, questions_total=100, late_ok=None)
        base.update(kw)
        return argparse.Namespace(**base)

    def test_run_arms_carries_spend_from_its_output_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "answers.jsonl"
            evalkit.append_jsonl(out, {"key": "old|claude-haiku-5-5|A", "cost_usd": 0.4, "error": None,
                                       "answer": "x"})
            qs = [{"id": f"q{i:03d}", "question": "Q?"} for i in range(1, 4)]
            calls = []

            async def fake(*a, **k):
                calls.append(1)
                return {"cost_usd": 0.01, "error": None, "answer": "x", "tool_calls": []}

            buf = io.StringIO()
            with mock.patch.multiple(run_arms, FULL_OUT=out, HERE=pathlib.Path(tmp), run_agent=fake,
                                     need_key=lambda: None, load_questions=lambda: (qs, "h" * 64),
                                     deadline_ok=lambda *a, **k: True), \
                    contextlib.redirect_stdout(buf):
                asyncio.run(run_arms.main_async(self.args()))
            self.assertEqual(calls, [])                       # 0.4 carried + 0.2 cap > 0.5
            self.assertIn("carried from answers.jsonl: $0.40", buf.getvalue())
            self.assertIn("STOPPED", buf.getvalue())

    def test_judge_carries_spend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            (root / "runs").mkdir()
            a = root / "runs" / "answers.jsonl"
            evalkit.append_jsonl(a, ans("q001|claude-opus-5-5|A"))
            evalkit.append_jsonl(root / "runs" / "judgments.jsonl", {"key": "other", "cost_usd": 1.9})
            called = []

            async def fake(*x, **k):
                called.append(1)
                return {"cost_usd": 0.01, "error": None, "answer": '{"grade": "CORRECT", "reason": "r"}'}

            ns = argparse.Namespace(answers=str(a), total_usd=2.0, per_agent_usd=0.2, concurrency=1, seed=1,
                                    blind_sample=None)
            buf = io.StringIO()
            with mock.patch.multiple(judge, RUNS=root / "runs", HERE=root, run_agent=fake, need_key=lambda: None,
                                     deadline_ok=lambda *a, **k: True,
                                     load_questions=lambda: {"q001": {"question": "Q", "reference_answer": "R",
                                                                       "quote": "Q" * 20}}), \
                    contextlib.redirect_stdout(buf):
                asyncio.run(judge.judge_all(ns))
            self.assertEqual(called, [])
            self.assertIn("carried from judgments.jsonl: $1.90", buf.getvalue())

    def test_make_questions_carries_spend(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            log = root / "mq.jsonl"
            evalkit.append_jsonl(log, {"batch": "b01", "files": ["x.md"], "answer": "[]", "cost_usd": 14.0})
            pages = [{"section": "s", "file": f"p{i}.md", "bytes": 1000} for i in range(20)]
            called = []

            async def fake(*x, **k):
                called.append(1)
                return {"cost_usd": 0.5, "answer": "[]", "gate": [], "error": None}

            ns = argparse.Namespace(target=20, batch_size=10, per_batch_usd=1.5, total_usd=15.0, dry_run=False)
            buf = io.StringIO()
            with mock.patch.multiple(make_questions, LOG=log, DRAFT=root / "d.json", REJECTED=root / "r.json",
                                     run_agent=fake, need_key=lambda: None, live_pages=lambda: pages), \
                    contextlib.redirect_stdout(buf):
                asyncio.run(make_questions.write_all(ns))
            self.assertEqual(called, [])                      # 14.0 + 1.5 > 15.0
            self.assertIn("carried from mq.jsonl: $14.00", buf.getvalue())


# ---------- Fix 4: --check ----------

BASE_INIT = {"plugins": [{"name": n, "path": "builtin"} for n, _ in sorted(run_arms.BASELINE_PLUGINS)],
             "skills": sorted(run_arms.BASELINE_SKILLS), "agents": sorted(run_arms.BASELINE_AGENTS),
             "apiKeySource": "ANTHROPIC_API_KEY"}


def rec(arm, tools=(), servers=(), calls=(), key=None, **init_kw):
    init = dict(BASE_INIT, tools=list(tools), mcp_servers=list(servers))
    init.update(init_kw)
    return {"key": key or f"q001|claude-haiku-5-5|{arm}", "arm": arm, "model": "claude-haiku-5-5", "init": init,
            "tool_calls": [{"name": n} for n in calls], "gate": [], "error": None, "cost_usd": 0.01,
            "duration_ms": 1000, "cost_known": True,
            "usage": {"input_tokens": 8, "cache_creation_input_tokens": 900, "cache_read_input_tokens": 0}}


class Fix4Check(unittest.TestCase):
    OK = [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]
    T = ["mcp__phantom-docs__search_phantom_developer", "mcp__phantom-docs__query_docs_filesystem_phantom_developer"]

    def test_a_crash_record_without_arm_or_model(self):
        crash = {"key": "q001|claude-opus-5-5|B", "error": "runner RuntimeError: bug", "cost_usd": 0.5,
                 "cost_known": False}
        self.assertEqual(run_arms.record_arm(crash), "B")
        self.assertEqual(run_arms.record_model(crash), "claude-opus-5-5")
        self.assertTrue(run_arms.check_record(crash))                 # flagged, no KeyError
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, crash)
            evalkit.append_jsonl(out, rec("A"))
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                problems = run_arms.check(out, 100)
            self.assertGreaterEqual(problems, 1)
            self.assertIn("q001|claude-opus-5-5|B", buf.getvalue())

    def test_a_crash_record_from_run_jobs_keeps_ids(self):
        async def boom(job):
            raise RuntimeError("bug")
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            jobs = run_arms.make_jobs([{"id": "q001", "question": "Q?"}], ["claude-opus-5-5"], ["B"], cap=0.1)
            asyncio.run(evalkit.run_jobs(jobs, boom, out_path=out, budget=evalkit.Budget(1), lanes={"B": 1}))
            r = evalkit.read_jsonl(out)[0]
            self.assertEqual((r["qid"], r["model"], r["arm"]), ("q001", "claude-opus-5-5", "B"))
            self.assertNotIn("question", r)

    def test_b_only_anthropic_api_key_passes(self):
        self.assertEqual(run_arms.check_record(rec("A")), [])
        for source in (None, "none", "/login managed key", "apiKeyHelper"):
            probs = run_arms.check_record(rec("A", apiKeySource=source))
            self.assertTrue(any("apiKeySource" in p for p in probs), source)

    def test_c_probe_baseline_passes_and_extras_are_flagged(self):
        self.assertEqual(run_arms.check_record(rec("B", self.T, self.OK, self.T[:1])), [])
        extra_skill = rec("A", skills=sorted(run_arms.BASELINE_SKILLS) + ["superpowers:brainstorming"])
        self.assertTrue(any("skills outside" in p for p in run_arms.check_record(extra_skill)))
        user_plugin = rec("A", plugins=BASE_INIT["plugins"] + [{"name": "arxitect", "path": "/home/x/.claude/p"}])
        self.assertTrue(any("plugins outside" in p for p in run_arms.check_record(user_plugin)))
        moved = rec("A", plugins=[{"name": "cc-plugin-privacy", "path": "/tmp/evil"}])
        self.assertTrue(any("plugins outside" in p for p in run_arms.check_record(moved)))
        extra_agent = rec("A", agents=sorted(run_arms.BASELINE_AGENTS) + ["arxitect:architect"])
        self.assertTrue(any("agents outside" in p for p in run_arms.check_record(extra_agent)))

    @unittest.skipUnless((HERE / "runs" / "probe.jsonl").exists(), "no local probe record")
    def test_c_real_probe_record_passes(self):
        probe = evalkit.read_jsonl(HERE / "runs" / "probe.jsonl")[-1]
        self.assertEqual(run_arms.check_record(probe), [])

    def test_d_arm_a_input_tokens_printed(self):
        self.assertEqual(run_arms.input_tokens(rec("A")), (908, [8, 900, 0]))
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, rec("A"))
            evalkit.append_jsonl(out, rec("B", self.T, self.OK, key="q001|claude-haiku-5-5|B"))
            with contextlib.redirect_stdout(io.StringIO()) as buf:
                run_arms.check(out, 100)
            text = buf.getvalue()
            self.assertIn("q001|claude-haiku-5-5|A", text.split("Arm A input tokens")[1].split("\n\n")[0])
            self.assertIn("908  (8 + 900 + 0)", text)
            self.assertNotIn("q001|claude-haiku-5-5|B ", text.split("Arm A input tokens")[1].split("\n\n")[0])


# ---------- Fix 5: a timed-out agent's CLI process is stopped ----------

FAKE_CLI = """#!/usr/bin/env python3
import os, sys, time, pathlib
if "-v" in sys.argv or "--version" in sys.argv:
    print("2.1.330 (Claude Code)"); sys.exit(0)
pathlib.Path(os.environ["FAKE_PID_DIR"], f"{os.getpid()}.pid").write_text("x")
time.sleep(600)
"""


class Fix5Timeout(unittest.TestCase):
    def test_timeout_stops_the_cli_child(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            cli = root / "claude"
            cli.write_text(FAKE_CLI)                  # system python3: the venv path has spaces, unusable in #!
            cli.chmod(0o755)
            pids = root / "pids"
            pids.mkdir()
            env = {"FAKE_PID_DIR": str(pids), "CLAUDE_AGENT_SDK_SKIP_VERSION_CHECK": "1"}
            with mock.patch.dict(os.environ, env), mock.patch.dict(evalkit.AGENT_ENV, env):
                rec = asyncio.run(evalkit.run_agent("hi", model="claude-haiku-5-5", system="S", cwd=root / "w",
                                                    max_usd=0.3, timeout_s=2, cli_path=str(cli)))
            self.assertEqual(rec["error"], "timeout after 2s")
            self.assertEqual(rec["cost_usd"], 0.3)                    # unknown spend charged at the full cap
            started = [int(p.stem) for p in pids.glob("*.pid")]
            self.assertEqual(len(started), 1)
            pid = started[0]
            alive = os.path.exists(f"/proc/{pid}") and \
                pathlib.Path(f"/proc/{pid}/stat").read_text().split()[2] != "Z"
            if alive:
                os.kill(pid, 9)
            self.assertFalse(alive, "the CLI child was still running after the timeout")


if __name__ == "__main__":
    unittest.main()
