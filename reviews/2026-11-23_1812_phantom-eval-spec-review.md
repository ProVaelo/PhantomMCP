## Eval spec review (independent, Agent SDK)

**Verdict:** approvable after fixes. The design is basically sound: paired questions, frozen set, a quote check, a pilot first, and the limits stated. The money and the deadline both look workable. Four problems need fixing before the full run:

- **Tool isolation is only implied.** Section 4 says Arm B gets "only its tools allowed", but the SDK docs say `allowed_tools` "does not restrict Claude to only these tools". The spec never makes `tools=[]`, `strict_mcp_config=True`, `setting_sources=[]`, `permission_mode="dontAsk"` and an auto-memory switch-off required settings.
- **A failed MCP connection silently turns Arm B into Arm A.** The SDK docs say the run continues without that server's tools, and nothing in the spec catches it.
- **Tests T3, T4 and T7 check behaviour, not configuration.** They can pass while the rule they guard is broken.
- **"Improves" has no numeric definition.** REFUSED scoring, answer length and judge self-preference (Opus writes the questions, answers, and judges) are not handled.

| # | Severity | Spec section | Finding | Evidence | Fix in one line |
| --- | --- | --- | --- | --- | --- |
| 1 | CRITICAL | 4 step 4, 5 | "Only its tools allowed" reads like `allowed_tools`. That option only auto-approves tools; it does not restrict them. Arm B keeps every built-in tool unless `tools` is also set. | [READ] code.claude.com/docs/en/agent-sdk/python, allowed_tools: "This does not restrict Claude to only these tools... Use disallowed_tools to block tools" | Make these required for every agent: `tools=[]`, `allowed_tools=["mcp__phantom-docs__SearchPhantomDeveloper"]`, `permission_mode="dontAsk"`, `strict_mcp_config=True`, `setting_sources=[]`. |
| 2 | CRITICAL | 4 step 4, 6 | If the MCP server is failed, needs-auth or pending, the run carries on with no MCP tools. That Arm B item is then really Arm A, and it gets scored and resumed as done. | [READ] agent-sdk/mcp, OAuth section: "the agent run continues without that server's tools"; Examples: "Claude can fall back to built-in tools when the server is unavailable" | Record the init `mcp_servers` status and tool list for every Arm B item. If the server is not connected, or the item made zero searches, mark it invalid and retry it; never count it as finished. |
| 3 | HIGH | 5, 4 | Auto memory and `~/.claude.json` are loaded even with `setting_sources=[]`. Memory saved for this folder goes into the system prompt of every agent, judge included, and may hold Eric's notes about Phantom. | [READ] agent-sdk/claude-code-features, "What settingSources does not control": auto memory "Loaded into the system prompt at session start" | Pass `env={"CLAUDE_CODE_DISABLE_AUTO_MEMORY":"1"}` and `cwd=` an empty temp folder; check the init message. |
| 4 | HIGH | 4 step 2 | `make_questions.py` gets Read/Glob/Grep. If `allowed_tools` lists a bare `"Read"`, every read anywhere on disk is auto-approved, including `.env`. Nothing limits it to `corpus/`. | [READ] python reference, allowed_tools auto-approves; [LEAD] how path-scoped rules behave | Set `cwd=corpus/`, use path-scoped rules such as `Read(./corpus/**)` rather than a bare `Read`, and add `disallowed_tools` `Read(**/.env*)`. |
| 5 | HIGH | 6 T3, T4 | "Shows no tool calls" passes when the agent has tools but didn't use them. "Only mcp tool calls" passes even if the wallet server or Bash is loaded. | spec SPEC.md:89-90 | Assert that the init `tools` list is exactly `[]` (Arm A) and exactly `[mcp__phantom-docs__SearchPhantomDeveloper]` (Arm B), and that `mcp_servers` lists only phantom-docs, status connected. |
| 6 | HIGH | 4 step 5, 8, 6 T7 | The judge is Opus, which also wrote the questions and is one of the models being judged (self-preference). Blindness only checks the prompt template, but answers give the arm away ("according to the docs search...", tool names, citations). | SPEC.md:68-69, 93 | Strip tool and citation phrases before judging, or tell both arms not to cite. Use a second judge (Sonnet) on a subset. Stratify Eric's 30 grades across arm and model. Report Opus-as-judge as a limit. |
| 7 | HIGH | 7, 8 | "Improves" is not defined numerically. With n=100 and one run, a 95% interval on a paired difference is roughly +/-8 to 12 points. | SPEC.md:110 | Primary metric: accuracy = CORRECT/N (PARTLY reported separately, REFUSED counted as not correct). Report the B-minus-A paired difference with a bootstrap or McNemar interval per model, and a cost per correct answer. |
| 8 | MEDIUM | 4 step 5 | REFUSED is not scored. Arm A abstaining honestly vs hallucinating changes the conclusion. | SPEC.md:68-69 | Report CORRECT/PARTLY/WRONG/REFUSED counts per cell. Count REFUSED as not correct, and report the hallucination rate (WRONG) separately. |
| 9 | MEDIUM | 4 step 4 | The spec sets no word limit and no rule for the shared prompt. Longer answers get graded better. A prompt that says "use the search tool" invites Arm A to pretend it searched. | SPEC.md:63, 130-133 | One neutral system prompt in both arms ("Answer from what you know or any tools available; say if unsure; at most 150 words"), with length checked in the report. |
| 10 | MEDIUM | 4 step 2-3 | The quote check proves the quote exists, not that it supports the answer. Eric samples only 20 of 100, so wrong references can survive. Questions answerable from general Solana or EVM knowledge, or from the `.md` header text, don't measure the MCP. | SPEC.md:52-58; observed `.md` pages start with a "Documentation Index" banner | Strip the banner. Require each question to need a Phantom-specific fact. Have Eric review all 100, or 40+ with a stop rule. Have the judge flag "reference seems wrong", and re-check those items. |
| 11 | MEDIUM | 4, 8 | Drift between the downloaded corpus and the MCP index is not handled, and Arm B tool results are not recorded, so a wrong Arm B answer can't be put down to retrieval or to the model. The "Updates" changelog page changes often. | SPEC.md:66; llms.txt "Optional" section, Updates link | Log tool inputs and results (truncated). Record whether the source URL came back in the results. Re-fetch the corpus after the run and drop items whose source page changed. |
| 12 | MEDIUM | 6 T5, 4 | `max_budget_usd` is a client-side estimate that "can pass this value". The total cap is only checked between agents, so the overshoot grows with how many agents run at once. T5 passes regardless of how far it overshoots. | [READ] python reference, max_budget_usd | Check the cap before each launch using spend so far plus the per-agent cap of every running agent. T5 should assert spend <= cap + concurrency x per-agent cap. |
| 13 | MEDIUM | 6 T6 | Resume can skip items that errored or had a failed MCP connection, if they were written to disk. | SPEC.md:92 | Count an item finished only if subtype is success, cost is not null, and (Arm B) MCP was connected; add a test with a planted failed record. |
| 14 | LOW | 6 T1 | listed = fetched + failed holds even if every fetch fails, or if a `.md` URL returns HTML. | SPEC.md:87 | Also assert failed is at most 5% and every file starts as Markdown, not `<!DOCTYPE`. |
| 15 | LOW | 2 | Tags overstate the evidence: "[READ ... via web search]"; the U2 allow pattern `mcp__phantom-docs` (no `__*`) is not in the MCP docs. | HANDOFF:111; [READ] agent-sdk/mcp shows `mcp__server__*` or full names | Use the full tool name, now documented; re-tag. |
| 16 | LOW | 4 step 4 | Tool results over 25k tokens are saved to a file and the agent is told to read it back, which it can't do without Read. | [READ] agent-sdk/mcp, "Tool output exceeds maximum allowed tokens" | Log when this happens; the pilot will show whether search results get that large. |

**Missing tests:**
- The wallet server `@phantom/mcp-server` is absent from the init `mcp_servers` list in every arm, including the judge and question writer.
- Auto memory and CLAUDE.md are absent from what the agent was given.
- The judge sees no arm cues in the answer text.
- Word limit holds.
- `total_cost_usd` is never null.
- Arm B records with zero searches are flagged.

**Budget and timeline (my estimate, [LEAD]: 5.5-series prices not looked up; I assumed $5/$25, $3/$15 and $1/$5 per million input/output tokens for Opus/Sonnet/Haiku):**
- **Arm B cost:** about 3 turns, about 10k input per turn with caching, about 0.8k output. That is roughly $0.18 per question for Opus, $0.11 for Sonnet and $0.04 for Haiku, so about $33 for 300 questions.
- **Arm A cost:** a short custom prompt, about 3k in and 0.5k out, so about $5 for 300.
- **Judge cost:** about 2.5k in and 0.1k out at Opus prices is about $0.015, so about $9 for 600 gradings; double it for overhead and call it about $18.
- **Total:** about $55-60, inside $80 + $25. The earlier $0.14 smoke run likely carried the default Claude Code system prompt, so the pilot number decides.
- **Time:** Arm B in series takes about 30-60 s per session (CLI start, MCP connect, 2-4 model turns). 300 sessions is about 2.5-5 h. Arm A and the judge can run in parallel, under 1 h each.
- **Schedule:** about 25 h remain, and people are in the loop (Eric reviewing questions, the code review, the pilot, sleep). The full Arm B run must start by about 12:00 PM Nov 24 to leave room for retries and judging before 7:00 PM. Write that start time into the spec as a go/no-go.

**Phantom facts as observed:**
- **MCP URL:** https://docs.phantom.com/mcp [READ, docs.phantom.com/resources/mcp-server].
- **Transport:** the page shows Cursor with type "sse", VS Code with type "http", and Claude Code with `claude mcp add --transport http phantom-docs ...`. So http is the documented choice for Claude.
- **Auth:** the page mentions no sign-in, API key, OAuth, rate limit or terms. U1 is still open until the pilot.
- **Tool name:** `SearchPhantomDeveloper` (documented), so the full name is `mcp__phantom-docs__SearchPhantomDeveloper`.
- **llms.txt counts:** 15 top-level sections and 118 links in total, counting the 8-link "Phantom Portal" subsection (110 without it). Bitcoin (6) and Sui (5) are marked deprecated. These counts come from a summarizing fetch, so they are a [LEAD], not a hand count. The links themselves carry no `.md` suffix.
- **Other llms.txt content:** a "Phantom MCP server" section documents the wallet server (30-tool inventory). Questions from that section are fine, but the wallet server must not be connected.
- **`.md` serving:** confirmed raw Markdown for `/resources/mcp-server.md` and `/introduction.md`. Each starts with a "Documentation Index" banner pointing to llms.txt.

**What you checked:**
- **Files:** SPEC.md (all sections) and HANDOFF-phantom-eval.md.
- **Phantom pages:** docs.phantom.com/llms.txt (fetched twice), /resources/mcp-server, /resources/mcp-server.md, /introduction.md.
- **Agent SDK docs** (code.claude.com/docs/en/agent-sdk/: python, mcp, claude-code-features):
  - Confirmed: `tools` (only the preset form is described), the `mcp_servers` http/sse types, a string `system_prompt`, `"dontAsk"` ("Deny calls that would otherwise prompt"), `max_turns`, and `total_cost_usd` as a field (`float | None`; the docs prefer `model_usage` and call it an estimate).
  - Confirmed with caveats: `strict_mcp_config` (ignores `.mcp.json`, user settings, plugin servers and claude.ai connectors), `setting_sources=[]` (but managed settings, `~/.claude.json` and auto memory still load), and `max_budget_usd` (can overshoot).
  - Contradicts the spec's reading: `allowed_tools` auto-approves; it does not restrict.
  - Not stated: what `tools=[]` does. The docs only describe the preset form, so the empty-list case rests on section 10's reading of the SDK source and on the pilot.

**Not checked, and why:**
- The draft/ folder and the new scripts: out of scope.
- Exact 5.5-series prices: not fetched, to stay inside the $5 cap; the pilot will measure them.
- The cost-tracking and permissions pages, including whether a bare `mcp__phantom-docs` permits the server's tools: not fetched, to save budget; using the full tool name avoids the question.
- The second half of the Python reference (past 100k characters).
- Phantom's terms (U4): Eric decided to go ahead without them.
- The MCP endpoint itself: forbidden by the rules.
- A hand count of the llms.txt links: the fetch tool only summarizes.