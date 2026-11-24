# Phantom docs MCP eval

How much does Phantom's public docs MCP server (`https://docs.phantom.com/mcp`) improve Claude's answers to
questions about Phantom's developer docs, by model and by cost?

Each of 100 questions was answered six times: three models, each with no tools (Arm A) and with only Phantom's
docs MCP server (Arm B). An Opus judge graded every answer without being told the model or the arm.

## Result

Strict accuracy = answers graded CORRECT out of 100. Run on 2026-11-23.

| Model | No tools (A) | Phantom docs MCP (B) | Gain | Cost per question, A to B |
| --- | --- | --- | --- | --- |
| claude-haiku-5-5 | 16% | 97% | +81 points | $0.0002 to $0.0013 |
| claude-sonnet-5-5 | 37% | 99% | +62 points | $0.0046 to $0.0193 |
| claude-opus-5-5 | 54% | 99% | +45 points | $0.0109 to $0.0294 |

600 answers, all graded, no errors or retries. In no question did the no-tools arm beat the tools arm.
Full tables, judge agreement and limits: [RESULTS.md](RESULTS.md). Per-item grades: [scores.csv](scores.csv).

## Read the limits before quoting the numbers

RESULTS.md lists them all. The ones that matter most:

- The questions were written by a Claude model from the same docs the MCP server searches, so Arm B is favored.
  The 97 to 99% is a ceiling for this question set, not a measure on real developer questions.
- Most no-tools misses were "I don't know" (79, 40 and 33 of 100): the prompt told models not to guess, and
  strict accuracy counts a refusal as not correct.
- The judges are Claude models grading Claude models. A Sonnet second judge agreed with the Opus judge on 96 of
  100 grades. No human graded any answers independently.
- Two of the 100 questions are flawed because Phantom's own docs disagree with themselves:
  - q053: the Create App page says the app icon is "250x250px minimum"; the Edit App Info page says "up to
    250x250px". All three Arm B answers followed the page the question names and were graded PARTLY.
  - q038: the docs give two reasons a transaction found onchain can differ from the one submitted (Lighthouse
    assertions, and priority fees Phantom applies automatically). The reference has only the first. One Arm B
    answer gave the second and was graded WRONG.
  Scores were not changed for either. RESULTS.md records q053; q038 was confirmed after it was written.

## What is here

| Path | What it is |
| --- | --- |
| `RESULTS.md` | Results tables, judge agreement, errors and limits, written by `report.py` |
| `scores.csv` | One row per answer: question, model, arm, grades, cost, turns, tool calls. No answer text |
| `questions_public.json` | The 100 frozen questions with reference answers and a link to each source page |
| `questions.sha256` | Hash of the frozen question set the run used |
| `SPEC.md` | The design, plus section 11: every correction, review finding and decision, in order |
| `fetch_docs.py` | Downloads the docs listed in Phantom's `llms.txt` |
| `make_questions.py` | Writes questions from the docs and checks every supporting quote word for word |
| `run_arms.py` | Runs the two arms; `--check` verifies each agent's tool list from its own record |
| `judge.py` | Blind grading, the second judge, and the stratified sample |
| `report.py` | Builds the results from the run records |
| `evalkit.py` | Shared helpers: one-agent runner, tool gate, budget cap, lock, resume |
| `tests/` | 105 offline tests; no network, no API key, nothing spent |
| `prompts/`, `reviews/` | The two independent review prompts and the reports they produced |
| `AGENT-AUDIT-LOG.md` | Every agent that touched this work, with its id |

## What is not here, on purpose

- Phantom's downloaded docs (`corpus/`, `llms.txt`). They are Phantom's pages; `fetch_docs.py` downloads them again.
- The raw run records (`runs/*.jsonl`) and the full `questions.json`. Both contain text copied from Phantom's
  pages (supporting quotes and tool results). `report.py` needs the run records, so it cannot be rerun from this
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
- Only Phantom's docs server is ever connected. Phantom's wallet MCP server is never used.
- The API key is read from the shell environment and never written to a file.
