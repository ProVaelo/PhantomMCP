# Phantom docs MCP eval: results

Generated 2026-11-24T12:32:18-05:00 by report.py from runs/answers.jsonl and runs/judgments.jsonl.

- Question set: 100 questions, questions.json sha256 `719183d540c69ec934b900937f7983fc4cb75fc632e726df595d02bfc685cdd0`
- Answer runs: 2026-11-23T19:27:31-05:00 to 2026-11-23T19:56:33-05:00
- Arm A: no tools. Arm B: Phantom docs MCP server (https://docs.phantom.com/mcp) tools only.
  - Arm B tool `mcp__phantom-docs__query_docs_filesystem_phantom_developer`: takes shell-style commands (for example rg and sed) that Phantom's server runs over its own docs files, so Arm B can full-text search the docs, not only query a search index
  - Arm B tool `mcp__phantom-docs__search_phantom_developer`
- Judge: claude-opus-5-5, blind to model and arm. Graded 600 of 600 final answers.
- Spent: answers $6.58 (all attempts), judge $4.11

## Accuracy and cost per model per arm

Strict accuracy (primary, Eric 2026-11-23 6:18 PM) = CORRECT / N, where N is every question in the set for that model and arm (fix 11); PARTLY, WRONG, REFUSED, NO_ANSWER, ungraded and PENDING all count as not correct. Half-credit = (CORRECT + 0.5 x PARTLY) / N. Spend counts every attempt, retries included.

| Model | Arm | Strict | Half-credit | N | Correct | Partly | Wrong | Refused | No answer | Ungraded | Pending | Mean $/item | $ per correct | Mean words | Mean tool calls | Arm B 0-tool answers | Mean s |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 | A | 0.160 | 0.170 | 100 | 16 | 2 | 3 | 79 | 0 | 0 | 0 | 0.0002 | 0.0015 | 70 | 0.0 | - | 2.1 |
| claude-haiku-5-5 | B | 0.970 | 0.980 | 100 | 97 | 2 | 1 | 0 | 0 | 0 | 0 | 0.0013 | 0.0013 | 63 | 1.9 | 0/100 | 3.0 |
| claude-sonnet-5-5 | A | 0.370 | 0.445 | 100 | 37 | 15 | 8 | 40 | 0 | 0 | 0 | 0.0046 | 0.0124 | 61 | 0.0 | - | 3.3 |
| claude-sonnet-5-5 | B | 0.990 | 0.995 | 100 | 99 | 1 | 0 | 0 | 0 | 0 | 0 | 0.0193 | 0.0195 | 54 | 1.4 | 0/100 | 4.7 |
| claude-opus-5-5 | A | 0.540 | 0.590 | 100 | 54 | 10 | 3 | 33 | 0 | 0 | 0 | 0.0109 | 0.0202 | 72 | 0.0 | - | 4.5 |
| claude-opus-5-5 | B | 0.990 | 0.995 | 100 | 99 | 1 | 0 | 0 | 0 | 0 | 0 | 0.0294 | 0.0297 | 92 | 1.6 | 0/100 | 6.5 |

## Arm B minus Arm A, per model (paired questions)

Paired only on questions final in both arms: graded, or NO_ANSWER. Questions PENDING or ungraded in either arm are left out and counted. Interval: 95% bootstrap over questions.

| Model | Paired | Left out | Strict A | Strict B | Strict B - A | 95% interval | B better / A better / tie | Half-credit A | Half-credit B | Half-credit B - A | 95% interval | No answer A | No answer B | Extra $ per question |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 | 100 | 0 | 0.160 | 0.970 | +0.810 | +0.730 to +0.880 | 81 / 0 / 19 | 0.170 | 0.980 | +0.810 | +0.730 to +0.880 | 0 | 0 | +0.0011 |
| claude-sonnet-5-5 | 100 | 0 | 0.370 | 0.990 | +0.620 | +0.520 to +0.710 | 62 / 0 / 38 | 0.445 | 0.995 | +0.550 | +0.460 to +0.635 | 0 | 0 | +0.0147 |
| claude-opus-5-5 | 100 | 0 | 0.540 | 0.990 | +0.450 | +0.350 to +0.550 | 45 / 0 / 55 | 0.590 | 0.995 | +0.405 | +0.315 to +0.495 | 0 | 0 | +0.0185 |

## Judge agreement

The Opus judge (claude-opus-5-5) is the judge of record for every table above. Agreement is shown beside it, with the checker's grades (approved by Eric) and with a second judge.

### Opus judge versus the checker (Claude Fable 5.2), grades approved by Eric

The checker is a Claude model. No independent human grading was done.

- 30 answers graded by both (0 rows unusable).
- Exact agreement on four grades: 100%; Cohen's kappa 1.00.
- Agreement on CORRECT versus not: 100%.

### Opus judge versus claude-sonnet-5-5 (second judge, same blind prompt)

- 100 answers graded by both (100 graded by Sonnet).
- Exact agreement on four grades: 96%; Cohen's kappa 0.91.
- Agreement on CORRECT versus not: 99%.
  - Opus PARTLY, Sonnet WRONG: 2
  - Opus CORRECT, Sonnet PARTLY: 1
  - Opus WRONG, Sonnet REFUSED: 1

## Errors and retries

- 0 answer attempts ended in an error. Each item gets one try and at most one retry.
- Items: 600 answered, 0 final NO_ANSWER (scored 0), 0 waiting for their retry and 0 never run (both PENDING, counted as not correct).
- Answered but not graded (judge failed or not run yet): 0.

## Limits

- Arm B includes Phantom's docs filesystem tool (shell-style rg/sed over the docs, run on Phantom's side), so Arm B measures docs search plus full-text lookup, as Phantom ships it.
- The judge is a Claude model (claude-opus-5-5) grading Claude models, including itself (self-preference). A second judge (claude-sonnet-5-5) re-grades 100 answers as a cross-check, and the checker (Claude Fable 5.2, a Claude model) graded 30, approved by Eric.
- Questions and reference answers were written by a Claude model from the same docs the MCP tool searches, so Arm B is favored.
- One run per item; no repeat runs, so small differences mean nothing. Intervals are over questions only.
- Models may have seen older Phantom docs in training (Arm A).
- The judge is not told the model or arm, and both arms are told not to mention tools, searches or sources, but an answer can still reveal its arm in its own words.
- Both arms use the same short custom system prompt; the Claude Agent SDK CLI may still add its own text.
- Docs were downloaded once (2026-11-23T17:46:20-05:00); the MCP server searches Phantom's live index, which may differ.
- The 30-answer check was graded by the checker, a Claude model (Claude Fable 5.2), and approved by Eric; it was not graded independently by a human. The checker had seen the aggregate results first.
- q053 is a flawed item: its reference (250x250px minimum) comes from Phantom's Create App page, while the Edit App Info page the question names says up to 250x250px. All three Arm B answers followed the Edit App Info page and were graded PARTLY. Scores were not changed.
- q038 is a flawed item: Phantom's docs give two reasons a transaction found onchain can differ from the one submitted (Lighthouse assertion instructions, and priority fees that Phantom applies automatically), and the reference has only the first. One Arm B answer (claude-haiku-5-5) gave the second and was graded WRONG. Scores were not changed.

The downloaded Phantom docs are not published with these results; only questions, scores and links are.
