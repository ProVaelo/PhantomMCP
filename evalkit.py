"""Shared helpers for the Phantom docs MCP eval. See SPEC.md.

Rewritten 2026-11-23 by Claude Code (Opus 5.5) from draft/evalkit.py (Claude Fable 5.2). draft/ is kept as written.
Changes from the draft, and why:
- Tool gate: every agent gets a PreToolUse hook that denies any tool not on its allow list (and, for Read/Glob/Grep,
  any path outside its one allowed folder). This does not depend on how allowed_tools patterns match (U2), and it
  logs every attempt. tools=[], disallowed_tools, strict_mcp_config, setting_sources=[] and skills=[] stay as extra
  layers.
- Environment: switches off claude.ai connector MCP servers, auto memory, CLAUDE.md loading and tool search
  (deferred MCP tools would need the ToolSearch tool, which the agents do not have). Names [READ] as strings in the
  bundled CLI 2.1.330; their effect is [LEAD] until the pilot's init record shows it (tests T3, T4).
- Each agent runs in an empty folder (sandbox/), with a wall-clock timeout.
- Records: tool name AND input, tool result size and error flag, permission denials, gate decisions, the init
  message's tools, MCP status, plugins, skills and apiKeySource, duration, usage, stop reason.
- Budget: an agent starts only if its own cap still fits under the total cap; an agent whose cost is unknown
  (crash, timeout) is charged its full cap.
- extract_json uses raw_decode, so text after the JSON does not break it.

Fixes 2026-11-23, 6 PM, from the claude.ai checker: extract_json (fix 1), item_status / MAX_ATTEMPTS (fix 2),
spent_in (fix 3), crash records keep qid/model/arm (fix 4a), anyio timeout plus explicit aclose (fix 5).

Nothing here writes outside the phantom-eval folder. No agent started from here gets Bash, Edit, Write or web tools.
"""
import asyncio
import contextlib
import datetime
import fcntl
import hashlib
import json
import os
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
CORPUS = HERE / "corpus"
RUNS = HERE / "runs"
SANDBOX = HERE / "sandbox"          # empty working folder for every eval agent
MCP_NAME = "phantom-docs"
MCP_URL = "https://docs.phantom.com/mcp"
MCP_PREFIX = f"mcp__{MCP_NAME}__"
# [READ] runs/probe.jsonl, 2026-11-23 5:36 PM: the exact tool list of Phantom's docs MCP server. Fix 7 and 8: an
# Arm B agent whose init tools differ from this set is invalid. (The spec review's "SearchPhantomDeveloper" is
# refuted by this record.)
ARM_B_TOOLS = frozenset({"mcp__phantom-docs__search_phantom_developer",
                         "mcp__phantom-docs__query_docs_filesystem_phantom_developer"})
MODELS = ["claude-haiku-5-5", "claude-sonnet-5-5", "claude-opus-5-5"]
JUDGE_MODEL = "claude-opus-5-5"
ARMS = ["A", "B"]                   # A: no tools. B: Phantom docs MCP only.

# Built-in tool names to remove even though tools=[] should already remove them.
BUILTIN_TOOLS = ["Bash", "BashOutput", "KillShell", "Edit", "MultiEdit", "Write", "NotebookEdit", "Read", "Glob",
                 "Grep", "WebFetch", "WebSearch", "Agent", "Task", "Skill", "ToolSearch", "TodoWrite",
                 "ExitPlanMode", "SlashCommand"]

# [READ] each name appears in the bundled CLI binary 2.1.330. [LEAD] that these values switch the feature off.
AGENT_ENV = {
    "ENABLE_CLAUDEAI_MCP_SERVERS": "false",
    "CLAUDE_CODE_DISABLE_AUTO_MEMORY": "1",
    "CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1",
    "ENABLE_TOOL_SEARCH": "false",
    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
}

ANSWER_SYSTEM = (
    "You answer questions about Phantom's developer documentation (the Phantom crypto wallet). "
    "Answer in at most 150 words. Be specific: give exact names, values and steps when you know them. "
    "If you have tools, you may use them. If you do not know, say that you do not know. Do not guess. "
    # (b) Eric, 2026-11-23 6:28 PM: one sentence, identical in both arms, so answers do not reveal their arm
    "Do not say how you found the answer, and do not mention tools, searches or sources."
)
SECOND_JUDGE_MODEL = "claude-sonnet-5-5"      # (c) Eric, 6:28 PM: re-grades 100 answers; Opus stays of record

# (d) Eric, 6:28 PM. EST is UTC-5 on these dates.
EST = datetime.timezone(datetime.timedelta(hours=-5), "EST")
GO_NO_GO = datetime.datetime(2026, 11, 24, 12, 0, tzinfo=EST)     # the full Arm B run must have started by now
DEADLINE = datetime.datetime(2026, 11, 24, 19, 0, tzinfo=EST)     # every paid agent must have ended by now


def now():
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    return sha256_bytes(pathlib.Path(path).read_bytes())


def squash(text):
    """Collapse every run of whitespace to one space. Quotes are compared after this."""
    return re.sub(r"\s+", " ", text).strip()


def need_key():
    if not os.environ.get("ANTHROPIC_API_KEY"):
        sys.exit("ANTHROPIC_API_KEY is not set in this shell. Set it yourself first.")


def read_jsonl(path):
    path = pathlib.Path(path)
    if not path.exists():
        return []
    rows = []
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            # A run killed mid-write leaves a partial last line. Skip it; that item is simply redone.
            print(f"warning: {path.name} line {n} is not valid JSON, skipped", file=sys.stderr)
    return rows


def append_jsonl(path, row):
    path = pathlib.Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # fix 13: a run killed mid-write leaves a last line with no newline; start the new record on its own line so
    # only the broken record is lost, not the next one too
    lead = ""
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as fh:
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":
                lead = "\n"
    with path.open("a", encoding="utf-8") as fh:
        fh.write(lead + json.dumps(row, ensure_ascii=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


@contextlib.contextmanager
def exclusive_lock(out_path):
    """Fix 12: one writer per output file. Holds an exclusive flock on <out>.lock for the whole run; a second
    start on the same file exits at once, before reading state or starting any agent, so it spends nothing."""
    lock_path = pathlib.Path(str(out_path) + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fh = lock_path.open("a")
    try:
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            sys.exit(f"LOCKED: another process is already writing {pathlib.Path(out_path).name} "
                     f"(lock {lock_path.name}). Nothing was started and nothing was spent. Let that run finish, "
                     f"or stop it, then start again.")
        yield
    finally:
        fh.close()                                   # closing the file releases the lock


def extract_json(text):
    """Return the JSON array or object in a model's final message.

    Order (fix 1, 2026-11-23 6:00 PM): the whole text as JSON; then, only if the text STARTS with a code fence,
    the text inside that outer fence; then the first JSON value found anywhere. The earlier version searched for
    the first pair of fence marks anywhere, so a quote that itself contained a code fence (batch b07) was cut
    to the text between two inner fence marks and the batch was lost as "no JSON found".
    """
    text = (text or "").strip()
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    if text.startswith("```"):
        body = text.split("\n", 1)[1] if "\n" in text else ""
        body = body.rstrip()
        if body.endswith("```"):
            body = body[:-3]
        try:
            return json.loads(body.strip())
        except json.JSONDecodeError:
            text = body.strip()
    decoder = json.JSONDecoder()
    for i, ch in enumerate(text):
        if ch in "[{":
            try:
                value, _ = decoder.raw_decode(text, i)
                return value
            except json.JSONDecodeError:
                continue
    raise ValueError("no JSON found")


def spent_in(path):
    """Sum of cost_usd over every row already in a log file (fix 3: the total cap spans restarts)."""
    return sum(float(r.get("cost_usd") or 0.0) for r in read_jsonl(path))


MAX_ATTEMPTS = 2       # fix 2: one try plus at most one retry per item; then the item is final


def arm_b_invalid(rec):
    """Fix 7. None if an Arm B record really had the docs MCP server, else the reason it is invalid.

    Valid only if init mcp_servers shows phantom-docs "connected" and init tools is exactly ARM_B_TOOLS.
    Zero tool calls is still valid (the model chose not to search); report.py counts those per model.
    Records of other arms always return None.
    """
    arm = rec.get("arm") or split_key(rec.get("key"))[2]
    if arm != "B":
        return None
    init = rec.get("init") or {}
    servers = init.get("mcp_servers") or []
    if not any(s.get("name") == MCP_NAME and s.get("status") == "connected" for s in servers):
        return f"invalid Arm B: {MCP_NAME} not connected ({[(s.get('name'), s.get('status')) for s in servers]})"
    tools = init.get("tools")
    if not isinstance(tools, list) or len(tools) != len(ARM_B_TOOLS) or set(tools) != ARM_B_TOOLS:
        return f"invalid Arm B: init tools {tools} are not exactly the two docs tools"
    return None


def item_status(rows, max_attempts=MAX_ATTEMPTS):
    """Map key -> (status, record) from an answers log.

    status "answered": the last error-free, valid record with an answer (final; it goes to the judge).
    status "no_answer": max_attempts records, none of them answered and valid. Final; never judged; scored 0 as
        NO_ANSWER.
    status "retry": fewer such records than max_attempts. Not final; the next start tries it once more.
    Valid (fix 7): an Arm B record must pass arm_b_invalid(); an invalid one counts as a failed attempt.
    Records without a key are ignored.
    """
    by_key = {}
    for r in rows:
        if r.get("key"):
            by_key.setdefault(r["key"], []).append(r)
    out = {}
    for key, recs in by_key.items():
        good = [r for r in recs if not r.get("error") and r.get("answer") and arm_b_invalid(r) is None]
        if good:
            out[key] = ("answered", good[-1])
        elif len(recs) >= max_attempts:
            out[key] = ("no_answer", recs[-1])
        else:
            out[key] = ("retry", recs[-1])
    return out


def split_key(key):
    """'q001|claude-opus-5-5|B' -> ('q001', 'claude-opus-5-5', 'B'); missing parts are None."""
    parts = (key or "").split("|")
    parts += [None] * (3 - len(parts))
    return parts[0], parts[1], parts[2]


class Budget:
    """Total spend cap for one process.

    can_start(per_agent_cap) is False when starting one more agent could pass the total cap, counting the caps of
    agents still running (reserved) as if fully spent.
    """

    def __init__(self, cap_usd, already_spent=0.0):
        self.cap = float(cap_usd)
        self.spent = float(already_spent)
        self.reserved = 0.0

    def add(self, usd):
        self.spent += float(usd or 0.0)

    def left(self):
        return self.cap - self.spent

    def can_start(self, per_agent_cap):
        return self.spent + self.reserved + float(per_agent_cap) <= self.cap + 1e-9

    def reserve(self, per_agent_cap):
        if not self.can_start(per_agent_cap):
            return False
        self.reserved += float(per_agent_cap)
        return True

    def settle(self, per_agent_cap, actual):
        self.reserved -= float(per_agent_cap)
        self.add(actual)

    def exhausted(self):
        return self.spent >= self.cap


def deadline_ok(margin_s, clock=None):
    """(d) True if an agent started now, given margin_s seconds to finish, ends before DEADLINE."""
    t = clock() if clock else datetime.datetime.now(datetime.timezone.utc)
    return t + datetime.timedelta(seconds=margin_s) < DEADLINE


async def run_jobs(jobs, runner, *, out_path, budget, lanes, done_keys=(), margin_s=None, clock=None):
    """Run jobs with a shared total cap, resume and per-lane concurrency. Used by run_arms.py and judge.py.

    jobs: list of dicts with "key" (unique str), "lane" (str) and "cap" (per-agent USD cap).
    runner: async fn(job) -> record dict with "cost_usd". The record is appended to out_path with job["key"].
    lanes: {lane: max concurrent agents}. done_keys: keys already finished; they are skipped and cost nothing.
    margin_s: if set, no agent starts unless it would end (within margin_s seconds) before DEADLINE (d).
    Returns (ran, skipped, stopped): stopped is False, or the reason ("total cap" or "deadline").
    """
    done = set(done_keys)
    todo = [j for j in jobs if j["key"] not in done]
    skipped = len(jobs) - len(todo)
    sems = {lane: asyncio.Semaphore(n) for lane, n in lanes.items()}
    state = {"ran": 0, "stopped": False}
    lock = asyncio.Lock()

    async def one(job):
        async with sems[job["lane"]]:
            async with lock:
                if state["stopped"]:
                    return
                if margin_s is not None and not deadline_ok(margin_s, clock):
                    state["stopped"] = "deadline"
                    return
                if not budget.reserve(job["cap"]):
                    state["stopped"] = "total cap"
                    return
            try:
                rec = await runner(job)
            except Exception as exc:  # a bug in the runner must not lose the cap accounting
                rec = {"error": f"runner {type(exc).__name__}: {exc}"[:500], "cost_usd": job["cap"],
                       "cost_known": False}
                # fix 4a: crash records carry the job's identifying fields so --check can group them
                rec.update({k: job[k] for k in ("qid", "model", "arm") if k in job})
            async with lock:
                budget.settle(job["cap"], rec.get("cost_usd"))
                append_jsonl(out_path, {"key": job["key"], **rec})
                state["ran"] += 1

    await asyncio.gather(*(one(j) for j in todo))
    return state["ran"], skipped, state["stopped"]


def make_gate(allow_prefixes=(), allow_names=(), path_root=None, log=None):
    """Build a PreToolUse hook that allows only listed tools; everything else is denied.

    allow_prefixes: tool-name prefixes, e.g. ("mcp__phantom-docs__",).
    allow_names: exact tool names, e.g. ("Read", "Glob", "Grep").
    path_root: if set, Read/Glob/Grep calls must name paths inside this folder.
    log: a list; each decision is appended as {"tool", "decision", "reason"}.
    """
    root = pathlib.Path(path_root).resolve() if path_root else None

    def inside(value):
        if not value:
            return True                       # no path given: the tool uses cwd, which is the root
        p = pathlib.Path(value)
        if not p.is_absolute():
            p = root / p
        try:
            p.resolve().relative_to(root)
            return True
        except ValueError:
            return False

    def decide(name, tool_input):
        if not (name in allow_names or any(name.startswith(pre) for pre in allow_prefixes)):
            return "deny", f"tool {name} is not allowed in this eval"
        if root is not None and name in ("Read", "Glob", "Grep"):
            for key in ("file_path", "path"):
                if not inside(tool_input.get(key)):
                    return "deny", f"{key} is outside {root.name}/"
            pattern = str(tool_input.get("pattern", "")) if name == "Glob" else ""
            if pattern.startswith("/") or ".." in pattern.split("/"):
                return "deny", "glob pattern leaves the corpus folder"
        return "allow", "on the eval allow list"

    async def gate(hook_input, tool_use_id, context):
        name = hook_input.get("tool_name", "")
        tool_input = hook_input.get("tool_input") or {}
        decision, reason = decide(name, tool_input)
        if log is not None:
            log.append({"tool": name, "decision": decision, "reason": reason})
        return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision,
                                       "permissionDecisionReason": reason}}

    gate.decide = decide                      # exposed for offline tests
    return gate


def mcp_config(transport="http"):
    if transport not in ("http", "sse"):
        raise ValueError("transport must be http or sse")
    return {MCP_NAME: {"type": transport, "url": MCP_URL}}


def _short(value, limit=400):
    text = json.dumps(value, ensure_ascii=True) if not isinstance(value, str) else value
    return text if len(text) <= limit else text[:limit] + "...(cut)"


def build_options(*, model, system, tools=(), allow_prefixes=(), allow_names=(), path_root=None, mcp=None,
                  cwd=None, max_turns=4, max_usd=0.5, gate_log=None, cli_path=None):
    """Return ClaudeAgentOptions for one locked-down eval agent. Pure: starts nothing, spends nothing."""
    from claude_agent_sdk import ClaudeAgentOptions, HookMatcher

    gate = make_gate(allow_prefixes, allow_names, path_root, gate_log)
    work = pathlib.Path(cwd) if cwd else SANDBOX
    work.mkdir(parents=True, exist_ok=True)
    allowed = list(allow_names) + [p.rstrip("_") for p in allow_prefixes]   # "mcp__phantom-docs"
    return ClaudeAgentOptions(
        cwd=str(work),
        model=model,
        system_prompt=system,
        tools=list(tools),
        allowed_tools=allowed,
        disallowed_tools=[t for t in BUILTIN_TOOLS if t not in tools],
        mcp_servers=dict(mcp or {}),
        strict_mcp_config=True,
        setting_sources=[],
        skills=[],
        permission_mode="dontAsk",
        max_turns=max_turns,
        max_budget_usd=max_usd,
        env=dict(AGENT_ENV),
        hooks={"PreToolUse": [HookMatcher(matcher=None, hooks=[gate], on_failure="block")]},
        cli_path=cli_path,                    # None = the SDK's bundled CLI; tests pass a fake one
    )


async def run_agent(prompt, *, model, system, tools=(), allow_prefixes=(), allow_names=(), path_root=None,
                    mcp=None, cwd=None, max_turns=4, max_usd=0.5, timeout_s=300, cli_path=None):
    """Run one fresh Agent SDK agent. Returns a dict record. Never raises for an agent-side error.

    tools: built-in tools to make available ([] for none). Anything the gate does not allow is denied anyway.

    Timeout (fix 5): an anyio cancel scope, not asyncio.wait_for, and the query generator is closed explicitly.
    [READ] claude_agent_sdk 0.2.187 _internal/transport/subprocess_cli.py close() docstring: close() runs in an
    anyio shield, which defers anyio cancellation but not a raw asyncio one; a raw one can skip the
    terminate/kill step. [RAN] with a fake CLI that sleeps, both forms stopped the child (SIGTERM after the
    SDK's 5 s grace); tests/test_offline.py Timeout keeps that checked for the anyio form.
    """
    import anyio
    from claude_agent_sdk import (AssistantMessage, ResultMessage, SystemMessage, TextBlock, ToolResultBlock,
                                  ToolUseBlock, UserMessage, query)

    gate_log = []
    options = build_options(model=model, system=system, tools=tools, allow_prefixes=allow_prefixes,
                            allow_names=allow_names, path_root=path_root, mcp=mcp, cwd=cwd, max_turns=max_turns,
                            max_usd=max_usd, gate_log=gate_log, cli_path=cli_path)
    rec = {"model": model, "started": now(), "max_usd": max_usd, "max_turns": max_turns,
           "tool_calls": [], "tool_results": [], "gate": gate_log, "init": None,
           "answer": None, "error": None}
    result, last_text = None, None

    async def consume():
        nonlocal result, last_text
        stream = query(prompt=prompt, options=options)
        try:
            await _read(stream)
        finally:
            await stream.aclose()      # runs the SDK's own cleanup now, not whenever the generator is collected

    async def _read(stream):
        nonlocal result, last_text
        async for message in stream:
            if isinstance(message, SystemMessage) and message.subtype == "init":
                data = message.data or {}
                rec["init"] = {k: data.get(k) for k in ("tools", "mcp_servers", "plugins", "skills", "agents",
                                                         "slash_commands", "apiKeySource", "model",
                                                         "permissionMode", "claude_code_version", "cwd")}
            elif isinstance(message, AssistantMessage):
                for block in message.content:
                    if isinstance(block, ToolUseBlock):
                        rec["tool_calls"].append({"id": block.id, "name": block.name,
                                                  "input": _short(block.input)})
                    elif isinstance(block, TextBlock) and block.text.strip():
                        last_text = block.text.strip()
            elif isinstance(message, UserMessage) and isinstance(message.content, list):
                for block in message.content:
                    if isinstance(block, ToolResultBlock):
                        body = block.content if isinstance(block.content, str) else json.dumps(block.content)
                        rec["tool_results"].append({"id": block.tool_use_id, "is_error": bool(block.is_error),
                                                    "chars": len(body or ""), "head": _short(body or "", 160)})
            elif isinstance(message, ResultMessage):
                result = message

    try:
        with anyio.move_on_after(timeout_s) as scope:
            await consume()
        if scope.cancelled_caught and result is None:
            rec["error"] = f"timeout after {timeout_s}s"
    except Exception as exc:  # the CLI or the network failed
        rec["error"] = f"{type(exc).__name__}: {exc}"[:500]
    rec["finished"] = now()
    if result is not None:
        rec.update(session_id=result.session_id, subtype=result.subtype, is_error=result.is_error,
                   num_turns=result.num_turns, cost_usd=result.total_cost_usd, cost_known=True,
                   duration_ms=result.duration_ms, usage=result.usage, stop_reason=result.stop_reason,
                   terminal_reason=getattr(result, "terminal_reason", None),
                   permission_denials=_short(result.permission_denials or [], 1000))
        rec["answer"] = result.result or last_text
        if result.total_cost_usd is None:
            rec.update(cost_usd=max_usd, cost_known=False)
        if result.is_error and not rec["error"]:
            rec["error"] = f"result subtype {result.subtype}"
    else:
        # Spend is unknown: charge the full per-agent cap so the total cap stays safe.
        rec.update(cost_usd=max_usd, cost_known=False, answer=last_text)
        if not rec["error"]:
            rec["error"] = "ended with no result message"
    return rec
