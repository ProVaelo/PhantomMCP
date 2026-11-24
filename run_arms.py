#!/usr/bin/env python3
"""SPEC step 4: answer every frozen question with each model in each arm, one fresh agent per answer.

Paid (Agent SDK). Eric runs it with ANTHROPIC_API_KEY set in his own shell.

  python run_arms.py --probe                                   # ~$0.05: one Arm B haiku agent; answers U1, U2
  python run_arms.py --pilot --total-usd 5                     # 5 questions x 3 models x 2 arms
  python run_arms.py --check runs/pilot_answers.jsonl          # free: tests T3, T4 + measured cost and time
  python run_arms.py --full --total-usd 90                     # every question; resumable

Arm A: no tools at all. Arm B: only the Phantom docs MCP server's tools (gate: names starting mcp__phantom-docs__).
Same system prompt and same user prompt in both arms. Arm B runs one agent at a time (to be polite to Phantom's
server); Arm A runs --concurrency-a agents at a time (it never touches Phantom).
A second start skips every (question, model, arm) that is final, and spends nothing on it (test T6). Final means
answered, or MAX_ATTEMPTS (2) error records: one try plus one retry, after which the item is NO_ANSWER, scored 0
and never judged (fix 2). --total-usd caps the whole step: rows already in the output file count against it
(fix 3). The script stops before an agent whose cap would pass it (test T5).
Deadlines (d): --full refuses to START Arm B after 12:00 PM EST Nov 24 unless Eric's answer is given with
--late-ok; no agent starts unless it would end before 7:00 PM EST Nov 24.
"""
import argparse
import asyncio
import collections
import datetime
import json
import statistics
import sys

from evalkit import (ANSWER_SYSTEM, ARM_B_TOOLS, ARMS, DEADLINE, GO_NO_GO, HERE, MAX_ATTEMPTS, MCP_NAME,
                     MCP_PREFIX, MODELS, RUNS, Budget, append_jsonl, arm_b_invalid, deadline_ok, exclusive_lock,
                     item_status, mcp_config, need_key, now, read_jsonl, run_agent, run_jobs, sha256_file, spent_in,
                     split_key)

FROZEN = HERE / "questions.json"
FROZEN_HASH = HERE / "questions.sha256"
PILOT_OUT = RUNS / "pilot_answers.jsonl"
FULL_OUT = RUNS / "answers.jsonl"
PROBE_OUT = RUNS / "probe.jsonl"
PROBE_QUESTION = "What is the URL of Phantom's docs MCP server, and which transport types does it support?"
TURNS = {"A": 2, "B": 10}

# fix 4c: what the bundled CLI 2.1.330 lists even with tools=[], setting_sources=[], skills=[] and strict MCP.
# [READ] runs/probe.jsonl, 2026-11-23 5:36 PM (Arm B, claude-haiku-5-5). Listed, but with tools=[] none of them is
# callable, and the gate denies every tool that is not a docs MCP tool. Anything outside this list is flagged.
BASELINE_PLUGINS = {("cc-plugin-agents-md", "builtin"), ("cc-plugin-privacy", "builtin"),
                    ("cc-plugin-plugin-authoring", "builtin")}
BASELINE_SKILLS = {"deep-research", "dataviz", "update-config", "verify", "debug", "code-review", "simplify",
                   "batch", "fewer-permission-prompts", "doctor", "loop", "claude-api", "workflow-authoring", "run",
                   "run-skill-generator", "plugin-authoring"}
BASELINE_AGENTS = {"claude", "Explore", "general-purpose", "Plan", "statusline-setup"}


def user_prompt(question):
    return f"Question: {question}"


def load_questions():
    if not FROZEN.exists():
        sys.exit("questions.json not found: freeze the set first (make_questions.py --freeze)")
    want = FROZEN_HASH.read_text(encoding="ascii").split()[0]
    got = sha256_file(FROZEN)
    if want != got:
        sys.exit(f"questions.json sha256 {got} does not match questions.sha256 {want}: the set changed")
    return json.loads(FROZEN.read_text(encoding="utf-8"))["items"], got


def make_jobs(questions, models, arms, cap):
    jobs = []
    # Question-outer order. This does NOT keep a stopped run balanced (corrected 2026-11-23, code review finding
    # 2): all jobs are gathered at once and lane A (4 at a time, 1 turn) races ahead of lane B (1 at a time), so a
    # cap or deadline stop leaves Arm B with fewer items. report.py therefore builds every cell from the full
    # question set, shows unfinished items as PENDING, and pairs only questions final in both arms (fix 11).
    for q in questions:
        for model in models:
            for arm in arms:
                jobs.append({"key": f"{q['id']}|{model}|{arm}", "qid": q["id"], "question": q["question"],
                             "model": model, "arm": arm, "lane": arm, "cap": cap})
    return jobs


def make_runner(transport, set_hash, timeout_s):
    async def runner(job):
        b = job["arm"] == "B"
        rec = await run_agent(user_prompt(job["question"]), model=job["model"], system=ANSWER_SYSTEM, tools=[],
                              allow_prefixes=(MCP_PREFIX,) if b else (), mcp=mcp_config(transport) if b else None,
                              max_turns=TURNS[job["arm"]], max_usd=job["cap"], timeout_s=timeout_s)
        rec.update(qid=job["qid"], arm=job["arm"], transport=transport if b else None, set_sha256=set_hash)
        invalid = arm_b_invalid(rec)
        if invalid:
            # fix 7: no docs server means this is not an Arm B answer. Never judged; retried under the fix 2 rule.
            rec["invalid"] = invalid
            rec["error"] = rec["error"] or invalid
        tag = f"{job['qid']} {job['model']} {job['arm']}"
        print(f"  {tag:<32} ${rec['cost_usd'] or 0:.3f} {rec.get('num_turns')} turns "
              f"{len(rec['tool_calls'])} tools  {rec.get('duration_ms') or 0:>6} ms  "
              f"{'ERROR ' + rec['error'] if rec['error'] else 'ok'}", flush=True)
        return rec
    return runner


def go_no_go(out, arms, late_ok=None, clock=None):
    """(d) None if the full run may start; else the message that stops it.

    The full Arm B run must have started by GO_NO_GO (12:00 PM EST Nov 24). "Started" = at least one Arm B row in
    the full output file. After GO_NO_GO, a full run that would start Arm B fresh is refused unless Eric's answer
    is passed with --late-ok (e.g. --late-ok "Eric 12:10 PM: cut to 60 questions"), which is printed.
    """
    t = clock() if clock else datetime.datetime.now(datetime.timezone.utc)
    if "B" not in arms or t < GO_NO_GO:
        return None
    if any(record_arm(r) == "B" for r in read_jsonl(out)):
        return None
    if late_ok:
        print(f"GO/NO-GO passed at {GO_NO_GO.isoformat()} with no Arm B row yet; continuing on Eric's word: {late_ok}")
        return None
    return (f"GO/NO-GO: it is past {GO_NO_GO.strftime('%I:%M %p %Z %b %d')} and the full Arm B run has not started. "
            "STOP and ask Eric: cut to 60 questions (--limit 60) or drop a model (--models ...)? Then rerun with "
            "--late-ok \"<Eric's answer and the time>\".")


def finished_keys(path):
    """Keys that are final: answered, or out of attempts (NO_ANSWER). Everything else may run (once more)."""
    return {k for k, (status, _) in item_status(read_jsonl(path)).items() if status != "retry"}


def record_arm(r):
    """Arm from the record, or from its key ('qid|model|arm') for crash records written without one (fix 4a)."""
    return r.get("arm") or split_key(r.get("key"))[2]


def record_model(r):
    return r.get("model") or split_key(r.get("key"))[1]


def input_tokens(r):
    """input + cache creation + cache read tokens, summed over the agent's turns (fix 4d)."""
    u = r.get("usage") or {}
    parts = [int(u.get(k) or 0) for k in ("input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens")]
    return sum(parts), parts


# ---------- checks (free) ----------

WRITER_TOOLS = frozenset({"Read", "Glob", "Grep"})


def record_kind(r):
    """'writer' (make_questions log), 'judge' (judgments log), or the answer arm 'A' / 'B'."""
    if "batch" in r:
        return "writer"
    if "judged_key" in r or "grade" in r:
        return "judge"
    return record_arm(r)


def check_record(r):
    """Return a list of problems for one record: answer (T3 Arm A, T4 Arm B), judge or question writer.

    Fix 8: init tools must be exactly [] (Arm A, judge), exactly the two docs tools (Arm B), exactly
    Read/Glob/Grep (writer). mcp_servers may hold nothing but phantom-docs, and only Arm B may hold even that.
    """
    p = []
    init = r.get("init") or {}
    kind = record_kind(r)
    names = [c["name"] for c in r.get("tool_calls", [])]
    if not init:
        p.append("no init message recorded")
        return p + ([f"error: {r['error']}"] if r.get("error") else [])
    extra_plugins = [x for x in (init.get("plugins") or [])
                     if (x.get("name"), x.get("path")) not in BASELINE_PLUGINS]
    if extra_plugins:
        p.append(f"plugins outside the baseline: {extra_plugins}")
    extra_skills = sorted(set(init.get("skills") or []) - BASELINE_SKILLS)
    if extra_skills:
        p.append(f"skills outside the baseline: {extra_skills}")
    extra_agents = sorted(set(init.get("agents") or []) - BASELINE_AGENTS)
    if extra_agents:
        p.append(f"agents outside the baseline: {extra_agents}")
    if init.get("apiKeySource") != "ANTHROPIC_API_KEY":
        p.append(f"apiKeySource {init.get('apiKeySource')!r}: only ANTHROPIC_API_KEY passes (billing)")
    servers = init.get("mcp_servers") or []
    others = [s for s in servers if s.get("name") != MCP_NAME]
    if others:
        p.append(f"{kind}: MCP servers other than {MCP_NAME}: {others}")
    tools = init.get("tools")
    if kind in ("A", "judge"):
        label = "T3: Arm A" if kind == "A" else "judge"
        if tools != []:
            p.append(f"{label} init tools are not exactly []: {tools}")
        if names:
            p.append(f"{label} made tool calls {names}")
        if servers:
            p.append(f"{label} has MCP servers {servers}")
    elif kind == "writer":
        if not isinstance(tools, list) or len(tools) != 3 or set(tools) != WRITER_TOOLS:
            p.append(f"writer init tools are not exactly Read/Glob/Grep: {tools}")
        if [n for n in names if n not in WRITER_TOOLS]:
            p.append(f"writer called other tools {names}")
        if servers:
            p.append(f"writer has MCP servers {servers}")
    else:
        why = arm_b_invalid(r)
        if why:
            p.append(f"T4: {why}")
        if [n for n in names if n not in ARM_B_TOOLS]:
            p.append(f"T4: Arm B called non-docs tools {names}")
    if [g for g in r.get("gate", []) if g["decision"] == "deny"]:
        p.append(f"gate denied: {[g['tool'] for g in r['gate'] if g['decision'] == 'deny']}")
    return p


def check(path, questions_total):
    """--check on an answers log (pilot or full), a judgments log, or the make_questions log (fix 8)."""
    rows = read_jsonl(path)
    if not rows:
        sys.exit(f"no records in {path}")
    latest = {}
    for i, r in enumerate(rows):
        kind = record_kind(r)
        name = r.get("key") or r.get("batch") or f"row{i + 1}"
        latest[name if kind in ("A", "B") else f"{kind}:{name}"] = r
    status = item_status(rows)
    problems = 0
    for key, r in latest.items():
        for line in check_record(r):
            problems += 1
            print(f"PROBLEM {key}: {line}")
        if r.get("error"):
            st = status.get(key, ("?",))[0]
            print(f"ERROR   {key}: {r['error']} -> {'final NO_ANSWER' if st == 'no_answer' else st}")
    print("\nArm A input tokens per record (input + cache creation + cache read; system prompt + question only?):")
    for key, r in sorted(latest.items()):
        if record_arm(r) == "A":
            total, parts = input_tokens(r)
            print(f"  {key:<34} {total:>7}  ({parts[0]} + {parts[1]} + {parts[2]}), {r.get('num_turns')} turns")
    groups = collections.defaultdict(list)
    for r in latest.values():
        groups[(record_model(r) or "?", record_arm(r) or "?")].append(r)
    spent = sum(r.get("cost_usd") or 0 for r in rows)
    print(f"\n{len(latest)} records, {problems} problems. Measured (all attempts spent ${spent:.4f}):")
    print(f"{'model':<20}{'arm':<5}{'n':>3}{'mean $':>9}{'max $':>8}{'mean s':>8}{'max s':>7}{'tools':>7}"
          f"{'unknown$':>9}")
    total_cost, b_seconds, a_seconds = 0.0, 0.0, 0.0
    for (model, arm), rs in sorted(groups.items()):
        costs = [r.get("cost_usd") or 0 for r in rs]
        secs = [(r.get("duration_ms") or 0) / 1000 for r in rs]
        tools = statistics.mean(len(r.get("tool_calls", [])) for r in rs)
        unknown = sum(1 for r in rs if not r.get("cost_known"))
        print(f"{model:<20}{arm:<5}{len(rs):>3}{statistics.mean(costs):>9.4f}{max(costs):>8.4f}"
              f"{statistics.mean(secs):>8.1f}{max(secs):>7.1f}{tools:>7.1f}{unknown:>9}")
        if arm not in ("A", "B"):
            continue                          # judge or writer records: no answer projection
        total_cost += statistics.mean(costs) * questions_total
        if arm == "B":
            b_seconds += statistics.mean(secs) * questions_total
        else:
            a_seconds += statistics.mean(secs) * questions_total
    if any(arm in ("A", "B") for _, arm in groups):
        print(f"\nProjection for {questions_total} questions: answers about ${total_cost:.2f}; "
              f"Arm B one at a time about {b_seconds / 3600:.1f} h; Arm A serial {a_seconds / 3600:.1f} h "
              f"(divide by --concurrency-a). Pilot means from few items: treat as rough.")
    return problems


# ---------- main ----------

async def main_async(args):
    if not deadline_ok(args.timeout + 30):
        sys.exit(f"DEADLINE: no paid agent may start now; all paid runs end before {DEADLINE.isoformat()}.")
    if args.probe:
        need_key()
        print(f"probe: one Arm B agent, {args.probe_model}, transport {args.transport}, cap $0.15")
        rec = await run_agent(user_prompt(PROBE_QUESTION), model=args.probe_model, system=ANSWER_SYSTEM, tools=[],
                              allow_prefixes=(MCP_PREFIX,), mcp=mcp_config(args.transport), max_turns=6,
                              max_usd=0.15, timeout_s=args.timeout)
        rec.update(key=f"probe|{args.probe_model}|B", qid="probe", arm="B", transport=args.transport)
        with exclusive_lock(PROBE_OUT):
            append_jsonl(PROBE_OUT, rec)
        init = rec.get("init") or {}
        print(json.dumps({"session_id": rec.get("session_id"), "error": rec["error"], "cost_usd": rec["cost_usd"],
                          "init_tools": init.get("tools"), "mcp_servers": init.get("mcp_servers"),
                          "apiKeySource": init.get("apiKeySource"), "plugins": init.get("plugins"),
                          "skills": init.get("skills"), "tool_calls": rec["tool_calls"],
                          "tool_results": rec["tool_results"], "gate": rec["gate"],
                          "permission_denials": rec.get("permission_denials")}, indent=2))
        print("\nanswer:", (rec.get("answer") or "")[:600])
        print("\nproblems:", check_record(rec) or "none")
        return
    questions, set_hash = load_questions()
    if args.pilot:
        questions, out = questions[:5], PILOT_OUT
    elif args.full:
        out = FULL_OUT
    else:
        sys.exit("choose --probe, --pilot, --full or --check")
    if args.limit:
        questions = questions[:args.limit]
    models = args.models.split(",")
    for m in models:
        if m not in MODELS:
            sys.exit(f"unknown model {m}")
    arms = args.arms.split(",")
    with exclusive_lock(out):         # fix 12: one writer per output file, held for the whole run
        if args.full:
            stop = go_no_go(out, arms, args.late_ok)
            if stop:
                sys.exit(stop)
        jobs = make_jobs(questions, models, arms, args.per_agent_usd)
        done = finished_keys(out)
        carried = spent_in(out)
        need_key()
        print(f"[{now()}] {len(questions)} questions x {len(models)} models x {len(arms)} arms = {len(jobs)} agents; "
              f"{len(done & {j['key'] for j in jobs})} final (skipped, $0; max {MAX_ATTEMPTS} attempts each). "
              f"Cap ${args.total_usd:.2f} for the whole step, carried from {out.name}: ${carried:.2f}; "
              f"per agent ${args.per_agent_usd:.2f}, set {set_hash[:12]}, out {out.relative_to(HERE)}")
        budget = Budget(args.total_usd, already_spent=carried)
        ran, skipped, stopped = await run_jobs(jobs, make_runner(args.transport, set_hash, args.timeout), out_path=out,
                                               budget=budget, lanes={"A": args.concurrency_a, "B": 1}, done_keys=done,
                                               margin_s=args.timeout + 30)
        print(f"\n[{now()}] ran {ran}, skipped {skipped}, spent ${budget.spent - carried:.2f} this start, "
              f"${budget.spent:.2f} in all of ${args.total_usd:.2f}")
        if stopped == "deadline":
            print(f"STOPPED by the deadline: no agent may end after {DEADLINE.isoformat()}. Do not rerun.")
        elif stopped:
            print(f"STOPPED: the total cap ${args.total_usd:.2f} would have been passed. Rerun to resume.")
        retry = sum(1 for k, (st, _) in item_status(read_jsonl(out)).items() if st == "retry")
        if retry and stopped != "deadline":
            print(f"{retry} items failed once and are PENDING their one retry: start the same command again.")
        print(f"Next: python run_arms.py --check {out.relative_to(HERE)}")


def main():
    ap = argparse.ArgumentParser()
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--probe", action="store_true")
    mode.add_argument("--pilot", action="store_true")
    mode.add_argument("--full", action="store_true")
    mode.add_argument("--check", metavar="JSONL")
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--arms", default=",".join(ARMS))
    ap.add_argument("--limit", type=int)
    ap.add_argument("--total-usd", type=float, default=5.0)
    ap.add_argument("--per-agent-usd", type=float, default=0.5)
    ap.add_argument("--concurrency-a", type=int, default=4)
    ap.add_argument("--transport", choices=["http", "sse"], default="http")
    ap.add_argument("--probe-model", default="claude-haiku-5-5")
    ap.add_argument("--timeout", type=int, default=300, help="seconds per agent")
    ap.add_argument("--questions-total", type=int, default=100, help="with --check: size used for the projection")
    ap.add_argument("--late-ok", help="(d) Eric's answer after the 12:00 PM go/no-go, e.g. 'Eric 12:10: 60 questions'")
    args = ap.parse_args()
    if args.check:
        sys.exit(1 if check(args.check, args.questions_total) else 0)
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
