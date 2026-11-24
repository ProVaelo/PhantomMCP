# Spec: Phantom docs MCP eval (draft 1, not approved)

Written 2026-11-23, 5:05 PM EST, by claude.ai session session_01QoEWPUEphZaChmargTBGok (Claude Fable 5.2) at
Eric's request. Evidence tags: [READ] read directly, [RAN] run by this session, [STATED] Eric said it, [LEAD] not
confirmed. No code exists yet. Nothing here is built until Eric approves this spec.

## 1. Goal

Measure how much Phantom's public docs MCP server improves Claude's answers to questions about Phantom's developer
docs, by model and by cost. Output: one results table and the files behind it. Deadline for all paid runs:
Nov 24, 2026, 7:00 PM EST (the API credit expires then).

Why: the Phantom AI Engineer application. It gives real evidence of (a) using a production MCP server as a client,
(b) building and running an eval. It is NOT evidence of building an MCP server (Connect covers that) or of RAG,
embeddings or vector search. Phase 2 can add Eric's own retrieval over the same docs as a third arm.

## 2. Facts checked

- Phantom documents a docs MCP server, "Phantom Connect SDK MCP server", at https://docs.phantom.com/mcp, with a
  docs search tool. Config examples show type "sse" and type "http". [READ, docs.phantom.com/resources/mcp-server
  via web search, 2026-11-23]
- Phantom also has a wallet MCP server, @phantom/mcp-server, with signing, transfer, swap and perp tools. [READ,
  docs.phantom.com/phantom-mcp-server] OUT OF SCOPE. This eval never connects it.
- https://docs.phantom.com/llms.txt indexes the docs: 118 links in 15 sections. [LEAD: counted by a summarizing
  fetch tool, not by me. fetch_docs.py will print the real count.]
- Pages are also served as Markdown at the same URL plus ".md". [LEAD: seen in search results for several pages,
  not tested for all.]
- claude-agent-sdk 0.2.187: ClaudeAgentOptions.mcp_servers accepts {"type": "http", "url": ..., "headers"?} and
  {"type": "sse", ...}; fields tools, allowed_tools, disallowed_tools, max_budget_usd, max_turns, permission_mode
  ("dontAsk" is valid) exist; ResultMessage has total_cost_usd, num_turns, session_id, result. [RAN, cloud sandbox,
  pip install claude-agent-sdk==0.2.187 and field inspection]
- Agent SDK runs draw the Nov 24 promotional credit. [READ, Console Billing 4:21 PM: $194.38 -> $194.24 after the
  smoke run, unpaid balance unchanged]
- The posting itself: not read by this session (page needs JavaScript). [LEAD via the handoff]

## 3. Not known yet (the pilot answers these)

- U1. Whether https://docs.phantom.com/mcp answers without sign-in from the Agent SDK. [LEAD]
- U2. The exact tool names the server exposes, and the allowed_tools pattern that permits them. [LEAD]
- U3. Real cost per question, per model and per arm. Estimates in section 7 are guesses.
- U4. Phantom's terms for automated use of the docs site and the docs MCP server: not read. Eric decides (Q3).

## 4. Design

All files live in ~/Documents/ProVaelo Solutions/Provaelo MCP/agent-runner/phantom-eval/. agent_run.py is not
changed.

Step 1. fetch_docs.py (no API cost). Downloads llms.txt, then each linked page as Markdown into corpus/, one
request per second, standard library only. Writes corpus/MANIFEST.json (url, file, bytes, sha256, fetched time).
Prints counts of listed, fetched and failed pages.

Step 2. make_questions.py (Agent SDK, Opus, Read/Glob/Grep on corpus/ only). Writes N questions in batches, spread
across the sections. Each item: id, question, reference answer, source file, and a short exact quote from that
file that supports the answer. The script then checks mechanically that every source file exists and every quote
appears in it word for word. Items that fail are dropped and listed. Deprecated sections (Bitcoin, Sui) excluded.

Step 3. Eric reads a sample of the questions (at least 20) and strikes any that are wrong, trivial or ambiguous.
The set is then frozen: questions.json with its sha256 recorded.

Step 4. run_arms.py (Agent SDK). For each question, each model, each arm, one fresh agent:
- Arm A "no tools": tools empty. The model answers from memory.
- Arm B "Phantom docs MCP": the docs MCP server connected, only its tools allowed. No Read, Bash, web or files.
Same prompt in both arms; the only difference is the MCP server. Models: claude-haiku-5-5, claude-sonnet-5-5,
claude-opus-5-5. Per-agent cap (max_budget_usd, max_turns) and a total cap; the script stops at the total cap.
Resumable: finished items are skipped. Arm B runs one question at a time, to be polite to Phantom's server.
Each record: question id, model, arm, answer, session id, turns, cost, tool calls made.

Step 5. judge.py (Agent SDK, Opus, no tools). Grades each answer against the reference answer and quote:
CORRECT, PARTLY, WRONG or REFUSED, with one line of reason. The judge is not told the model or the arm.

Step 6. Eric grades 30 answers himself, blind. report.py prints judge-versus-Eric agreement beside the results.

Step 7. report.py writes RESULTS.md: accuracy and cost per model per arm, question count, set hash, dates,
limits (section 8).

## 5. Rules

- Read-only everywhere. No agent gets Bash, Edit, Write or a wallet tool.
- The API key is set by Eric in the shell, never written to a file, never pasted to an agent.
- The downloaded docs stay private. Only questions, scores and links may be shared.
- Every agent run is recorded with its session id in phantom-eval/runs/. These agents touch no codebase, so no
  repo audit log row is needed; the runs folder is the trail. (Eric: say if you want rows somewhere anyway.)
- A 5-question pilot runs before any full run, and its real costs replace the estimates in section 7.

## 6. Tests (before the full run)

- T1. fetch_docs.py: listed count equals fetched plus failed; every MANIFEST sha256 matches its file.
- T2. make_questions.py validator: a planted item with a made-up quote is rejected.
- T3. Arm A agent has zero tools: a pilot record shows no tool calls.
- T4. Arm B agent can call the docs MCP tool and nothing else: pilot record shows only mcp tool calls.
- T5. Total cap: with the cap set to $0.50 the script stops and says so.
- T6. Resume: a second start skips finished items and spends nothing on them.
- T7. Judge blindness: the judge prompt text contains no model or arm name.

## 7. Budget (credit about $185 at 4:55 PM Nov 23 [STATED, Eric read Billing])

Estimates only, replaced by pilot numbers:
- Connect spec review (separate, already planned): up to $25
- Question writing: up to $15
- Pilot: up to $5
- Full run, 100 questions x 3 models x 2 arms = 600 agents: up to $80
- Judge, 600 gradings: up to $25
- Reserve: about $35
If the pilot shows the full run would pass $80, cut to 60 questions or drop one model. Eric decides.

## 8. Limits to state with any result

- The judge is a Claude model grading Claude models.
- Questions were written by a Claude model from the same docs the MCP tool searches, so Arm B is favored.
- One run per item; no repeat runs, so small differences mean nothing.
- Models may have seen older Phantom docs in training (Arm A).
- The Agent SDK adds its own system prompt in both arms.

## 9. Open questions for Eric

- Q1. 100 questions? (60 is the fallback.)
- Q2. All three models, or Sonnet and Opus only?
- Q3. Are you comfortable running about 300 automated question sessions against Phantom's public docs MCP
  server for a job application to Phantom, without reading their terms first? Option: you read the terms, or we
  cut Arm B to Opus only (100 sessions).
- Q4. Review: your rule is adversarial review by a separate agent. Proposal: one agent_run.py job reviews this
  spec ($5 cap) and one reviews the code before the full run ($10 cap).

## 10. Decisions and changes after draft 1 (added 2026-11-23, 5:10 PM EST; earlier sections left as written)

- [STATED] Eric, 5:07 PM: Q1 yes, 100 questions, "it is ok if we go over a little". Q2 all three models. Q3 yes.
  Q4 yes. He answered the four questions without separately saying "approved"; this session took the answers as
  approval. The next session should confirm that with him in one line before any paid run.
- [STATED] Eric, 5:08 PM: hand the Phantom work to another session. See HANDOFF-phantom-eval.md in this folder.
- Change to section 4 step 4 and section 8, last bullet: the agents get a short custom system prompt (a plain
  string) instead of the Agent SDK's default one. The SDK passes a string as --system-prompt [RAN: read
  subprocess_cli.py lines 525-528 in 0.2.187]. So "the Agent SDK adds its own system prompt" no longer applies
  if the build does this.
- More SDK facts checked in 0.2.187 [RAN, cloud sandbox, read subprocess_cli.py]: tools=[] is passed as
  --tools "" (lines 541-545); setting_sources=[] is passed as an empty --setting-sources= (lines 678-679), while
  None falls back to defaults in one code path (lines 493-515); strict_mcp_config adds --strict-mcp-config
  (649-650); mcp_servers dict is passed as --mcp-config JSON (616-636). What the CLI then does with these
  flags is NOT verified: the pilot must read the init message's tool list.

## 11. Corrections and decisions after approval (added 2026-11-23, 6:30 PM EST; sections 1-10 left as written)

Added by Claude Code session a4938a32-397b-43e0-8d40-68f4d1bcc7d2 (Opus 5.5), from the fix list of the claude.ai
checker session (Claude Fable 5.2), 6:00 PM. Evidence tags as in section 2; [CHECKER] = the checker read it from
disk and reported it.

- Approval. [STATED] Eric confirmed "Approved" to this session at about 5:15 PM, and to the checker at 5:41 PM.
- Correction to section 2, third bullet, and to the handoff ("118 links in 15 sections"). [RAN, local llms.txt,
  21,699 bytes, fetched 5:43 PM] 118 links; 116 distinct docs.phantom.com pages after duplicates; 26 headings =
  1 title + 15 "##" sections + 10 "###" subsections; 23 headings carry links, and those are the 23 sections in
  corpus/MANIFEST.json. So "15 sections" was right only for "##" headings and missed the subsections. The
  checker reported 24 sections; this session could not reproduce 24 and records its own counts instead.
- fetch_docs (step 1). [RAN, fetch_docs.py --verify, 6:25 PM] listed 116, fetched 116, failed 0; 105 live,
  11 deprecated (Bitcoin and Sui sections); T1 PASSED.
- U1 answered. [READ, runs/probe.jsonl, 5:36 PM, session 4dbcaf9b-1977-4fdc-a366-c3808ca9ba09, claude-haiku-5-5]
  https://docs.phantom.com/mcp connects over type "http" with no sign-in and no headers: init mcp_servers
  phantom-docs status "connected", apiKeySource "ANTHROPIC_API_KEY". Reported cost $0.0017 for 5 turns
  [LEAD that this figure is complete: compare with Billing after the pilot].
- U2 answered. [READ, same record] Two tools: mcp__phantom-docs__search_phantom_developer (docs search) and
  mcp__phantom-docs__query_docs_filesystem_phantom_developer, which takes shell-style commands (rg, sed) that run
  on Phantom's side over its docs files (the probe ran rg and sed; all 4 calls returned results, none an error).
  The allow pattern question is moot: the evalkit gate allows tool names starting mcp__phantom-docs__ and denies
  the rest, and allowed_tools "mcp__phantom-docs" is passed as well; the probe shows 4 calls, 4 gate allows, no
  permission denials.
- Decision. [STATED, via the checker] Eric: keep both docs tools in Arm B, and name the filesystem tool plainly in
  RESULTS.md. report.py lists Arm B's tools by name, describes the filesystem tool, and adds a limit: Arm B
  measures docs search plus full-text lookup, as Phantom ships the server.
- U5, partly answered. [READ, probe init] With tools=[], setting_sources=[], skills=[] and --strict-mcp-config,
  the CLI (2.1.330) still LISTS 3 plugins with path "builtin", 16 skills and 5 agents, but the tools list holds
  only the two docs tools, so none of those is callable, and the gate would deny them. run_arms.py --check accepts
  exactly that baseline and flags anything else. Whether the CLI adds prompt text beyond the system prompt and
  the question: --check now prints Arm A input tokens per record; the pilot answers it.
- Scoring rule NO_ANSWER (changes step 4, step 5 and step 7). An answer agent that ends in an error (for example
  "result subtype error_max_turns", a timeout or a crash) gets one retry on the next start, at most. After two
  error records the item is final: it is not run or paid for again, it is not sent to the judge, and report.py
  scores it NO_ANSWER = 0, in its own column, in the per-arm table and in the paired B-minus-A comparison. Reason:
  without this, Arm B's hardest items were re-run on every start and never scored, which biased the result.
  Judge gradings that fail twice stay ungraded and are shown as such (not as NO_ANSWER).
- Total caps span restarts (changes step 4 "total cap"). --total-usd in make_questions.py, run_arms.py and
  judge.py is a cap for the whole step: the cost_usd of every row already in that step's output file is carried
  in at start and printed.
- b07 parsing loss and recovery (step 2). [CHECKER, then RAN on a scratch copy] make_questions ran 13 batches for
  $3.00 and kept 113, rejected 2. Batch b07's final message was a valid JSON array of 10 items, but one quote
  inside it contained a code fence, and extract_json's fence regex took the text between two inner fence marks,
  so b07 was logged as "no JSON found". Fix: extract_json now tries the whole text first and uses a fence only
  when the text starts with one. make_questions.py --recollect (free, starts no agent) re-parses the stored answer
  of every logged batch and rewrites questions_draft.json and questions_rejected.json; b07 is NOT re-run. Ids
  already in the draft are kept (matched on batch and question text); new items get the next ids. On a scratch
  copy this recovered b07's 10 items as q114-q123, kept q001-q113 unchanged, and gave 123 kept, 2 rejected
  (both exact duplicates). Note for freezing: --freeze --limit N keeps the first N ids, so b07's items would be cut
  first; strike by id instead.
- Near-duplicates (step 3). About 18 near-duplicate questions passed the exact-match dedupe. The checker lists them
  by hand for this run; Eric strikes them at --freeze. No code change now.
- Timeout cleanup (step 4). [READ] claude_agent_sdk 0.2.187 subprocess_cli.py close() docstring: close() runs
  inside an anyio shield; a raw asyncio cancellation such as asyncio.wait_for can be delivered inside close() and
  skip the terminate/kill step. [RAN] With a fake CLI that sleeps, a 3 s timeout stopped the child in both forms
  (SIGTERM after the SDK's 5 s grace). run_agent now uses an anyio cancel scope and closes the query generator
  explicitly; tests/test_fixes.py Fix5Timeout checks that the child is gone after a timeout.
- Adversarial spec review (section 9, Q4). [READ, file listing only] It ran at 6:12 PM:
  ../runs/2026-11-23_1812_phantom-eval-spec-review.md and .json. Its findings have not been checked yet.

### 11.1 Spec review findings and their status (added 2026-11-23, about 7:00 PM EST)

Review: Agent SDK session f2a41d62-9d11-47b4-b341-54be0f293f3d, claude-opus-5-5, 14 turns, $0.51, verdict
"approvable after fixes" [READ, ../runs/2026-11-23_1812_phantom-eval-spec-review.md and .json]. Statuses:
handled (already in the code before the review), fixed now (fixes 7-10 and decisions a-d below), refuted, or
accepted as a limit. Line numbers are as of this addition.

1. CRITICAL, allowed_tools does not restrict. Handled: every agent gets tools=list(tools), [] for answers and
   judges (evalkit.py:374), disallowed_tools for all built-ins (376), strict_mcp_config (378),
   setting_sources=[] (379), permission_mode "dontAsk" (381), and a PreToolUse gate that denies any tool not on
   its allow list (make_gate evalkit.py:303, installed at 385; tests/test_offline.py Gate). The fix's tool name
   "mcp__phantom-docs__SearchPhantomDeveloper" is REFUTED: runs/probe.jsonl lists
   mcp__phantom-docs__search_phantom_developer and mcp__phantom-docs__query_docs_filesystem_phantom_developer.
2. CRITICAL, a failed MCP connection turns Arm B into Arm A. Fixed now (fix 7): evalkit.arm_b_invalid
   (evalkit.py:166) requires phantom-docs "connected" and init tools exactly the two names; item_status (186)
   counts an invalid record as a failed attempt; run_arms.py:83 marks it at write time. Never judged; retried
   once, then NO_ANSWER. The review's "zero searches = invalid" is NOT adopted (Eric via the checker): zero tool
   calls is valid and counted per model in report.py ("Arm B 0-tool answers").
3. HIGH, auto memory and ~/.claude.json. Handled: CLAUDE_CODE_DISABLE_AUTO_MEMORY=1 and
   CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 (evalkit.py:57-58), cwd = the empty sandbox/ (36), strict_mcp_config ignores
   user MCP servers. [LEAD] that memory is really absent: run_arms.py --check prints Arm A input tokens
   (input_tokens, run_arms.py:130), so the pilot shows whether anything beyond the system prompt and question
   is loaded.
4. HIGH, the question writers' bare Read. Handled: writers run with cwd=corpus/ and the gate denies
   Read/Glob/Grep paths outside corpus/ (make_questions.py:177, make_gate path_root; tests test_corpus_gate).
   [READ] runs/make_questions.jsonl: 13 writers, init tools exactly Glob/Grep/Read, no MCP servers, 125 Read
   calls, all allowed, 0 denials.
5. HIGH, T3/T4 check behaviour, not configuration. Fixed now (fix 8): check_record (run_arms.py:151) requires
   init tools exactly [] for Arm A and the judge, exactly the two docs tools for Arm B, exactly Read/Glob/Grep
   for writers; mcp_servers may hold nothing but phantom-docs, and only Arm B may hold it; plugins, skills and
   agents must sit inside the probe baseline; apiKeySource must be ANTHROPIC_API_KEY. --check runs on answer,
   judgment and writer logs. [RAN] --check runs/make_questions.jsonl and runs/probe.jsonl: 0 problems.
6. HIGH, judge self-preference and arm cues. Fixed now in part: Eric's 30 are stratified, 5 per cell (fix 9,
   judge.py:158); both arms are told not to mention tools, searches or sources (decision b, evalkit.py:68); a
   Sonnet second judge re-grades 100 (decision c). Already handled: the judge sees four fields only, in shuffled
   order (judge.py:35, 125; T7). Stripping phrases from answers: not done. Accepted as a limit: Opus judges
   itself; report.py LIMITS (report.py:32) says so.
7. HIGH, "improves" not defined. Fixed now: decision (a), strict accuracy primary, leading both tables
   (report.py:131-134), paired B-minus-A with a 95% bootstrap interval (bootstrap, report.py:48), half-credit
   beside it; cost per CORRECT per cell (fix 10, report.py:150).
8. MEDIUM, REFUSED scoring. Handled: per-cell CORRECT/PARTLY/WRONG/REFUSED/NO_ANSWER counts, and REFUSED counts
   as not correct (decision a). The WRONG column is the hallucination count.
9. MEDIUM, word limit and length bias. Handled: one ANSWER_SYSTEM, 150-word limit, the same in both arms
   (evalkit.py:63; test_both_arms_get_the_same_system_and_user_prompt). Fixed now (fix 10): mean answer length
   in words per cell (report.py:152). Accepted as a limit: no hard length cap.
10. MEDIUM, quote support, the .md banner, Phantom-specific questions, review size. Partly handled: the writer
    prompt requires a specific, stand-alone, non-generic question (make_questions.py:49-50), and the quote must
    appear word for word. The banner ("Documentation Index", in all 105 live pages [RAN]) is refuted as a risk
    for this set: no quote in the 113-item draft or in the 123-item re-collect copy comes from it [RAN].
    Accepted as a limit: a quote proves the text exists, not that it fully supports the reference answer; Eric
    reads a sample and the checker lists near-duplicates. No "reference seems wrong" judge flag was built.
11. MEDIUM, drift and unlogged tool results. Handled: every tool call's input and every result's size and first
    160 characters are recorded (evalkit.py:434, 442). Accepted as a limit: no re-fetch after the run; report.py
    LIMITS names the drift.
12. MEDIUM, max_budget_usd overshoot and concurrency. Handled: Budget.reserve (evalkit.py:240) counts every
    running agent's full cap before another starts, and unknown costs are charged the full cap; T5 asserts
    spent <= cap. Accepted as a limit: one agent can overshoot its own max_budget_usd (the SDK's estimate).
13. MEDIUM, resume skipping failed records. Fixed: fix 2 (at most one retry, then NO_ANSWER) and fix 7 (invalid
    Arm B counts as failed); tests test_fixes.Fix2Retry, test_fixes2.Fix7Validity.
14. LOW, T1 weak. Handled: an HTML response is a failure, not a page (looks_like_html, fetch_docs.py:116), and
    --verify also flags files not in MANIFEST. [RAN] the real fetch: 116 of 116, 0 failed, so the 5% rule the
    review suggests would not have changed anything; not added.
15. LOW, tags overstate; allow pattern. Handled: section 11 records the probe facts with [READ]; the allow
    pattern question is moot because the gate decides by tool-name prefix and the probe shows 4 allowed calls.
    The tool name in the fix is refuted (see 1).
16. LOW, tool results over 25k tokens are saved to a file. Accepted, logged: tool result sizes are recorded;
    the probe's largest was 11,716 characters [READ]. The pilot shows whether larger results occur.

Missing tests the review listed: wallet server absent everywhere (fix 8, test_only_phantom_docs_server_anywhere);
memory and CLAUDE.md absent (Arm A token count, pilot); no arm cues in answers (decision b, limit); word limit
(mean words, fix 10); total_cost_usd never null (cost_known is recorded, and an unknown cost is charged the full
cap); zero-search Arm B records (counted, fix 7).

### 11.2 Fixes 7-10 (checker, 6:20 PM)

- Fix 7: Arm B validity rule as in finding 2. Tests: tests/test_fixes2.py Fix7Validity.
- Fix 8: exact --check rules as in finding 5. Tests: Fix8Check, including the real writer log and probe record.
- Fix 9: judge.py --blind-sample 30 takes 5 from each of the six model-arm cells, shuffled; a short cell gives
  what it has and a warning. Tests: Fix9Blind.
- Fix 10: report.py adds "$ per correct" (all attempts' spend over CORRECT count) and "Mean words" per cell.
  Tests: Fix10Report.

### 11.3 Eric's decisions (a)-(d)

- (a) [STATED, Eric 6:18 PM, via the checker] Primary metric: strict accuracy = CORRECT / all final items in the
  cell. PARTLY, WRONG, REFUSED, NO_ANSWER and ungraded items count as not correct. The half-credit score is
  reported beside it. report.py leads both tables with the strict number; the paired comparison gives strict
  B-minus-A with its interval first, then half-credit. An ungraded item makes report.py print a WARNING.
- (b) [STATED, Eric 6:28 PM] ANSWER_SYSTEM gains one sentence, identical in both arms: "Do not say how you found
  the answer, and do not mention tools, searches or sources." The rest of the prompt is unchanged
  (test_sentence_added_rest_unchanged). T7 still passes, with the sentence also kept out of the judge text.
- (c) [STATED, Eric 6:28 PM] Second judge: claude-sonnet-5-5 re-grades 100 answers, stratified across the six
  cells (17, 17, 17, 17, 16, 16) with fixed seed 29, using the same blind prompt, written to
  runs/*judgments_sonnet.jsonl under its own --total-usd with the fix 3 carry-over:
  python judge.py --answers runs/answers.jsonl --second-judge --total-usd <cap>.
  report.py shows Opus versus Sonnet (exact on four grades, kappa, CORRECT versus not, disagreements) beside
  Opus versus Eric. The Opus judge stays the judge of record for every results table. Tests: DecisionC.
- (d) [STATED, Eric 6:28 PM] Go/no-go: the full Arm B run must start by 12:00 PM EST Nov 24, 2026. run_arms.py
  --full refuses to start Arm B fresh after that time and prints the question for Eric (cut to 60 questions or
  drop a model); it continues only with --late-ok "<Eric's answer and time>". Hard end: no paid agent in any
  script starts unless it would end, within its timeout, before 7:00 PM EST Nov 24 (evalkit.DEADLINE,
  deadline_ok; run_jobs stops with reason "deadline"; make_questions checks it per batch). Tests: DecisionD.

### 11.4 Code review findings and their status (added 2026-11-23, 7:15 PM EST)

Correction, recorded openly: the heading of 11.1 says "about 7:00 PM EST", but 11.1 was written at about 6:34 PM EST
[CHECKER]. 11.1 is left as written.

Review: Agent SDK session 346576bf-e2f5-4600-8b0f-9b9f464e06bb, claude-opus-5-5, read-only, 24 turns, $0.91,
verdict "safe after fixes" [READ, ../runs/2026-11-23_1850_phantom-eval-code-review.md and .json]; checked by the
claude.ai checker at 7:10 PM. Its hand count of the pilot matches report.py exactly [RAN, report.py --answers
runs/pilot_answers.jsonl --first 5: strict B - A haiku +0.800, sonnet +0.600, opus +0.400; half-credit +0.800,
+0.500, +0.200]. Line numbers are as of this addition.

1. HIGH, retry-state and never-run items left out of every cell. Fixed (fix 11): report.py builds every cell
   from the full cross product questions.json x MODELS x ARMS (build, report.py:89). An item in "retry" state or
   never run is PENDING: its own column, counted in N, not correct. If anything is PENDING or ungraded, a
   WARNING naming the counts per cell sits directly above both tables (incomplete_lines, report.py:141), and
   --write refuses to write RESULTS.md unless --allow-incomplete is given, in which case the warning is in the
   file (report.py:332). --first N reports only the first N questions (pilot: --first 5). run_arms.py now also
   prints how many items are PENDING their one retry and says to start the same command again. Tests:
   tests/test_review_fixes.py Fix11Pending (95).
2. MEDIUM, the "stays balanced" comment is false. Fixed: the comment at run_arms.py:69 now says a stopped run is
   NOT balanced and why; the paired table pairs only questions final in both arms and gives a "Left out" count
   (report.py:241). Test: test_cap_stop_imbalance_is_visible_not_hidden (161) reproduces the imbalance with a
   cap stop and checks that the report pairs only the final questions.
3. MEDIUM, two writers on one file. Fixed (fix 12): evalkit.exclusive_lock (evalkit.py:136) takes an
   exclusive fcntl.flock on <out>.lock for the whole run, in run_arms.py (pilot and full, 303; probe, 277),
   judge.py (both judges, 157) and make_questions.py (paid writers, 159, and --recollect). A second start exits
   at once with "LOCKED ... nothing was spent", before it reads state or starts an agent. Each judgment now
   stores answer_session_id, the session id of the answer it graded (judge.py:178; never shown to the judge);
   judge.py re-grades an answer whose grade belongs to another session (judged_keys, judge.py:133), and
   report.py flags such a judgment as STALE and counts the item as ungraded (report.py:271). Pilot judgments
   predate the field and are accepted. Tests: Fix12Lock (206, using a real second process), Fix12Stale (276).
4. LOW, append after a partial last line. Fixed (fix 13): append_jsonl writes "\n" first if the file is not
   empty and does not end in a newline (evalkit.py:121), so only the broken record is lost. Test: Fix13Append.
5. LOW, the second judge re-picks its sample on every start. Fixed (fix 14): the picked keys are saved to
   runs/<answers file stem>_second_sample.json on the first start and reused on every later start
   (second_sample, judge.py:113); keys no longer answered are reported, not replaced. Test: Fix14Sample.
6. LOW, Arm B tools listed from invalid records. Fixed (fix 15): report.py:188 lists tools only from records
   with arm_b_invalid(r) is None. Test: Fix15Tools.
7. LOW, a batch whose output never parses is re-run on every make_questions start. Not fixed, by decision: the
   question set is frozen (questions.json sha256 719183d5...), so make_questions will not run again.
8. LEAD, Haiku's reported cost looks 10x too low. Refuted [CHECKER]: Haiku 5.5 is priced at $0.10 per million
   input tokens and $0.50 per million output tokens, and the pilot records match that exactly. Also refuted:
   the review's pilot answer spend of "$0.5658" [RAN: the 30 records in runs/pilot_answers.jsonl sum to
   $0.2653; the 30 pilot judgments sum to $0.1953].
9. LOW, test gaps. Fixed: a test for each of 1-6 above, and the blind-CSV test now uses a distinct answer per
   key and checks every row against its mapped answer (Review9Blind, tests/test_review_fixes.py:400).

### 11.5 What Eric saw before his blind grades (added 2026-11-24, about 11:55 AM EST)

Eric ran report.py at about 10:00 AM EST Nov 24 and saw the aggregate tables before he filled eric_grades.csv
[STATED]. His 30 grades are therefore blind to the judge's per-answer grades and to model and arm, but not to the
overall result. report.py states this in its Limits.

### 11.6 The 30-answer check was graded by the checker, not by Eric (added 2026-11-24, 12:06 PM EST)

This section supersedes 11.5. 11.5 is left as written; its statement that Eric graded the 30 answers is wrong.

What happened [STATED, the checker at 12:06 PM]: Eric did not grade the 30 blind-sample answers himself. At 12:02 PM
he asked the checker (claude.ai session, Claude Fable 5.2) to grade them. The checker graded from question,
reference answer and answer only, before opening eric_blind_map.json, and wrote checker_suggested_grades.csv. Eric
approved all 30 grades unchanged at 12:04 PM. The checker had already seen the aggregate results and the list of
Arm B answers not graded CORRECT, so the 30 grades are not blind to the overall result.

[RAN, 12:06 PM] checker_suggested_grades.csv: sha256 de7347b63e8f147a911b2ebc54fa7db65a99ab9d7645a00f73785063cea2cb19,
30 rows, checker_grade 20 CORRECT, 9 REFUSED, 1 WRONG. eric_grades.csv still has all 30 your_grade cells empty.

Section 4 step 6 (Eric grades 30 answers himself, blind) was not done as written. No independent human grading was
done; the 30-answer check is a second Claude model's grades, approved by Eric.

Changes in report.py:
1. The check reads checker_suggested_grades.csv (CHECKER_CSV, report.py:29), column checker_grade, matched by
   blind_id through eric_blind_map.json. It no longer reads eric_grades.csv. The heading is now "Opus judge versus
   the checker (Claude Fable 5.2), grades approved by Eric", followed by "The checker is a Claude model. No
   independent human grading was done." (report.py:278). The sentence above it (report.py:274) now says "with the
   checker's grades (approved by Eric)" instead of "with Eric's blind grades".
2. LIMITS: the line added in 11.5 is replaced by "The 30-answer check was graded by the checker, a Claude model
   (Claude Fable 5.2), and approved by Eric; it was not graded independently by a human. The checker had seen the
   aggregate results first." (report.py:48). The judge line now ends "and the checker (Claude Fable 5.2, a Claude
   model) graded 30, approved by Eric." (report.py:38).
3. Tests: the report tests patch report.CHECKER_CSV instead of report.ERIC_CSV, and test_decisions.py checks the
   new heading. judge.py is unchanged (judge.py --blind-sample still writes eric_grades.csv).

Result [RAN, report.py --answers runs/answers.jsonl, no --write]: 30 answers graded by both (0 rows unusable);
exact agreement on four grades 100%, Cohen's kappa 1.00; agreement on CORRECT versus not 100%.

### 11.7 q053 is a flawed item (added 2026-11-24, 12:15 PM EST)

q053 is a flawed item: its reference (250x250px minimum) comes from Phantom's Create App page, while the Edit App
Info page the question names says up to 250x250px. All three Arm B answers followed the Edit App Info page and were
graded PARTLY. Scores were not changed. report.py states this in its Limits.

[READ] questions.json q053: source_file phantom-portal/phantom-portal-create-app.md, quote "App icon: PNG or JPG,
max 1MB, 250x250px minimum" (corpus line 22). corpus/phantom-portal/phantom-portal-edit-app-info.md line 22: "App
icon: Upload an icon as a PNG or JPG image, up to 250x250px and 1MB." runs/judgments.jsonl: q053 Arm B PARTLY for
haiku, sonnet and opus (Arm A REFUSED for all three). The docs write the dimension with a multiplication sign; it is
written as x here.

### 11.8 q038 is a flawed item (added 2026-11-24, 12:33 PM EST, by the checker)

Written by the claude.ai checker session session_01QoEWPS6VLoK2tPAr3rj4m2 (Claude Fable 5.2) at Eric's request
("Add q038", 12:31 PM). Sections 1 to 11.7 are left as written.

q038 is a flawed item: Phantom's docs give two reasons a transaction found onchain can differ from the one
submitted (Lighthouse assertion instructions, and priority fees that Phantom applies automatically), and the
reference has only the first. One Arm B answer (claude-haiku-5-5) gave the second and was graded WRONG. Scores were
not changed. report.py states this in its Limits.

[READ] questions.json q038: source_file security-and-advanced-features/developer-powertools-lighthouse.md, quote
"When you submit a transaction to Phantom, it may be augmented with Lighthouse assertion instructions before being
submitted to the network." (corpus line 15). corpus/security-and-advanced-features/
developer-powertools-solana-priority-fees.md lines 48 to 54: "Phantom will calculate and apply Priority Fees to all
dapp-generated transactions, provided:" followed by three conditions, then "Phantom will automatically calculate and
apply priority fees at the time of signing." runs/judgments.jsonl: q038 Arm B is WRONG for haiku and CORRECT for
sonnet and opus; Arm A is WRONG for haiku and CORRECT for sonnet and opus.

Also in this change, by the checker: three tests that depended on the real clock now patch evalkit.deadline_ok as
well (tests/test_decisions.py run_second, tests/test_review_fixes.py Fix12Stale). Before the change they failed
with the clock set past the Nov 24, 7:00 PM EST deadline [RAN, clock set to Nov 25, 9:00 AM]; after it, all 105
tests pass with today's clock and with that one.

With q053 and q038 set aside, the only Arm B answer not graded CORRECT is q035 on claude-haiku-5-5 (PARTLY).

### 11.9 Phantom's terms for automated use, read after the run (added 2026-11-24, 12:38 PM EST, by the checker)

Written by the claude.ai checker session session_01QoEWPS6VLoK2tPAr3rj4m2 (Claude Fable 5.2) at Eric's request
("Research Phantom's terms", 12:35 PM). This closes U4 (section 3) as far as it can be closed without a lawyer.
The run on Nov 23 was made before any of this was read; section 9 Q3 records that Eric accepted that.

Evidence class for everything below: [LEAD]. Each page was read through a fetch tool that returns a model's
answer with quotes, not the raw page. Check the wording on the page itself before relying on it. This is not
legal advice.

What the pages say:
- Terms of Use, https://phantom.com/terms, shown as last updated November 20, 2026 (a search result for the
  en-GB copy showed March 17, 2026; the two were not reconciled). "Site" is defined to include sub-domains for
  Phantom's product offerings. Under "Rights in App, Site and Functionality Granted by Phantom", the user agrees
  not to, except as expressly authorized, "use scraping techniques to mine or otherwise scrape data" from the App,
  Site or Functionality, and not to distribute or create derivative works of the Site. Under "Acceptable Use and
  Enforcement Rights", conduct that overloads or overburdens the Site is prohibited. The only license granted is
  a limited right to use the App and Site; no right to reproduce or redistribute Site content is granted. No
  clause names bots, crawlers or scripts. The clauses on "AI Agents" concern agents given access to a wallet,
  which this eval never did.
- https://docs.phantom.com/robots.txt: for all user agents it carries the line "Content-Signal: ai-train=yes,
  search=yes, ai-input=yes", disallows only /cdn-cgi/ and /_next/ (with /_next/image allowed), and sets no crawl
  delay. No documentation path is disallowed.
- https://docs.phantom.com/resources/mcp-server: describes the docs MCP server as connecting AI coding
  assistants to Phantom's developer documentation. It states no rate limit, usage limit, sign-in, eligibility
  rule or terms of its own.
- Developer Portal Terms, https://phantom.com/developer-portal-terms, effective Feb 10, 2026: cover the
  Developer Portal and its Services only. They do not mention docs.phantom.com or the docs MCP server, and have
  no clause on benchmarking, publishing evaluations or automated access. This eval did not use the Portal.
- No page read contains a clause against benchmarking or publishing an evaluation of the docs MCP server.

How the eval's three kinds of contact with Phantom's site line up with that (the checker's reading, not a legal
conclusion):
- Arm B: 300 sessions (plus 16 in the probe and pilot) used the docs MCP server for what its page says it is
  for, one session at a time, 512 tool calls in all across the full run, probe and pilot [RAN, counted from the
  run records]. No stated limit was found.
- fetch_docs.py: one pass over the 116 pages listed in Phantom's own llms.txt, one request per second, about
  three minutes [READ, MANIFEST]. This is the contact closest to the scraping clause. Phantom publishes llms.txt
  and Markdown copies of its pages for machine readers, and its robots.txt signals that AI input use is allowed,
  but whether that amounts to "expressly authorized" under the Terms of Use is a question this spec does not
  answer.
- Reuse: the terms grant no right to redistribute Site content. Consistent with that, the downloaded pages, the
  supporting quotes, the raw run records and the answers are kept out of the repository; it holds questions,
  reference answers written for this eval, grades and links.

### 11.10 Phantom's terms, checked on the pages themselves (added 2026-11-24, 12:50 PM EST, by the checker)

Written by the claude.ai checker session session_01QoEWPS6VLoK2tPAr3rj4m2 (Claude Fable 5.2) at Eric's request
("run the check on Phantom terms", 12:48 PM). Section 11.9 is left as written; its [LEAD] tag is replaced by the
readings below. This is still not legal advice.

[READ, 2026-11-24 about 12:48 PM EST: each page was opened in a browser and its text searched directly]

- https://phantom.com/terms: the page shows "Last updated: November 20, 2026". The "Site" definition reads
  "as well as sub-domains for Phantom's product offerings (collectively, the "Site")". The restrictions sentence
  begins "Except as expressly authorized, you will not, and will not attempt to" and its item (iv) reads "use
  scraping techniques to mine or otherwise scrape data (including but not limited to Content) from the App or
  Site or Functionality". Item (i) covers modifying, distributing or creating derivative works of the Site. The
  license is "a limited, non-exclusive, non-transferable, non-sublicensable, fully-revocable right to use the
  App and Site". The acceptable-use list includes conduct that "could damage, disable, overburden, or impair the
  functioning of the Site or Functionality". Word counts on the page: "bot" 0, "robot" 0, "crawl" 0, "spider" 0,
  "script" 0, "benchmark" 0, "scrap" 2 (both in the one restrictions passage), "automated" 4 (AI agents with
  wallet access, automated translation, and automated review of profile pictures).
- One clause 11.9 did not record, directly before the restrictions sentence: "You agree not to use the Site or
  Functionality in any manner or for any purpose other than as expressly permitted by this Agreement." This is
  broader than the scraping item and applies to any use of the Site.
- https://docs.phantom.com/robots.txt, in full: "User-agent: *", "Content-Signal: ai-train=yes, search=yes,
  ai-input=yes", "Disallow: /cdn-cgi/", "Allow: /_next/image", "Disallow: /_next/", "Sitemap:
  https://docs.phantom.com/sitemap.xml".
- https://docs.phantom.com/resources/mcp-server: says the server "connects AI coding assistants like Cursor,
  Claude, and VS Code to Phantom developer documentation". On the page, "rate limit" appears 0 times, "limit" 0,
  "terms" 0, "api key" 0; "authentication" appears twice, both about wallet topics the docs cover, not about
  access to the server. The only tool named on the page is SearchPhantomDeveloper.
- https://phantom.com/developer-portal-terms: "Effective Date: Feb 10, 2026". Services are "the APIs, SDKs or
  other tools and functionality provided to via the Portal". On the page, "docs.phantom" appears 0 times, "MCP"
  0, "benchmark" 0, "scrap" 0, "crawl" 0, "automated" 0.

Not resolved: a search result for the en-GB copy of the Terms of Use showed "Last updated: March 17, 2026". That
copy was not opened.

A fourth docs inconsistency found by this check: the docs MCP server page names one tool, SearchPhantomDeveloper,
while the live server lists two, search_phantom_developer and query_docs_filesystem_phantom_developer, in the
init record of the probe and of all 300 Arm B answers [READ, runs/probe.jsonl and runs/answers.jsonl]. The second
tool is not mentioned on the page.

The reading in 11.9 of how the eval lines up with the terms stands, with one addition: because of the "expressly
permitted" clause, the question for the page download is whether Phantom's llms.txt, its Markdown copies and the
robots.txt content signal amount to express permission. This spec does not answer that.

Also added in this change, at Eric's request: traces.jsonl, one row per Arm B answer with the tool name, the
query or command the model sent, the size of each result and whether it was an error, plus turns, seconds and
cost. It holds no result text, no answer text, no session ids and no local paths [RAN: 300 rows, 485 tool calls,
no input was cut off; the longest is 212 characters].
