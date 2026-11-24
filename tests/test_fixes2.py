"""Offline tests for fixes 7-10 and Eric's decision (a), 2026-11-23 6:20 PM addendum. Nothing spent, no network.

Run from phantom-eval/:  ../.venv/bin/python -m unittest discover -s tests -v
"""
import asyncio
import contextlib
import csv
import io
import json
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

M = "claude-haiku-5-5"
CONNECTED = [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]
B_TOOLS = sorted(evalkit.ARM_B_TOOLS)
BASE = {"plugins": [{"name": n, "path": "builtin"} for n, _ in sorted(run_arms.BASELINE_PLUGINS)],
        "skills": sorted(run_arms.BASELINE_SKILLS), "agents": sorted(run_arms.BASELINE_AGENTS),
        "apiKeySource": "ANTHROPIC_API_KEY"}


def record(arm="B", tools=None, servers=None, calls=(), error=None, answer="ans", key=None, **extra):
    tools = (B_TOOLS if arm == "B" else []) if tools is None else tools
    servers = (CONNECTED if arm == "B" else []) if servers is None else servers
    r = {"key": key or f"q001|{M}|{arm}", "qid": (key or "q001").split("|")[0], "model": M, "arm": arm,
         "init": dict(BASE, tools=tools, mcp_servers=servers), "tool_calls": [{"name": n} for n in calls],
         "gate": [], "error": error, "answer": None if error else answer, "cost_usd": 0.01, "cost_known": True,
         "duration_ms": 1000}
    r.update(extra)
    return r


# ---------- Fix 7: an Arm B record without the docs server is invalid ----------

class Fix7Validity(unittest.TestCase):
    def test_rule(self):
        self.assertIsNone(evalkit.arm_b_invalid(record()))
        self.assertIsNone(evalkit.arm_b_invalid(record(calls=())))           # zero tool calls is valid
        self.assertIsNone(evalkit.arm_b_invalid(record(arm="A")))            # other arms never invalid here
        bad = [
            record(servers=[{"name": "phantom-docs", "status": "failed"}]),
            record(servers=[{"name": "phantom-docs", "status": "needs-auth"}]),
            record(servers=[{"name": "phantom-docs", "status": "pending"}]),
            record(servers=[]),
            record(tools=[]),                                               # connected but no tools listed
            record(tools=B_TOOLS[:1]),
            record(tools=B_TOOLS + ["ListMcpResourcesTool"]),
            record(tools=B_TOOLS[:1] * 2),                                  # right length, wrong set
            record(init=None),
            {"key": f"q001|{M}|B", "error": "runner crash", "answer": None},  # crash record, arm from key
        ]
        for r in bad:
            self.assertIsNotNone(evalkit.arm_b_invalid(r), r.get("init"))

    def test_invalid_counts_as_failed_attempt(self):
        k = f"q001|{M}|B"
        dead = record(servers=[{"name": "phantom-docs", "status": "failed"}], tools=[])
        self.assertEqual(evalkit.item_status([dead])[k][0], "retry")
        self.assertEqual(evalkit.item_status([dead, dead])[k][0], "no_answer")
        self.assertEqual(evalkit.item_status([dead, record()])[k][0], "answered")

    def test_runner_marks_invalid_and_it_is_retried_once(self):
        async def fake(*a, **k):
            return {"cost_usd": 0.01, "cost_known": True, "error": None, "answer": "from memory",
                    "tool_calls": [], "init": dict(BASE, tools=[], mcp_servers=[{"name": "phantom-docs",
                                                                                    "status": "failed"}])}
        job = run_arms.make_jobs([{"id": "q001", "question": "Q?"}], [M], ["B"], cap=0.1)[0]
        with mock.patch.object(run_arms, "run_agent", fake), contextlib.redirect_stdout(io.StringIO()):
            rec = asyncio.run(run_arms.make_runner("http", "h" * 64, 10)(job))
        self.assertIn("invalid Arm B", rec["invalid"])
        self.assertTrue(rec["error"].startswith("invalid Arm B"))
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, {"key": job["key"], **rec})
            self.assertNotIn(job["key"], run_arms.finished_keys(out))           # one retry
            evalkit.append_jsonl(out, {"key": job["key"], **rec})
            self.assertIn(job["key"], run_arms.finished_keys(out))              # then final NO_ANSWER
            self.assertEqual(judge.latest_answers(str(out)), {})                # never judged

    def test_old_record_without_flag_is_still_invalid(self):
        # a record written before fix 7 (no "invalid" key, no error) with a failed server must not be judged
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            evalkit.append_jsonl(out, record(servers=[{"name": "phantom-docs", "status": "failed"}], tools=[]))
            evalkit.append_jsonl(out, record(key=f"q002|{M}|B"))
            self.assertEqual(set(judge.latest_answers(str(out))), {f"q002|{M}|B"})


# ---------- Fix 8: --check rules are exact ----------

class Fix8Check(unittest.TestCase):
    def probs(self, r):
        return run_arms.check_record(r)

    def test_arm_a_tools_exactly_empty(self):
        self.assertEqual(self.probs(record(arm="A")), [])
        self.assertTrue(self.probs(record(arm="A", tools=None) | {"init": dict(BASE, mcp_servers=[])}))
        self.assertTrue(self.probs(record(arm="A", tools=["Read"])))

    def test_arm_b_tools_exactly_the_two(self):
        self.assertEqual(self.probs(record(calls=B_TOOLS)), [])
        self.assertTrue(self.probs(record(tools=B_TOOLS + ["ListMcpResourcesTool"])))
        self.assertTrue(self.probs(record(tools=B_TOOLS[:1])))

    def test_only_phantom_docs_server_anywhere(self):
        wallet = {"name": "phantom", "status": "connected"}
        self.assertTrue(any("other than" in p for p in self.probs(record(servers=CONNECTED + [wallet]))))
        self.assertTrue(any("other than" in p for p in self.probs(record(arm="A", servers=[wallet]))))
        judge_rec = {"key": f"q001|{M}|A", "judged_key": f"q001|{M}|A", "grade": "CORRECT",
                     "init": dict(BASE, tools=[], mcp_servers=[wallet]), "tool_calls": [], "gate": []}
        self.assertTrue(any("other than" in p for p in self.probs(judge_rec)))
        writer = {"batch": "b01", "init": dict(BASE, tools=["Read", "Glob", "Grep"], mcp_servers=[wallet]),
                  "tool_calls": [], "gate": []}
        self.assertTrue(any("other than" in p for p in self.probs(writer)))

    def test_judge_rules(self):
        ok = {"key": f"q001|{M}|B", "judged_key": f"q001|{M}|B", "grade": "WRONG",
              "init": dict(BASE, tools=[], mcp_servers=[]), "tool_calls": [], "gate": []}
        self.assertEqual(run_arms.record_kind(ok), "judge")
        self.assertEqual(self.probs(ok), [])
        self.assertTrue(self.probs(dict(ok, init=dict(BASE, tools=["Read"], mcp_servers=[]))))
        self.assertTrue(self.probs(dict(ok, init=dict(BASE, tools=[], mcp_servers=CONNECTED))))

    def test_writer_rules(self):
        ok = {"batch": "b01", "init": dict(BASE, tools=["Glob", "Grep", "Read"], mcp_servers=[]),
              "tool_calls": [{"name": "Read"}], "gate": []}
        self.assertEqual(run_arms.record_kind(ok), "writer")
        self.assertEqual(self.probs(ok), [])
        self.assertTrue(self.probs(dict(ok, init=dict(BASE, tools=["Glob", "Grep", "Read", "Bash"],
                                                      mcp_servers=[]))))
        self.assertTrue(self.probs(dict(ok, init=dict(BASE, tools=["Glob", "Grep"], mcp_servers=[]))))
        self.assertTrue(self.probs(dict(ok, tool_calls=[{"name": "Bash"}])))

    @unittest.skipUnless((HERE / "runs" / "make_questions.jsonl").exists(), "no local writer log")
    def test_real_writer_log_passes(self):
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            problems = run_arms.check(HERE / "runs" / "make_questions.jsonl", 100)
        self.assertEqual(problems, 0, buf.getvalue())
        self.assertIn("13 records", buf.getvalue())

    @unittest.skipUnless((HERE / "runs" / "probe.jsonl").exists(), "no local probe record")
    def test_real_probe_is_a_valid_arm_b_record(self):
        probe = evalkit.read_jsonl(HERE / "runs" / "probe.jsonl")[-1]
        self.assertIsNone(evalkit.arm_b_invalid(probe))
        self.assertEqual(set(probe["init"]["tools"]), evalkit.ARM_B_TOOLS)


# ---------- Fix 9: Eric's blind sample is stratified ----------

class Fix9Blind(unittest.TestCase):
    def answers(self, per_cell=10, short=None):
        out = {}
        for m in evalkit.MODELS:
            for arm in evalkit.ARMS:
                n = 2 if (m, arm) == short else per_cell
                for i in range(1, n + 1):
                    k = f"q{i:03d}|{m}|{arm}"
                    out[k] = {"key": k, "qid": f"q{i:03d}", "model": m, "arm": arm, "answer": "x"}
        return out

    def test_five_per_cell_and_mixed_order(self):
        with contextlib.redirect_stdout(io.StringIO()):
            pick = judge.stratified_pick(self.answers(), 30, seed=11)
        cells = [(r["model"], r["arm"]) for r in pick]
        self.assertEqual(len(pick), 30)
        self.assertEqual(sorted(set(cells)), sorted(judge.CELLS))
        for c in judge.CELLS:
            self.assertEqual(cells.count(c), 5)
        blocks = [cells[i * 5:(i + 1) * 5] for i in range(6)]
        self.assertFalse(all(len(set(b)) == 1 for b in blocks), "order still grouped by cell")

    def test_short_cell_gives_what_it_has_and_warns(self):
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            pick = judge.stratified_pick(self.answers(short=(M, "B")), 30, seed=11)
        self.assertEqual(sum(1 for r in pick if (r["model"], r["arm"]) == (M, "B")), 2)
        self.assertEqual(len(pick), 27)
        self.assertIn("warning", buf.getvalue())

    def test_blind_csv_has_no_cell_information(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp)
            a = root / "answers.jsonl"
            for r in self.answers().values():
                evalkit.append_jsonl(a, dict(r, error=None, init={"tools": B_TOOLS, "mcp_servers": CONNECTED}))
            qs = {f"q{i:03d}": {"question": "Q", "reference_answer": "R", "quote": "Quote text"} for i in range(1, 11)}
            ns = type("A", (), {"answers": str(a), "blind_sample": 30, "seed": 11})()
            with mock.patch.multiple(judge, ERIC_CSV=root / "e.csv", BLIND_MAP=root / "m.json",
                                     load_questions=lambda: qs), contextlib.redirect_stdout(io.StringIO()):
                judge.blind_sample(ns)
            rows = list(csv.DictReader((root / "e.csv").open()))
            self.assertEqual(len(rows), 30)
            text = (root / "e.csv").read_text().lower()
            for word in ("haiku", "sonnet", "opus", "arm"):
                self.assertNotIn(word, text)
            mapping = json.loads((root / "m.json").read_text())
            self.assertEqual(len(mapping), 30)


# ---------- Fix 10 and decision (a): report columns ----------

class Fix10Report(unittest.TestCase):
    def render(self, rows, grades):
        with tempfile.TemporaryDirectory() as tmp:
            here = pathlib.Path(tmp)
            (here / "runs").mkdir()
            a, j = here / "runs" / "answers.jsonl", here / "runs" / "judgments.jsonl"
            for r in rows:
                evalkit.append_jsonl(a, r)
            for k, g in grades.items():
                evalkit.append_jsonl(j, {"key": k, "grade": g, "cost_usd": 0.001})
            with mock.patch.object(report, "HERE", here), mock.patch.object(report, "FROZEN", here / "nq"), \
                    mock.patch.object(report, "CHECKER_CSV", here / "nc"), \
                    mock.patch.object(report, "BLIND_MAP", here / "nm"):
                return report.render(str(a))

    def row(self, text, arm):
        line = [x for x in text.splitlines() if x.startswith(f"| {M} | {arm} |")]
        self.assertEqual(len(line), 1, text)
        return [c.strip() for c in line[0].strip("|").split("|")]

    def test_strict_is_correct_over_all_items(self):
        # q1 CORRECT, q2 REFUSED, q3 NO_ANSWER (two errors), q4 PARTLY, q5 answered but ungraded
        rows = [record(arm="A", key=f"q001|{M}|A", answer="one two three four", cost_usd=0.10),
                record(arm="A", key=f"q002|{M}|A", answer="I do not know", cost_usd=0.10),
                record(arm="A", key=f"q003|{M}|A", error="e1", cost_usd=0.05),
                record(arm="A", key=f"q003|{M}|A", error="e2", cost_usd=0.05),
                record(arm="A", key=f"q004|{M}|A", answer="a b", cost_usd=0.10),
                record(arm="A", key=f"q005|{M}|A", answer="a b c d e f", cost_usd=0.10)]
        text = self.render(rows, {f"q001|{M}|A": "CORRECT", f"q002|{M}|A": "REFUSED", f"q004|{M}|A": "PARTLY"})
        cols = self.row(text, "A")
        header = [c.strip() for c in [x for x in text.splitlines() if x.startswith("| Model | Arm |")][0]
                  .strip("|").split("|")]
        self.assertEqual(header[2:4], ["Strict", "Half-credit"])          # strict leads
        got = dict(zip(header, cols))
        self.assertEqual(got["N"], "5")
        self.assertEqual(got["Strict"], "0.200")                          # 1 correct / 5
        self.assertEqual(got["Half-credit"], "0.300")                     # (1 + 0.5) / 5
        self.assertEqual((got["Refused"], got["No answer"], got["Ungraded"]), ("1", "1", "1"))
        self.assertEqual(got["$ per correct"], "0.5000")                  # all attempts $0.50 / 1 correct
        self.assertEqual(got["Mean $/item"], "0.1000")
        self.assertEqual(got["Mean words"], "4")                          # (4 + 4 + 2 + 6) / 4 answered
        # fix 11: the warning names counts per cell; this fixture has no Arm B rows, so B is all PENDING
        self.assertIn(f"{M} A: 0 pending, 1 ungraded", text)
        self.assertIn(f"{M} B: 5 pending, 0 ungraded", text)

    def test_per_correct_na_and_zero_tool_count(self):
        rows = [record(key=f"q001|{M}|B", calls=B_TOOLS[:1]), record(key=f"q002|{M}|B", calls=()),
                record(arm="A", key=f"q001|{M}|A"), record(arm="A", key=f"q002|{M}|A")]
        grades = {f"q001|{M}|B": "WRONG", f"q002|{M}|B": "WRONG", f"q001|{M}|A": "WRONG", f"q002|{M}|A": "WRONG"}
        text = self.render(rows, grades)
        header = [c.strip() for c in [x for x in text.splitlines() if x.startswith("| Model | Arm |")][0]
                  .strip("|").split("|")]
        b = dict(zip(header, self.row(text, "B")))
        a = dict(zip(header, self.row(text, "A")))
        self.assertEqual(b["$ per correct"], "n/a")
        self.assertEqual(b["Arm B 0-tool answers"], "1/2")
        self.assertEqual(a["Arm B 0-tool answers"], "-")

    def test_paired_table_leads_with_strict(self):
        rows = [record(arm="A", key=f"q001|{M}|A"), record(key=f"q001|{M}|B"),
                record(arm="A", key=f"q002|{M}|A"), record(key=f"q002|{M}|B")]
        grades = {f"q001|{M}|A": "PARTLY", f"q001|{M}|B": "CORRECT", f"q002|{M}|A": "CORRECT",
                  f"q002|{M}|B": "PARTLY"}
        text = self.render(rows, grades)
        paired = text.split("Arm B minus Arm A")[1]
        header = [x for x in paired.splitlines() if x.startswith("| Model |")][0]
        self.assertTrue(header.startswith("| Model | Paired | Left out | Strict A | Strict B | Strict B - A |"))
        line = [x for x in paired.splitlines() if x.startswith(f"| {M} |")][0]
        # strict: A 1/2, B 1/2 -> +0.000; half-credit: A 0.75, B 0.75; 1 B better, 1 A better
        self.assertIn(f"| {M} | 2 | 0 | 0.500 | 0.500 | +0.000 |", line)
        self.assertIn("| 1 / 1 / 0 | 0.750 | 0.750 | +0.000 |", line)


if __name__ == "__main__":
    unittest.main()
