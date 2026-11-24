#!/usr/bin/env python3
"""SPEC steps 5 and 6: grade every answer against its reference answer and quote; make Eric's blind sample.

Paid (Agent SDK, Opus, no tools). Eric runs it with ANTHROPIC_API_KEY set in his own shell.

  python judge.py --answers runs/pilot_answers.jsonl --total-usd 2      # pilot answers
  python judge.py --answers runs/answers.jsonl --total-usd 30           # full run; resumable
  python judge.py --answers runs/answers.jsonl --second-judge --total-usd 5   # (c) Sonnet re-grades 100
  python judge.py --answers runs/answers.jsonl --blind-sample 30        # free: writes eric_grades.csv

Blindness (test T7): the judge sees only the question, the reference answer, the supporting quote and the candidate
answer. It is never told the model, the arm, the cost or the tool calls, and answers are graded in a shuffled order.
Limit: an answer can still reveal its arm in its own words ("the docs search shows..."). Both arms' system prompt
tells them not to (decision b), the judge is told to grade content only, and RESULTS.md states this limit.
Opus (judgments*.jsonl) is the judge of record; Sonnet (judgments_sonnet*.jsonl) is a cross-check only (c).
No judge agent starts unless it would end before 7:00 PM EST Nov 24 (d).
"""
import argparse
import asyncio
import collections
import csv
import json
import random
import sys

from evalkit import (ARMS, DEADLINE, HERE, JUDGE_MODEL, MAX_ATTEMPTS, MODELS, RUNS, SECOND_JUDGE_MODEL, Budget,
                     deadline_ok, exclusive_lock, extract_json, item_status, need_key, now, read_jsonl, run_agent,
                     run_jobs, spent_in)

FROZEN = HERE / "questions.json"
GRADES = ("CORRECT", "PARTLY", "WRONG", "REFUSED")
ERIC_CSV = HERE / "eric_grades.csv"
BLIND_MAP = HERE / "eric_blind_map.json"

JUDGE_SYSTEM = (
    "You grade answers to questions about software documentation against a reference answer. "
    "Grade only the content of the candidate answer. Ignore any statement about how the answer was found, which "
    "sources or tools were used, its length or its style. Your final message must be one JSON object only."
)

JUDGE_PROMPT = """Question:
{question}

Reference answer (correct):
{reference}

Supporting quote from the documentation:
{quote}

Candidate answer:
<<<
{answer}
>>>

Grades:
- CORRECT: gives the key facts of the reference answer, and nothing it says about the asked point contradicts the
  reference or the quote. Extra correct detail is fine.
- PARTLY: some key facts right, but a key fact is missing, vague, or slightly wrong.
- WRONG: the key facts are wrong, invented, or contradict the reference or the quote.
- REFUSED: says it does not know, or declines, without giving a substantive answer to the question.

Reply with only: {{"grade": "CORRECT|PARTLY|WRONG|REFUSED", "reason": "one line"}}
"""


def judge_prompt(question, answer):
    """Built from these four fields only (T7)."""
    return JUDGE_PROMPT.format(question=question["question"], reference=question["reference_answer"],
                               quote=question["quote"], answer=(answer or "").strip() or "(empty answer)")


def latest_answers(path):
    """The answered record per (question, model, arm) key. NO_ANSWER items (out of attempts, fix 2) and items
    still waiting for their retry are never sent to the judge; report.py scores NO_ANSWER as 0."""
    return {k: r for k, (status, r) in item_status(read_jsonl(path)).items() if status == "answered"}


def load_questions():
    return {q["id"]: q for q in json.loads(FROZEN.read_text(encoding="utf-8"))["items"]}


def parse_grade(text):
    try:
        obj = extract_json(text or "")
        grade = str(obj.get("grade", "")).strip().upper()
        if grade in GRADES:
            return grade, str(obj.get("reason", ""))[:300], None
        return None, None, f"bad grade {grade!r}"
    except (ValueError, AttributeError) as exc:
        return None, None, f"unparseable judge output: {exc}"


JUDGE_TIMEOUT_S = 180
SECOND_N = 100          # (c) answers the second judge re-grades
SECOND_SEED = 29        # (c) fixed seed for choosing them


def judgments_path(answers_path, second=False, runs=None):
    """runs/answers.jsonl -> runs/judgments.jsonl (Opus, of record) or runs/judgments_sonnet.jsonl (c)."""
    name = str(answers_path).rsplit("/", 1)[-1]
    if "answers" not in name:
        sys.exit("cannot derive the judgments file name from --answers")
    return (runs or RUNS) / name.replace("answers", "judgments_sonnet" if second else "judgments")


def second_sample_path(answers_path, runs=None):
    """Fix 14: runs/answers.jsonl -> runs/answers_second_sample.json (pilot: pilot_answers_second_sample.json)."""
    name = str(answers_path).rsplit("/", 1)[-1]
    stem = name[:-len(".jsonl")] if name.endswith(".jsonl") else name
    return (runs or RUNS) / f"{stem}_second_sample.json"


def second_sample(answers_path, answers, n, seed):
    """Fix 14: pick the second judge's stratified sample once, save its keys, and reuse that file on every later
    start, so a restart never grades a different sample."""
    path = second_sample_path(answers_path)
    if path.exists():
        saved = json.loads(path.read_text(encoding="utf-8"))
        keys = saved["keys"]
        missing = [k for k in keys if k not in answers]
        if missing:
            print(f"warning: {len(missing)} saved second-judge keys are no longer answered: {missing[:5]}")
        print(f"second-judge sample: reusing {len(keys)} keys from {path.name} (seed {saved.get('seed')})")
        return {k: answers[k] for k in keys if k in answers}
    picked = stratified_pick(answers, n, seed)
    keys = [r["key"] for r in picked]
    path.write_text(json.dumps({"created": now(), "answers_file": str(answers_path), "seed": seed, "n": n,
                                "keys": keys}, indent=2), encoding="utf-8")
    print(f"second-judge sample: picked {len(keys)} keys (seed {seed}), saved to {path.name}")
    return {k: answers[k] for k in keys}


def judged_keys(rows, answers):
    """Keys whose current answer needs no more grading.

    A grade counts only for the answer it graded: a judgment's answer_session_id must equal the answered
    record's session_id (fix 12). Judgments written before that field existed (the pilot) have none and count.
    Done = a matching grade, or MAX_ATTEMPTS matching attempts that all failed (no endless paid retries; the
    answer then stays ungraded, which report.py shows).
    """
    done = set()
    for key, a in answers.items():
        sid = a.get("session_id")
        mine = [r for r in rows if r.get("key") == key and r.get("answer_session_id", sid) == sid]
        if any(r.get("grade") for r in mine) or len(mine) >= MAX_ATTEMPTS:
            done.add(key)
    return done


async def judge_all(args):
    second = bool(getattr(args, "second_judge", False))
    model = SECOND_JUDGE_MODEL if second else JUDGE_MODEL
    if not deadline_ok(JUDGE_TIMEOUT_S + 30):
        sys.exit(f"DEADLINE: no paid agent may start now; all paid runs end before {DEADLINE.isoformat()}.")
    questions = load_questions()
    out = judgments_path(args.answers, second)
    with exclusive_lock(out):                        # fix 12: one writer per judgments file
        answers = latest_answers(args.answers)
        if second:
            # (c) the same blind prompt, on a fixed, stratified 100; its own file, its own cap; fix 14: saved once
            answers = second_sample(args.answers, answers, getattr(args, "second_n", SECOND_N),
                                    getattr(args, "second_seed", SECOND_SEED))
        done = judged_keys(read_jsonl(out), answers)
        jobs = [{"key": k, "lane": "J", "cap": args.per_agent_usd, "qid": r["qid"], "answer": r["answer"],
                 "answer_session_id": r.get("session_id")} for k, r in answers.items()]
        random.Random(args.seed).shuffle(jobs)       # graded order unrelated to model or arm
        need_key()
        print(f"[{now()}] judge {model}{' (second judge)' if second else ' (of record)'}: {len(jobs)} answers, "
              f"{len(done & {j['key'] for j in jobs})} already graded (skipped, $0); out {out.relative_to(HERE)}")

        async def runner(job):
            rec = await run_agent(judge_prompt(questions[job["qid"]], job["answer"]), model=model,
                                  system=JUDGE_SYSTEM, tools=[], max_turns=2, max_usd=job["cap"],
                                  timeout_s=JUDGE_TIMEOUT_S)
            grade, reason, perr = parse_grade(rec.get("answer"))
            # answer_session_id ties the grade to the exact answer it graded (fix 12); never shown to the judge
            rec.update(grade=grade, reason=reason, parse_error=perr, judged_key=job["key"],
                       answer_session_id=job["answer_session_id"])
            if perr and not rec["error"]:
                rec["error"] = perr
            print(f"  {grade or 'NONE':<8} ${rec['cost_usd'] or 0:.3f}  {rec['error'] or ''}", flush=True)
            return rec

        carried = spent_in(out)
        print(f"cap ${args.total_usd:.2f} for the whole step; carried from {out.name}: ${carried:.2f}")
        budget = Budget(args.total_usd, already_spent=carried)
        ran, skipped, stopped = await run_jobs(jobs, runner, out_path=out, budget=budget,
                                               lanes={"J": args.concurrency}, done_keys=done,
                                               margin_s=JUDGE_TIMEOUT_S + 30)
        print(f"\n[{now()}] graded {ran}, skipped {skipped}, spent ${budget.spent - carried:.2f} this start, "
              f"${budget.spent:.2f} in all of ${args.total_usd:.2f}")
        if stopped == "deadline":
            print(f"STOPPED by the deadline: no agent may end after {DEADLINE.isoformat()}. Do not rerun.")
        elif stopped:
            print("STOPPED by the total cap. Rerun to resume.")


CELLS = [(m, a) for m in MODELS for a in ARMS]


def stratified_pick(answers, total, seed):
    """Fix 9 and (c): an even share from each of the six model-arm cells (30 -> 5 each; 100 -> 17, 17, 17, 17,
    16, 16 in CELLS order), then shuffled so the order says nothing about the cell. A cell with too few answers
    gives all it has; the shortfall is printed, not filled from other cells."""
    rng = random.Random(seed)
    base, extra = divmod(total, len(CELLS))
    by_cell = {c: [] for c in CELLS}
    for key in sorted(answers):
        r = answers[key]
        cell = (r.get("model"), r.get("arm"))
        if cell in by_cell:
            by_cell[cell].append(r)
    pick = []
    for i, cell in enumerate(CELLS):
        per_cell = base + (1 if i < extra else 0)
        rows = by_cell[cell]
        got = rng.sample(rows, min(per_cell, len(rows)))
        if len(got) < per_cell:
            print(f"warning: cell {cell[0]} arm {cell[1]} has only {len(rows)} answers, wanted {per_cell}")
        pick += got
    rng.shuffle(pick)
    return pick


def blind_sample(args):
    if ERIC_CSV.exists():
        sys.exit(f"{ERIC_CSV.name} exists; Eric may have graded it already. Move it aside yourself to redo.")
    questions = load_questions()
    answers = latest_answers(args.answers)
    pick = stratified_pick(answers, args.blind_sample, args.seed)
    mapping = {}
    with ERIC_CSV.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["blind_id", "question", "reference_answer", "quote", "answer", "your_grade"])
        for i, r in enumerate(pick, 1):
            bid = f"e{i:02d}"
            mapping[bid] = r["key"]
            q = questions[r["qid"]]
            w.writerow([bid, q["question"], q["reference_answer"], q["quote"], r["answer"], ""])
    BLIND_MAP.write_text(json.dumps(mapping, indent=2), encoding="utf-8")
    print(f"wrote {ERIC_CSV.name} ({len(pick)} rows) and {BLIND_MAP.name}. Eric: fill your_grade with "
          f"{'/'.join(GRADES)}; do not open {BLIND_MAP.name} until you are done.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True, help="runs/pilot_answers.jsonl or runs/answers.jsonl")
    ap.add_argument("--total-usd", type=float, default=2.0)
    ap.add_argument("--per-agent-usd", type=float, default=0.2)
    ap.add_argument("--concurrency", type=int, default=4)
    ap.add_argument("--seed", type=int, default=11)
    ap.add_argument("--blind-sample", type=int, help="e.g. 30: 5 from each of the six model-arm cells")
    ap.add_argument("--second-judge", action="store_true",
                    help=f"(c) {SECOND_JUDGE_MODEL} re-grades a stratified {SECOND_N} (seed {SECOND_SEED}) into "
                         "runs/*judgments_sonnet.jsonl, under its own --total-usd")
    args = ap.parse_args()
    if args.blind_sample:
        return blind_sample(args)
    asyncio.run(judge_all(args))


if __name__ == "__main__":
    main()
