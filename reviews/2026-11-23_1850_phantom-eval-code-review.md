## Eval code review (independent, Agent SDK)

**Verdict:** safe after fixes. The pilot's numbers are right: all 30 pilot answers are valid and were graded once, and report.py's logic gives exactly my hand count. The rules, blindness and per-agent caps hold up. Three paths can still make the full-run tables wrong without any visible sign, and each fix is a few lines:
- report.py quietly leaves out items that errored once and were never retried, and questions that were never run. A single `--full` start never retries anything.
- The comment saying a stopped run "stays balanced" is false. Arm A runs 4 agents at a time and Arm B runs 1, so a cap or deadline stop leaves Arm B with far fewer items.
- Nothing stops two processes from writing one answers file. That can run items twice, overspend `--total-usd`, and leave a grade on an answer that was later replaced.

| # | Severity | File:line | Finding | Failing input | Fix in one line |
| --- | --- | --- | --- | --- | --- |
| 1 | HIGH | report.py:90-96, evalkit.py:207-208, evalkit.py:299 | Items in "retry" state, and questions never run, are not in any cell. So N shrinks and the strict denominator drops exactly the hard items NO_ANSWER was meant to keep. run_jobs runs each job once per start, so every first error stays "retry" until a second start. The deadline message (run_arms.py:317) says "Do not rerun". The only trace is a count in the Errors section (report.py:224-225); there is no WARNING next to the table. | One full start. `q010\|claude-opus-5-5\|B` has one record with `"error": "result subtype error_max_turns"`. Opus B shows N=99, and q010 is also missing from the paired table. If Arm B errors more often, B's accuracy is pushed up. | Build cells from questions.json x models x arms: score retry or missing items as NO_ANSWER (or a "pending" column), print a WARNING above the table, or retry once in the same start. |
| 2 | MEDIUM | run_arms.py:68, run_arms.py:312, evalkit.py:276-299 | "question outer: a run stopped by the cap stays balanced" is false. gather starts every job, and the A lane (4 at a time, 1 turn each) races ahead of the B lane (1 at a time, 2-4 turns). On a "total cap" or "deadline" stop the per-arm table compares A on about 100 questions with B on far fewer. | `--full --total-usd 20`: the cap is hit with A done through about q090 and B through about q030. The per-arm strict numbers cover different question sets. | Run lane B and lane A in question lockstep (or run B first), or limit the per-arm table to questions final in both arms. |
| 3 | MEDIUM | run_arms.py:303-310, evalkit.py:116-122, judge.py:121-122 | No lock file. Two starts on one out file each carry the spend from their own start and each run the same todo keys. Results: an item answered twice (and up to 4 attempts), up to twice `--total-usd` spent, and item_status taking `good[-1]` while the judge may already have graded the earlier answer. judge.py's `done` is by key only, so the new answer is never graded. report.py:88 then shows the old grade with the new answer's words and tool calls. | Terminal 1: `run_arms.py --full --total-usd 90`. Terminal 2 (thinking 1 hung): the same command. Each Budget allows about $90. | Take an exclusive lock (fcntl.flock on out + ".lock") for the whole run in run_arms, judge and make_questions; store the answer's session_id in the judgment and match on it in report. |
| 4 | LOW | evalkit.py:116-122, evalkit.py:105-112 | A partial last line has no newline. The next append is glued onto it, so the first record of the next start is also unreadable. Its cost drops out of spent_in, so the cap carry-over is short by that amount, and the item gets an extra attempt (a third one if the lost record was the retry). | A kill during a large Arm B record (tool_results > 8 KB, so more than one write call), then a restart. | In append_jsonl, write a "\n" first if the file does not end in a newline. |
| 5 | LOW | judge.py:113-117 | The second judge's 100 are re-picked from the current answered set on every start. If answers changed in between (a retry finished), a restart grades a different sample, so more than 100 get graded and spend under the Sonnet cap. | Run --second-judge, then a run_arms retry turns 1 item to answered, then run --second-judge again: up to 100 new keys. | Save the picked keys to a file on the first run and reuse them. |
| 6 | LOW | report.py:120 | The Arm B tool list includes tools from invalid Arm B records. | One invalid record whose init tools hold an extra tool: that tool is listed in RESULTS.md as an Arm B tool. | Filter on `arm_b_invalid(r) is None`. |
| 7 | LOW | make_questions.py:161-178 | A batch with items None is re-run on every start with no attempt limit; only the total cap bounds it. The set is frozen, so this matters only if make_questions is run again. | A batch whose output never parses. | Apply MAX_ATTEMPTS per batch. |
| 8 | LEAD | runs/pilot_answers.jsonl rows 1, 4 | Haiku's reported cost looks about 10x too low for its usage. Row 1: 613 cache-creation and 198 output tokens reported as $0.000176. Row 4 (Arm B): 8,633 cache-creation tokens, $0.00127. I could not check Haiku 5.5 pricing here. If the CLI under-reports, `--total-usd` and spent_in are not real caps. | -- | Compare the pilot's Billing delta with the logged $0.57 before the full run. |
| 9 | LOW (test gap) | tests/test_fixes2.py:189-204, tests/* | test_blind_csv_has_no_cell_information passes because every answer is "x". Missing tests: report with retry-state items or never-run questions (#1), lane imbalance on a stop (#2), concurrent writers or a stale judgment (#3), and an append after a partial line (#4). | -- | Add one test for each. |

**Pilot table recomputed by hand** (30 answers: no errors, all subtype success, every Arm B record "connected" with exactly the two docs tools; 30 judgments, one per key, none with an error):

| Model | Arm | Grades q001-q005 | Strict | Half-credit | $ per correct |
| --- | --- | --- | --- | --- | --- |
| haiku | A | R R C R R | 0.200 | 0.200 | 0.0010 |
| haiku | B | C C C C C | 1.000 | 1.000 | 0.0012 |
| sonnet | A | P R C C R | 0.400 | 0.500 | 0.0123 |
| sonnet | B | C C C C C | 1.000 | 1.000 | 0.0108 |
| opus | A | P C C C P | 0.600 | 0.800 | 0.0201 |
| opus | B | C C C C C | 1.000 | 1.000 | 0.0239 |

(R = REFUSED, C = CORRECT, P = PARTLY.)

- **Paired strict B - A:** haiku +0.800, sonnet +0.600, opus +0.400.
- **Paired half-credit B - A:** haiku +0.800, sonnet +0.500, opus +0.200.
- **Match:** report.py's logic (report.py:140-159, 168-190) gives the same numbers. With no retry, no_answer or ungraded items, none of the findings above changes the pilot.
- **Pilot spend:** answers $0.5658, judge about $0.199.

**What you read:**
- SPEC.md sections 4, 5, 6 and 11 (including 11.1-11.3).
- evalkit.py (all), run_arms.py (all), judge.py (all), report.py (all).
- make_questions.py:150-197 (write_all), plus a grep for the deadline and budget checks.
- tests/test_fixes.py Fix2Retry; tests/test_fixes2.py Fix9Blind and Fix10Report; the test name list for every test file.
- runs/pilot_answers.jsonl (key, error, subtype, cost, turns, MCP status, init tools, one usage) and runs/pilot_judgments.jsonl (key, grade, error, cost).
- questions.json (100 ids) and questions.sha256.
- Repo-wide grep: `@phantom/mcp-server` appears only as a negative assertion in a test; the API key is never printed or written.

**Not checked, and why:**
- fetch_docs.py, make_questions.py's validator and --recollect, and tests/test_offline.py and tests/test_decisions.py in detail: lower priority for the full run, and the questions are already frozen.
- runs/probe.jsonl and runs/make_questions.jsonl contents: section 11 reports both pass --check, and I did not re-verify that.
- questions.sha256 against the file: I cannot hash without running commands.
- How the CLI actually enforces tools, hooks and env: I would need to run it; I relied on the pilot init records.
- Haiku 5.5 pricing (#8): no web access.