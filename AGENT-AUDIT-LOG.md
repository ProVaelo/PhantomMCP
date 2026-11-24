# Agent audit log

Every agent that wrote or reviewed this work, with its runtime id. Times are EST (UTC-05:00).

| When | Agent id | Model | Role | Scope | Outcome |
| --- | --- | --- | --- | --- | --- |
| 2026-11-23 5:05 PM | claude.ai session `session_01QoEWPUEphZaChmargTBGok` | Claude Fable 5.2 | Spec author | Wrote SPEC.md sections 1-10 and two draft files, later superseded | Handed off at 5:30 PM |
| 2026-11-23 5:15 PM to 2026-11-24 12:18 PM | Claude Code session `a4938a32-397b-43e0-8d40-68f4d1bcc7d2` | Claude Opus 5.5 | Builder | Wrote all code and tests; SPEC.md section 11. Ran no paid step | Accepted after each change was read from disk and tested by the checker |
| 2026-11-23 5:29 PM to 2026-11-24 | claude.ai session `session_01QoEWPS6VLoK2tPAr3rj4m2` | Claude Fable 5.2 | Checker | Read every script and record; verified each step from disk; wrote prompts/eval-code-review.md, questions_public.json, scores.csv, README.md, this log; graded the 30-answer sample (approved by Eric); fixed three clock-dependent tests; added the q038 limit to report.py and SPEC.md 11.8; read Phantom's terms after the run and recorded them in SPEC.md 11.9 and 11.10; built traces.jsonl | Results recomputed independently and matched RESULTS.md |
| 2026-11-23 5:36 PM | Agent SDK session `4dbcaf9b-1977-4fdc-a366-c3808ca9ba09` | claude-haiku-5-5 | Probe, Arm B | One question; Phantom docs MCP tools only | Success, $0.0017 |
| 2026-11-23 5:51 PM to 5:57 PM | 13 Agent SDK sessions, listed below | claude-opus-5-5 | Question writers | Read/Glob/Grep inside corpus/ only | 125 items written, 123 kept, $3.00 |
| 2026-11-23 6:12 PM | Agent SDK session `f2a41d62-9d11-47b4-b341-54be0f293f3d` | claude-opus-5-5 | Read-only reviewer: spec | Read/Glob/Grep/WebFetch/WebSearch | Success, $0.51, "approvable after fixes"; report in reviews/ |
| 2026-11-23 6:45 PM | 30 answer and 30 judge Agent SDK sessions | haiku, sonnet, opus 5.5; judge opus 5.5 | Pilot | Arm A no tools; Arm B docs MCP only; judge no tools | Success, $0.27 + $0.20 |
| 2026-11-23 6:50 PM | Agent SDK session `346576bf-e2f5-4600-8b0f-9b9f464e06bb` | claude-opus-5-5 | Read-only reviewer: code | Read/Glob/Grep | Success, $0.91, "safe after fixes"; report in reviews/ |
| 2026-11-23 7:27 PM to 7:56 PM | 600 Agent SDK sessions | haiku, sonnet, opus 5.5 | Full run answers | Arm A no tools; Arm B docs MCP only | 600 of 600 success, $6.58 |
| 2026-11-23 8:13 PM to 8:18 PM | 600 Agent SDK sessions | claude-opus-5-5 | Judge of record | No tools | 600 graded, $4.11 |
| 2026-11-23 8:35 PM | 100 Agent SDK sessions | claude-sonnet-5-5 | Second judge | No tools | 100 graded, $0.34 |

The session id of every eval agent (probe, writers, answers, judges) is stored in its record in the run files
(`runs/*.jsonl`). Those files are kept out of this repository because they contain text copied from Phantom's docs.

Human steps: Eric ran every paid command in his own shell and made the decisions recorded in SPEC.md section 11.

## Question writer sessions

| Batch | Agent SDK session |
| --- | --- |
| b01 | `791a20cf-0a7f-4ea8-a248-10b5908436f4` |
| b02 | `29920f4f-b503-4f96-ad71-06b5af739e6b` |
| b03 | `39524b42-2b54-4075-aeec-0323d6aab653` |
| b04 | `df2dd957-7d5e-4fcd-9828-889e23c684e6` |
| b05 | `b45e5864-f6ae-447d-92a3-2b4f068c18c3` |
| b06 | `9bb176be-6fa9-470d-b8ab-609951fc5913` |
| b07 | `1af4fc30-c8f9-43e5-99fd-384861ba0027` |
| b08 | `679786e7-ea5d-47e3-90c1-74fef964e7cd` |
| b09 | `de14814d-4109-4065-9c05-d89598b0b464` |
| b10 | `6bf0ac09-5354-43d3-ab0d-af6fc828407f` |
| b11 | `00e33392-774f-4761-85fe-3c85a6bc58b9` |
| b12 | `838667f4-1204-403c-95b6-5c87bbf32a98` |
| b13 | `b6093b2a-59ad-499d-a48f-33714cb0a266` |
