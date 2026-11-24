# Phantom docs MCP eval

An evaluation of Phantom's public docs MCP server (`https://docs.phantom.com/mcp`): how much does it improve
Claude's answers to questions about Phantom's developer docs, by model and by cost?

Each of 100 questions was answered six times: three models, each with no tools (Arm A) and with only Phantom's
docs MCP server (Arm B). An Opus judge graded every answer without being told the model or the arm.

## What it found in Phantom's docs

Building and checking the eval turned up four places where Phantom's developer docs disagree with themselves,
split one answer across two pages, or differ from the live server. Line numbers refer to the Markdown copies
downloaded on 2026-11-23.

| # | Page A | Page B | The problem |
| --- | --- | --- | --- |
| 1 | [Create App](https://docs.phantom.com/phantom-portal/create-app), line 22 | [Edit App Info](https://docs.phantom.com/phantom-portal/edit-app-info), line 22 | The app icon is "250x250px minimum" on one page and "up to 250x250px" on the other |
| 2 | [Introduction](https://docs.phantom.com/introduction), line 35 | [MCP server tools](https://docs.phantom.com/phantom-mcp-server/tools) | The introduction says the wallet MCP server has "13 tools across two capability groups"; the tools page documents 26 named tools under four groups |
| 3 | [Lighthouse](https://docs.phantom.com/developer-powertools/lighthouse), line 15 | [Solana priority fees](https://docs.phantom.com/developer-powertools/solana-priority-fees), lines 48-54 | Each page gives a different way Phantom changes a dapp's transaction before it lands onchain (Lighthouse assertions; automatic priority fees). Neither page mentions the other's, so a developer reading one gets half the answer |
| 4 | [Docs MCP server](https://docs.phantom.com/resources/mcp-server) | The live server at `https://docs.phantom.com/mcp` | The page documents one tool, `SearchPhantomDeveloper`. The server exposes two, under other names: `search_phantom_developer` and `query_docs_filesystem_phantom_developer`. The second, which runs `rg`, `sed` and `cat` over the docs files, is not documented on the page, and it is the tool the largest model reached for first |

How each one surfaced:

- 1 is question q053. All three models followed the page the question named, and each was marked down against
  a reference written from the other page.
- 2 is question q007, struck before the question set was frozen.
- 3 is question q038. One model answered from the priority-fees page and was graded WRONG against a reference
  written from the Lighthouse page.
- 4 came from the first connection: the server's own tool list, recorded in every Arm B run, against the page
  as read on 2026-11-24.

## Result

Strict accuracy = answers graded CORRECT out of 100. Run on 2026-11-23.

| Model | No tools (A) | Phantom docs MCP (B) | Gain | Cost per question, A to B |
| --- | --- | --- | --- | --- |
| claude-haiku-5-5 | 16% | 97% | +81 points | $0.0002 to $0.0013 |
| claude-sonnet-5-5 | 37% | 99% | +62 points | $0.0046 to $0.0193 |
| claude-opus-5-5 | 54% | 99% | +45 points | $0.0109 to $0.0294 |

600 answers, all graded, no errors or retries. In no question did the no-tools arm beat the tools arm. With the
docs server connected, the smallest model came within two points of the largest at about one twentieth of the
cost per question.

Full tables, judge agreement and limits: [RESULTS.md](RESULTS.md). Per-item grades: [scores.csv](scores.csv).

## How the models used the server

Counted from [traces.jsonl](traces.jsonl): 300 Arm B answers, 485 tool calls, 7 of which returned an error.

| Model | Tool calls | Docs search | Docs filesystem | First call was search | Most calls in one answer |
| --- | --- | --- | --- | --- | --- |
| claude-haiku-5-5 | 186 | 104 | 82 | 100 of 100 | 3 |
| claude-sonnet-5-5 | 135 | 58 | 77 | 48 of 100 | 3 |
| claude-opus-5-5 | 164 | 18 | 146 | 14 of 100 | 5 |

The smallest model always searched first. The largest went straight to the filesystem tool 86 times out of 100
and rarely used search at all. Every Arm B answer used at least one tool.

## Read the limits before quoting the numbers

RESULTS.md lists them all. The ones that matter most:

- The questions were written by a Claude model from the same docs the MCP server searches, so Arm B is favored.
  The 97 to 99% is a ceiling for this question set, not a measure on real developer questions.
- Most no-tools misses were "I don't know" (79, 40 and 33 of 100): the prompt told models not to guess, and
  strict accuracy counts a refusal as not correct.
- The judges are Claude models grading Claude models. A Sonnet second judge agreed with the Opus judge on 96 of
  100 grades. No human graded any answers independently.
- q053 and q038 are flawed items, for the reasons in the table above. Scores were not changed for either. With
  both set aside, one Arm B answer was not graded CORRECT.

## How it was built and checked

- A written spec came first ([SPEC.md](SPEC.md)). Section 11 records every correction, review finding and
  decision in order, including the ones that turned out wrong.
- A Claude Code session wrote the code. A separate checker session read the files and run records from disk at
  each step and recomputed the results independently.
- Two independent reviewer agents, one for the spec and one for the code, ran before the full run. Their prompts
  and reports are in `prompts/` and `reviews/`.
- A 5-question pilot ran before the full run, and its measured costs replaced the estimates.
- Every agent is listed with its id in [AGENT-AUDIT-LOG.md](AGENT-AUDIT-LOG.md).

## What is here

| Path | What it is |
| --- | --- |
| `RESULTS.md` | Results tables, judge agreement, errors and limits, written by `report.py` |
| `scores.csv` | One row per answer: question, model, arm, grades, cost, turns, tool calls. No answer text |
| `traces.jsonl` | One row per Arm B answer: the queries and commands the model sent to Phantom's server, result sizes, turns, cost. No result text |
| `questions_public.json` | The 100 frozen questions with reference answers and a link to each source page |
| `questions.sha256` | Hash of the frozen question set the run used |
| `SPEC.md` | The design, plus section 11 |
| `fetch_docs.py` | Downloads the docs listed in Phantom's `llms.txt` |
| `make_questions.py` | Writes questions from the docs and checks every supporting quote word for word |
| `run_arms.py` | Runs the two arms; `--check` verifies each agent's tool list from its own record |
| `judge.py` | Blind grading, the second judge, and the stratified sample |
| `report.py` | Builds the results from the run records |
| `evalkit.py` | Shared helpers: one-agent runner, tool gate, budget cap, lock, resume |
| `tests/` | 105 offline tests; no network, no API key, nothing spent |
| `prompts/`, `reviews/` | The two independent review prompts and the reports they produced |
| `AGENT-AUDIT-LOG.md` | Every agent that touched this work, with its id |

## Use of Phantom's site

- The eval connected only to Phantom's documentation MCP server, the one Phantom publishes for AI coding
  assistants. Phantom's wallet MCP server was never connected.
- It made 316 sessions against that server, one at a time, and one pass over the 116 pages listed in Phantom's
  `llms.txt` at one request per second.
- Phantom's terms were read after the run, not before. What they say, and how this eval lines up with them, is
  recorded in SPEC.md sections 11.9 and 11.10.
- Phantom's downloaded pages, the supporting quotes, the raw run records (`runs/*.jsonl`) and the full
  `questions.json` are not in this repository, because they contain text copied from Phantom's pages.
  `fetch_docs.py` downloads the pages again. `report.py` needs the run records, so it cannot be rerun from this
  repository alone; `scores.csv` carries the per-item grades instead.

## Run the tests

```
python -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
python -m unittest discover -s tests
```

Four tests read local run records and skip when those are absent.

## Safety rules the code enforces

- Every eval agent is read-only: no Bash, Edit, Write or web tools. A hook denies any tool not on the agent's
  allow list, and `run_arms.py --check` confirms it from each record.
- Only Phantom's docs server is ever connected.
- The API key is read from the shell environment and never written to a file.
