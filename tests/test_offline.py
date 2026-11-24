"""Offline tests: no network, no API key, no agent started, nothing spent.

Run from phantom-eval/:  ../.venv/bin/python -m unittest discover -s tests -v
"""
import asyncio
import json
import pathlib
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))

import evalkit  # noqa: E402
import fetch_docs  # noqa: E402
import make_questions  # noqa: E402
import run_arms  # noqa: E402
import judge  # noqa: E402
import report  # noqa: E402

INDEX = """# Phantom

## Getting started
- [Intro](https://docs.phantom.com/introduction): start
- [Intro again](https://docs.phantom.com/introduction/)
- [Relative](/sdks/react-sdk.md)
- [Off site](https://github.com/phantom/x)
- [Http](http://docs.phantom.com/insecure)
- [Index](https://docs.phantom.com/llms.txt)

## Deprecated: Bitcoin
- [BTC](https://docs.phantom.com/bitcoin/provider)

## Solana
- [Sui thing](https://docs.phantom.com/sui/intro)
- [Sign](https://docs.phantom.com/solana/sign-message)
"""


class FetchDocs(unittest.TestCase):
    def test_parse_index(self):
        links = fetch_docs.parse_index(INDEX)
        urls = [u for _, _, u in links]
        self.assertEqual(urls, ["https://docs.phantom.com/introduction", "https://docs.phantom.com/sdks/react-sdk",
                                "https://docs.phantom.com/bitcoin/provider", "https://docs.phantom.com/sui/intro",
                                "https://docs.phantom.com/solana/sign-message"])
        self.assertEqual(links[0][0], "Getting started")

    def test_md_url_no_double_suffix(self):
        self.assertEqual(fetch_docs.md_url(fetch_docs.canonical("/a/b.md")), "https://docs.phantom.com/a/b.md")

    def test_deprecated(self):
        plan = fetch_docs.plan_files(fetch_docs.parse_index(INDEX))
        flags = {p["url"].rsplit("/", 2)[-2]: p["deprecated"] for p in plan}
        self.assertTrue(flags["bitcoin"])
        self.assertTrue(flags["sui"])
        self.assertFalse(flags["solana"])
        self.assertFalse(flags["sdks"])

    def test_collision_gets_suffix(self):
        links = [("S", "a", "https://docs.phantom.com/a-b"), ("S", "b", "https://docs.phantom.com/a/b")]
        files = [p["file"] for p in fetch_docs.plan_files(links)]
        self.assertEqual(len(set(files)), 2)

    def test_html_detected(self):
        self.assertTrue(fetch_docs.looks_like_html(b"  <!DOCTYPE html><html>"))
        self.assertTrue(fetch_docs.looks_like_html(b"# Title", "text/html; charset=utf-8"))
        self.assertFalse(fetch_docs.looks_like_html(b"# Title", "text/markdown"))

    def test_verify_T1(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = pathlib.Path(tmp)
            corpus, dep = here / "corpus", here / "corpus_deprecated"
            (corpus / "s").mkdir(parents=True)
            data = b"# Page\nhello\n"
            (corpus / "s" / "p.md").write_bytes(data)
            manifest = {"listed": 2, "failed": [{"url": "x"}],
                        "pages": [{"file": "s/p.md", "deprecated": False, "bytes": len(data),
                                   "sha256": evalkit.sha256_bytes(data)}]}
            (corpus / "MANIFEST.json").write_text(json.dumps(manifest))
            with mock.patch.multiple(fetch_docs, HERE=here, CORPUS=corpus, DEPRECATED_DIR=dep,
                                     MANIFEST=corpus / "MANIFEST.json"):
                fetch_docs.verify()                                    # passes
                (corpus / "s" / "p.md").write_bytes(data + b"x")       # tamper
                with self.assertRaises(SystemExit):
                    fetch_docs.verify()
                (corpus / "s" / "p.md").write_bytes(data)
                (corpus / "s" / "extra.md").write_bytes(b"x")          # unlisted file
                with self.assertRaises(SystemExit):
                    fetch_docs.verify()


class Kit(unittest.TestCase):
    def test_extract_json(self):
        self.assertEqual(evalkit.extract_json('Here:\n```json\n[{"a": 1}]\n```\nDone [x]'), [{"a": 1}])
        self.assertEqual(evalkit.extract_json('ok {"a": [1]} trailing } junk'), {"a": [1]})
        with self.assertRaises(ValueError):
            evalkit.extract_json("no json here")

    def test_budget(self):
        b = evalkit.Budget(1.0)
        self.assertTrue(b.can_start(0.5))
        b.add(0.6)
        self.assertFalse(b.can_start(0.5))
        self.assertTrue(b.can_start(0.4))
        b.add(None)
        self.assertAlmostEqual(b.spent, 0.6)

    def test_squash(self):
        self.assertEqual(evalkit.squash(" a\n\n b\tc "), "a b c")


class Gate(unittest.TestCase):
    def test_arm_b_gate(self):
        log = []
        gate = evalkit.make_gate(allow_prefixes=(evalkit.MCP_PREFIX,), log=log)
        out = asyncio.run(gate({"tool_name": "mcp__phantom-docs__search", "tool_input": {}}, "t1", {}))
        self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow")
        for bad in ("Bash", "Read", "WebFetch", "mcp__phantom__transfer", "mcp__phantom-docs-evil__x",
                    "mcp__phantom-docsx__y", "ToolSearch"):
            self.assertEqual(gate.decide(bad, {})[0], "deny", bad)
        self.assertEqual(log[0]["decision"], "allow")

    def test_arm_a_gate_denies_all(self):
        gate = evalkit.make_gate()
        for name in ("Read", "mcp__phantom-docs__search", "Skill"):
            self.assertEqual(gate.decide(name, {})[0], "deny")

    def test_corpus_gate(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = pathlib.Path(tmp) / "corpus"
            root.mkdir()
            gate = evalkit.make_gate(allow_names=("Read", "Glob", "Grep"), path_root=root)
            self.assertEqual(gate.decide("Read", {"file_path": str(root / "a.md")})[0], "allow")
            self.assertEqual(gate.decide("Read", {"file_path": "a/b.md"})[0], "allow")
            self.assertEqual(gate.decide("Read", {"file_path": str(root / ".." / "x")})[0], "deny")
            self.assertEqual(gate.decide("Read", {"file_path": "/etc/passwd"})[0], "deny")
            self.assertEqual(gate.decide("Grep", {"pattern": "x", "path": "/home"})[0], "deny")
            self.assertEqual(gate.decide("Glob", {"pattern": "**/*.md"})[0], "allow")
            self.assertEqual(gate.decide("Glob", {"pattern": "../**/.env"})[0], "deny")
            self.assertEqual(gate.decide("Bash", {"command": "ls"})[0], "deny")


class CliFlags(unittest.TestCase):
    """Build the exact CLI command the SDK would run, without running it."""

    def build(self, **kw):
        from claude_agent_sdk._internal.transport.subprocess_cli import SubprocessCLITransport
        with tempfile.TemporaryDirectory() as tmp:
            opts = evalkit.build_options(model="claude-haiku-5-5", system="S", cwd=tmp, **kw)
            transport = SubprocessCLITransport(prompt="q", options=opts)
            transport._cli_path = "claude"      # never launched; only the argument list is built
            return transport._build_command()

    def flag(self, cmd, name):
        for i, part in enumerate(cmd):
            if part == name:
                return cmd[i + 1]
            if part.startswith(name + "="):
                return part.split("=", 1)[1]
        return None

    def test_arm_a_flags(self):
        cmd = self.build()
        self.assertEqual(self.flag(cmd, "--tools"), "")
        self.assertEqual(self.flag(cmd, "--setting-sources"), "")
        self.assertIn("--strict-mcp-config", cmd)
        self.assertIsNone(self.flag(cmd, "--mcp-config"))
        self.assertEqual(self.flag(cmd, "--permission-mode"), "dontAsk")
        self.assertEqual(self.flag(cmd, "--system-prompt"), "S")
        self.assertIn("Bash", self.flag(cmd, "--disallowedTools"))

    def test_arm_b_flags(self):
        cmd = self.build(mcp=evalkit.mcp_config("http"), allow_prefixes=(evalkit.MCP_PREFIX,))
        cfg = json.loads(self.flag(cmd, "--mcp-config"))
        self.assertEqual(cfg, {"mcpServers": {"phantom-docs": {"type": "http", "url": "https://docs.phantom.com/mcp"}}})
        self.assertEqual(self.flag(cmd, "--allowedTools"), "mcp__phantom-docs")
        self.assertEqual(self.flag(cmd, "--tools"), "")
        self.assertNotIn("phantom/mcp-server", " ".join(cmd))


class Questions(unittest.TestCase):
    TEXT = "# Sign\n\nCall `signMessage` with a Uint8Array.\nIt returns the\n  signature and the public key.\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.tmp.name)
        (self.root / "sol").mkdir()
        (self.root / "sol" / "sign.md").write_text(self.TEXT)
        self.good = {"source_file": "sol/sign.md", "question": "Which method signs a message?",
                     "reference_answer": "signMessage, given a Uint8Array.",
                     "quote": "It returns the signature and the public key.", "kind": "api-name"}

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, **change):
        item = dict(self.good, **change)
        return make_questions.validate([item], {"sol/sign.md", "sol/other.md"}, corpus=self.root)

    def test_T2_good_quote_kept_across_line_breaks(self):
        kept, rejected = self.check()
        self.assertEqual((len(kept), len(rejected)), (1, 0))

    def test_T2_made_up_quote_rejected(self):
        kept, rejected = self.check(quote="It returns the signature, the public key and a nonce.")
        self.assertEqual(len(kept), 0)
        self.assertIn("not found word for word", rejected[0]["why"])

    def test_T2_one_word_changed_rejected(self):
        self.assertEqual(len(self.check(quote="It returns the signature and the private key.")[0]), 0)

    def test_file_outside_batch_or_missing_rejected(self):
        self.assertIn("not in this batch", self.check(source_file="../etc/passwd")[1][0]["why"])
        self.assertIn("missing", self.check(source_file="sol/other.md")[1][0]["why"])

    def test_quote_in_question_rejected(self):
        q = "It returns the signature and the public key. Which method?"
        self.assertIn("question contains", self.check(question=q)[1][0]["why"])

    def test_non_list_and_bad_items(self):
        self.assertEqual(make_questions.validate({"a": 1}, set(), corpus=self.root), ([], []))
        self.assertEqual(len(make_questions.validate(["x"], set(), corpus=self.root)[1]), 1)

    def test_plan_spreads_sections(self):
        pages = [{"section": s, "file": f"{s}/{i}.md", "bytes": 1000 + i} for s in "abc" for i in range(4)]
        batches = make_questions.plan_batches(pages, target=15, batch_size=5)
        self.assertEqual(sum(b["n"] for b in batches), 15)
        first = batches[0]["files"][:3]
        self.assertEqual({f[0] for f in first}, {"a", "b", "c"})


VALID_B_INIT = {"tools": sorted(evalkit.ARM_B_TOOLS),
                "mcp_servers": [{"name": "phantom-docs", "status": "connected", "source": "dynamic"}]}


def b_init(arm):
    """Arm B records need a real docs-server init to count as valid (fix 7)."""
    return {"init": dict(VALID_B_INIT)} if arm == "B" else {}


QS = [{"id": f"q{i:03d}", "question": f"Which option sets value {i}?", "reference_answer": f"opt{i}",
       "quote": f"Set opt{i} to change value {i}."} for i in range(1, 4)]


class Arms(unittest.TestCase):
    def fake_runner(self, calls, cost=0.2):
        async def runner(job):
            calls.append(job["key"])
            return {"cost_usd": cost, "cost_known": True, "error": None, "answer": "x", "model": job["model"],
                    "arm": job["arm"], "qid": job["qid"], "tool_calls": [], **b_init(job["arm"])}
        return runner

    def run_jobs(self, jobs, out, cap, calls, done=()):
        budget = evalkit.Budget(cap)
        res = asyncio.run(evalkit.run_jobs(jobs, self.fake_runner(calls), out_path=out, budget=budget,
                                           lanes={"A": 4, "B": 1}, done_keys=done))
        return res, budget

    def test_T5_total_cap_stops(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            jobs = run_arms.make_jobs(QS, evalkit.MODELS, ["A", "B"], cap=0.2)
            calls = []
            (ran, skipped, stopped), budget = self.run_jobs(jobs, out, 0.50, calls)
            self.assertTrue(stopped)
            self.assertEqual(ran, 2)
            self.assertLessEqual(budget.spent, 0.50)
            self.assertEqual(len(evalkit.read_jsonl(out)), 2)

    def test_T6_resume_skips_finished(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            jobs = run_arms.make_jobs(QS, evalkit.MODELS, ["A", "B"], cap=0.2)
            calls = []
            self.run_jobs(jobs, out, 100, calls)
            self.assertEqual(len(calls), 18)
            evalkit.append_jsonl(out, {"key": jobs[0]["key"], "error": "timeout", "answer": None})
            done = run_arms.finished_keys(out)
            calls2 = []
            (ran, skipped, stopped), budget = self.run_jobs(jobs, out, 100, calls2, done)
            self.assertEqual((ran, skipped, stopped), (0, 18, False))
            self.assertEqual(budget.spent, 0)
            self.assertEqual(calls2, [])

    def test_resume_redoes_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = pathlib.Path(tmp) / "a.jsonl"
            jobs = run_arms.make_jobs(QS[:1], ["claude-haiku-5-5"], ["A", "B"], cap=0.2)
            evalkit.append_jsonl(out, {"key": jobs[0]["key"], "error": None, "answer": "ok"})
            evalkit.append_jsonl(out, {"key": jobs[1]["key"], "error": "timeout", "answer": None})
            self.assertEqual(run_arms.finished_keys(out), {jobs[0]["key"]})

    def test_runner_crash_charges_full_cap(self):
        async def boom(job):
            raise RuntimeError("bug")
        with tempfile.TemporaryDirectory() as tmp:
            budget = evalkit.Budget(1.0)
            jobs = [{"key": "k", "lane": "A", "cap": 0.3}]
            asyncio.run(evalkit.run_jobs(jobs, boom, out_path=pathlib.Path(tmp) / "x.jsonl", budget=budget,
                                         lanes={"A": 1}))
            self.assertAlmostEqual(budget.spent, 0.3)

    def test_same_prompt_both_arms(self):
        jobs = run_arms.make_jobs(QS[:1], ["claude-opus-5-5"], ["A", "B"], cap=0.2)
        self.assertEqual(run_arms.user_prompt(jobs[0]["question"]), run_arms.user_prompt(jobs[1]["question"]))

    def rec(self, arm, tools, servers, calls, **kw):
        r = {"arm": arm, "init": {"tools": tools, "mcp_servers": servers, "plugins": [], "skills": [],
                                  "agents": [], "apiKeySource": "ANTHROPIC_API_KEY"},
             "tool_calls": [{"name": n} for n in calls], "gate": []}
        r["init"].update(kw)
        return r

    def test_T3_check(self):
        self.assertEqual(run_arms.check_record(self.rec("A", [], [], [])), [])
        self.assertTrue(run_arms.check_record(self.rec("A", ["Read"], [], [])))
        self.assertTrue(run_arms.check_record(self.rec("A", [], [], ["Read"])))
        self.assertTrue(run_arms.check_record(self.rec("A", [], [], [], plugins=[{"name": "x"}])))
        self.assertTrue(run_arms.check_record(self.rec("A", [], [], [], apiKeySource="none")))

    def test_T4_check(self):
        ok = [{"name": "phantom-docs", "status": "connected"}]
        t = sorted(evalkit.ARM_B_TOOLS)
        self.assertEqual(run_arms.check_record(self.rec("B", t, ok, t)), [])
        self.assertTrue(run_arms.check_record(self.rec("B", t + ["Bash"], ok, t)))
        self.assertTrue(run_arms.check_record(self.rec("B", t, [{"name": "phantom-docs", "status": "failed"}], [])))
        self.assertTrue(run_arms.check_record(self.rec("B", t, ok + [{"name": "gmail", "status": "connected"}], t)))
        self.assertTrue(run_arms.check_record(self.rec("B", [], ok, [])))


class Judge(unittest.TestCase):
    def test_T7_blind_prompt(self):
        answer = "Use opt1."
        text = (judge.JUDGE_SYSTEM + judge.judge_prompt(QS[0], answer)).lower()
        for word in ["haiku", "sonnet", "opus", "claude", "arm a", "arm b", "mcp", "phantom-docs", "tool call",
                     "cost", "session"] + [m.lower() for m in evalkit.MODELS]:
            self.assertNotIn(word, text, word)

    def test_prompt_uses_only_four_fields(self):
        q = dict(QS[0], source_file="secret/file.md", kind="value", batch="b01")
        text = judge.judge_prompt(q, "ans")
        self.assertNotIn("secret/file.md", text)
        self.assertNotIn("b01", text)

    def test_parse_grade(self):
        self.assertEqual(judge.parse_grade('{"grade": "partly", "reason": "r"}')[0], "PARTLY")
        self.assertIsNotNone(judge.parse_grade('{"grade": "MAYBE"}')[2])
        self.assertIsNotNone(judge.parse_grade("no json")[2])


class Report(unittest.TestCase):
    def test_bootstrap_and_kappa(self):
        lo, hi = report.bootstrap([1.0] * 10)
        self.assertEqual((lo, hi), (1.0, 1.0))
        self.assertEqual(report.kappa([("A", "A"), ("B", "B")]), 1.0)

    def test_render_smoke(self):
        with tempfile.TemporaryDirectory() as tmp:
            here = pathlib.Path(tmp)
            (here / "runs").mkdir()
            ans, jud = here / "runs" / "answers.jsonl", here / "runs" / "judgments.jsonl"
            for q in QS:
                for arm, grade in (("A", "WRONG"), ("B", "CORRECT")):
                    key = f"{q['id']}|claude-opus-5-5|{arm}"
                    evalkit.append_jsonl(ans, {"key": key, "qid": q["id"], "model": "claude-opus-5-5", "arm": arm,
                                               "answer": "a", "error": None, "cost_usd": 0.01, "tool_calls": [],
                                               "started": "s", "finished": "f", **b_init(arm)})
                    evalkit.append_jsonl(jud, {"key": key, "grade": grade, "cost_usd": 0.001})
            with mock.patch.object(report, "HERE", here), mock.patch.object(report, "FROZEN", here / "nq"), \
                    mock.patch.object(report, "CHECKER_CSV", here / "nc"), mock.patch.object(report, "BLIND_MAP", here / "nm"):
                text = report.render(str(ans))
            # strict leads: A 0.000, B 1.000, B - A +1.000 (Eric's decision a)
            # paired: Paired 3, Left out 0, then strict A, B, B - A (fix 11 added "Left out")
            self.assertIn("| claude-opus-5-5 | 3 | 0 | 0.000 | 1.000 | +1.000 | +1.000 to +1.000 | 3 / 0 / 0 |", text)
            self.assertTrue(text.isascii())


if __name__ == "__main__":
    unittest.main()
