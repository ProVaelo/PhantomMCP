#!/usr/bin/env python3
"""SPEC steps 6 and 7: results table, judge-versus-Eric agreement, RESULTS.md. Free: no agent, no network.

  python report.py --answers runs/pilot_answers.jsonl          # prints only
  python report.py --answers runs/answers.jsonl --write        # also writes RESULTS.md

Primary metric (Eric, 2026-11-23 6:18 PM): strict accuracy = CORRECT / all final items in the cell; PARTLY,
WRONG, REFUSED, NO_ANSWER and ungraded count as not correct. Reported beside it: half-credit score, CORRECT 1,
PARTLY 0.5, everything else 0.
NO_ANSWER (fix 2): the agent ended in an error on its try and its one retry (for example error_max_turns). It is
final, is never judged, and counts in the score with 0, so hard items an arm cannot finish are not dropped.
Arm B minus Arm A is computed per model on questions graded in both arms, with a 95% bootstrap interval over
questions (one run per item, so this is the only spread we have).
"""
import argparse
import collections
import csv
import json
import random
import statistics
import sys

from evalkit import ARMS, HERE, JUDGE_MODEL, MODELS, SECOND_JUDGE_MODEL, arm_b_invalid, item_status, now, read_jsonl
from judge import BLIND_MAP, GRADES

FROZEN = HERE / "questions.json"
FROZEN_HASH = HERE / "questions.sha256"
# Section 11.6: the 30-answer check was graded by the checker (a Claude model) and approved by Eric.
CHECKER_CSV = HERE / "checker_suggested_grades.csv"
POINTS = {"CORRECT": 1.0, "PARTLY": 0.5, "WRONG": 0.0, "REFUSED": 0.0, "NO_ANSWER": 0.0, "PENDING": 0.0}
# Eric's decision, 2026-11-23: keep both docs MCP tools and name the filesystem tool plainly.
FS_NOTE = (": takes shell-style commands (for example rg and sed) that Phantom's server runs over its own docs "
           "files, so Arm B can full-text search the docs, not only query a search index")
LIMITS = [
    "Arm B includes Phantom's docs filesystem tool (shell-style rg/sed over the docs, run on Phantom's side), so "
    "Arm B measures docs search plus full-text lookup, as Phantom ships it.",
    "The judge is a Claude model ({judge}) grading Claude models, including itself (self-preference). A second "
    "judge (" + SECOND_JUDGE_MODEL + ") re-grades 100 answers as a cross-check, and the checker (Claude Fable 5.2, "
    "a Claude model) graded 30, approved by Eric.",
    "Questions and reference answers were written by a Claude model from the same docs the MCP tool searches, so "
    "Arm B is favored.",
    "One run per item; no repeat runs, so small differences mean nothing. Intervals are over questions only.",
    "Models may have seen older Phantom docs in training (Arm A).",
    "The judge is not told the model or arm, and both arms are told not to mention tools, searches or sources, "
    "but an answer can still reveal its arm in its own words.",
    "Both arms use the same short custom system prompt; the Claude Agent SDK CLI may still add its own text.",
    "Docs were downloaded once ({fetched}); the MCP server searches Phantom's live index, which may differ.",
    "The 30-answer check was graded by the checker, a Claude model (Claude Fable 5.2), and approved by Eric; it was "
    "not graded independently by a human. The checker had seen the aggregate results first.",
    "q053 is a flawed item: its reference (250x250px minimum) comes from Phantom's Create App page, while the Edit "
    "App Info page the question names says up to 250x250px. All three Arm B answers followed the Edit App Info page "
    "and were graded PARTLY. Scores were not changed.",
    "q038 is a flawed item: Phantom's docs give two reasons a transaction found onchain can differ from the one "
    "submitted (Lighthouse assertion instructions, and priority fees that Phantom applies automatically), and the "
    "reference has only the first. One Arm B answer (claude-haiku-5-5) gave the second and was graded WRONG. Scores "
    "were not changed.",
]


def bootstrap(diffs, reps=4000, seed=5):
    if not diffs:
        return None, None
    rng = random.Random(seed)
    means = sorted(statistics.mean(rng.choices(diffs, k=len(diffs))) for _ in range(reps))
    return means[int(0.025 * reps)], means[int(0.975 * reps) - 1]


def kappa(pairs):
    if not pairs:
        return None
    labels = sorted({x for p in pairs for x in p})
    n = len(pairs)
    po = sum(1 for a, b in pairs if a == b) / n
    pe = sum((sum(1 for a, _ in pairs if a == lab) / n) * (sum(1 for _, b in pairs if b == lab) / n)
             for lab in labels)
    return None if pe == 1 else (po - pe) / (1 - pe)


def agreement(out, pairs, left, right, note):
    """Exact agreement on four grades, Cohen's kappa, CORRECT-versus-not agreement, and the disagreements."""
    exact = sum(1 for a, b in pairs if a == b) / len(pairs)
    binary = [(a == "CORRECT", b == "CORRECT") for a, b in pairs]
    bexact = sum(1 for a, b in binary if a == b) / len(binary)
    k = kappa(pairs)
    out(f"- {len(pairs)} answers graded by both ({note}).")
    out(f"- Exact agreement on four grades: {exact:.0%}; Cohen's kappa {'n/a' if k is None else f'{k:.2f}'}.")
    out(f"- Agreement on CORRECT versus not: {bexact:.0%}.")
    for (a, b), n in collections.Counter((a, b) for a, b in pairs if a != b).most_common():
        out(f"  - {left} {a}, {right} {b}: {n}")


def question_ids(first=None):
    """The frozen question ids in set order (optionally the first N, e.g. 5 for the pilot), or None if the set
    file is missing."""
    if not FROZEN.exists():
        return None
    ids = [q["id"] for q in json.loads(FROZEN.read_text(encoding="utf-8"))["items"]]
    return ids[:first] if first else ids


def build(answers_path, first=None):
    """Fix 11: every cell is built from the full cross product question set x MODELS x ARMS, not from the rows
    present. Each item is one of: graded (CORRECT/PARTLY/WRONG/REFUSED), NO_ANSWER (final, two failed attempts),
    PENDING (in retry state, or never run), or ungraded (answered, no matching Opus grade). PENDING and ungraded
    count in N and are not correct.

    Fix 12: an Opus grade counts only if its answer_session_id equals the answered record's session_id (a
    judgment without the field predates it and counts); a mismatch is STALE and the item is ungraded.
    """
    all_rows = read_jsonl(answers_path)
    status = item_status(all_rows)
    answers = {k: r for k, (st, r) in status.items() if st == "answered"}
    jpath = HERE / "runs" / answers_path.rsplit("/", 1)[-1].replace("answers", "judgments")
    latest_grade = {}
    for r in read_jsonl(jpath):
        if r.get("grade"):
            latest_grade[r["key"]] = r
    grades, stale = {}, []
    for k, j in latest_grade.items():
        a = answers.get(k)
        if a is None:
            continue
        if "answer_session_id" in j and j["answer_session_id"] != a.get("session_id"):
            stale.append(k)
        else:
            grades[k] = j
    qids = question_ids(first)
    seen = [k.split("|") for k in status if k.count("|") == 2]
    if qids is None:          # no question set on disk (offline tests): use what the rows name
        qids = sorted({q for q, _, _ in seen})
        models = [m for m in MODELS if any(m == mm for _, mm, _ in seen)]
    else:
        models = list(MODELS)
    qset = set(qids)
    outside = sorted(k for k in status if k.count("|") == 2 and k.split("|")[0] not in qset)
    cells = collections.defaultdict(list)
    for model in models:
        for arm in ARMS:
            for qid in qids:
                key = f"{qid}|{model}|{arm}"
                st, a = status.get(key, (None, None))
                stub = {"qid": qid, "model": model, "arm": arm}
                if st == "answered":
                    cells[(model, arm)].append((a, grades.get(key)))
                elif st == "no_answer":
                    cells[(model, arm)].append((dict(a, **stub), {"grade": "NO_ANSWER"}))
                else:                    # "retry" or never run
                    cells[(model, arm)].append((dict(a or {}, **stub), {"grade": "PENDING"}))
    return {"answers": answers, "grades": grades, "stale": stale, "all_rows": all_rows, "cells": cells,
            "jpath": jpath, "status": status, "models": models, "qids": qids, "outside": outside}


def incomplete_lines(cells, models):
    """One WARNING line per cell that has PENDING or ungraded items; empty if every item is final and graded."""
    lines = []
    for model in models:
        for arm in ARMS:
            g = [j["grade"] if j else "UNGRADED" for _, j in cells.get((model, arm), [])]
            pend, ung = g.count("PENDING"), g.count("UNGRADED")
            if pend or ung:
                lines.append(f"{model} {arm}: {pend} pending, {ung} ungraded")
    return lines


def render(answers_path, first=None):
    return render_full(answers_path, first)[0]


def render_full(answers_path, first=None):
    """Return (text, incomplete). incomplete is True if any item is PENDING or ungraded (fix 11)."""
    b = build(answers_path, first)
    answers, grades, all_rows, cells, jpath, status = (b["answers"], b["grades"], b["all_rows"], b["cells"],
                                                       b["jpath"], b["status"])
    models = b["models"]
    if not status:
        sys.exit(f"no answers in {answers_path}")
    warn = incomplete_lines(cells, models)
    warning = ("WARNING: incomplete results; PENDING and ungraded items count in N as not correct. "
               + "; ".join(warn) + "." if warn else None)
    lines = []
    out = lines.append
    qset = json.loads(FROZEN.read_text(encoding="utf-8")) if FROZEN.exists() else {}
    set_hash = FROZEN_HASH.read_text(encoding="ascii").split()[0] if FROZEN_HASH.exists() else "unknown"
    manifest = HERE / "corpus" / "MANIFEST.json"
    fetched = json.loads(manifest.read_text(encoding="utf-8")).get("finished", "unknown") if manifest.exists() \
        else "unknown"
    starts = [r.get("started") for r in all_rows if r.get("started")]
    ends = [r.get("finished") for r in all_rows if r.get("finished")]
    spent_answers = sum(r.get("cost_usd") or 0 for r in all_rows)
    spent_judge = sum(r.get("cost_usd") or 0 for r in read_jsonl(jpath))
    out("# Phantom docs MCP eval: results\n")
    out(f"Generated {now()} by report.py from {answers_path} and {jpath.relative_to(HERE)}.\n")
    out(f"- Question set: {qset.get('count', '?')} questions, questions.json sha256 `{set_hash}`"
        + (f"; this report covers the first {first}" if first else "")
        + ("" if FROZEN.exists() else "; questions.json not found, cells built from the rows present"))
    if b["outside"]:
        out(f"- {len(b['outside'])} answer rows are outside the reported question set and are ignored.")
    out(f"- Answer runs: {min(starts) if starts else '?'} to {max(ends) if ends else '?'}")
    out(f"- Arm A: no tools. Arm B: Phantom docs MCP server (https://docs.phantom.com/mcp) tools only.")
    # fix 15: only valid Arm B records say which tools Arm B had
    b_tools = sorted({t for r in all_rows if r.get("arm") == "B" and arm_b_invalid(r) is None
                      for t in ((r.get("init") or {}).get("tools") or [])})
    for t in b_tools:
        note = FS_NOTE if "filesystem" in t else ""
        out(f"  - Arm B tool `{t}`{note}")
    graded = sum(1 for k in answers if k in grades)
    out(f"- Judge: {JUDGE_MODEL}, blind to model and arm. Graded {graded} of {len(answers)} final answers.")
    out(f"- Spent: answers ${spent_answers:.2f} (all attempts), judge ${spent_judge:.2f}\n")
    spend_by_key = collections.defaultdict(float)
    for r in all_rows:
        spend_by_key[r.get("key")] += r.get("cost_usd") or 0.0
    out("## Accuracy and cost per model per arm\n")
    out("Strict accuracy (primary, Eric 2026-11-23 6:18 PM) = CORRECT / N, where N is every question in the set "
        "for that model and arm (fix 11); PARTLY, WRONG, REFUSED, NO_ANSWER, ungraded and PENDING all count as not "
        "correct. Half-credit = (CORRECT + 0.5 x PARTLY) / N. Spend counts every attempt, retries included.\n")
    if warning:
        out(warning + "\n")
    out("| Model | Arm | Strict | Half-credit | N | Correct | Partly | Wrong | Refused | No answer | Ungraded | "
        "Pending | Mean $/item | $ per correct | Mean words | Mean tool calls | Arm B 0-tool answers | Mean s |")
    out("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | "
        "--- |")
    for model in models:
        for arm in ARMS:
            rows = cells.get((model, arm), [])
            if not rows:
                continue
            n = len(rows)
            g = [j["grade"] if j else "UNGRADED" for _, j in rows]
            c = collections.Counter(g)
            strict = c["CORRECT"] / n
            half = sum(POINTS.get(x, 0.0) for x in g) / n
            spend = sum(spend_by_key[f"{a['qid']}|{model}|{arm}"] for a, _ in rows)
            per_correct = f"{spend / c['CORRECT']:.4f}" if c["CORRECT"] else "n/a"
            answered = [a for a, j in rows if not (j and j.get("grade") in ("NO_ANSWER", "PENDING"))]
            words = statistics.mean(len((a.get("answer") or "").split()) for a in answered) if answered else 0
            tools = statistics.mean(len(a.get("tool_calls", [])) for a in answered) if answered else 0
            zero = sum(1 for a in answered if not a.get("tool_calls")) if arm == "B" else None
            secs = statistics.mean((a.get("duration_ms") or 0) / 1000 for a in answered) if answered else 0
            out(f"| {model} | {arm} | {strict:.3f} | {half:.3f} | {n} | {c['CORRECT']} | {c['PARTLY']} | "
                f"{c['WRONG']} | {c['REFUSED']} | {c['NO_ANSWER']} | {c['UNGRADED']} | {c['PENDING']} | "
                f"{spend / n:.4f} | "
                f"{per_correct} | {words:.0f} | {tools:.1f} | {'-' if zero is None else f'{zero}/{len(answered)}'} | "
                f"{secs:.1f} |")
    out("\n## Arm B minus Arm A, per model (paired questions)\n")
    out("Paired only on questions final in both arms: graded, or NO_ANSWER. Questions PENDING or ungraded in "
        "either arm are left out and counted. Interval: 95% bootstrap over questions.\n")
    if warning:
        out(warning + "\n")
    out("| Model | Paired | Left out | Strict A | Strict B | Strict B - A | 95% interval | "
        "B better / A better / tie | Half-credit A | Half-credit B | Half-credit B - A | 95% interval | "
        "No answer A | No answer B | Extra $ per question |")
    out("| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |")
    final = lambda j: bool(j) and j["grade"] != "PENDING"   # noqa: E731
    for model in models:
        a_by_q = {a["qid"]: (a, j) for a, j in cells.get((model, "A"), []) if final(j)}
        b_by_q = {a["qid"]: (a, j) for a, j in cells.get((model, "B"), []) if final(j)}
        both = sorted(set(a_by_q) & set(b_by_q))
        left_out = len(b["qids"]) - len(both)
        if not both:
            out(f"| {model} | 0 | {left_out} | - | - | - | - | - | - | - | - | - | - | - | - |")
            continue
        ga = [a_by_q[q][1]["grade"] for q in both]
        gb = [b_by_q[q][1]["grade"] for q in both]
        sa = [1.0 if x == "CORRECT" else 0.0 for x in ga]
        sb = [1.0 if x == "CORRECT" else 0.0 for x in gb]
        diffs = [y - x for x, y in zip(sa, sb)]
        lo, hi = bootstrap(diffs)
        ha, hb = [POINTS[x] for x in ga], [POINTS[x] for x in gb]
        hdiffs = [y - x for x, y in zip(ha, hb)]
        hlo, hhi = bootstrap(hdiffs)
        wins = sum(1 for d in diffs if d > 0)
        losses = sum(1 for d in diffs if d < 0)
        extra = statistics.mean(spend_by_key[f"{q}|{model}|B"] - spend_by_key[f"{q}|{model}|A"] for q in both)
        out(f"| {model} | {len(both)} | {left_out} | {statistics.mean(sa):.3f} | {statistics.mean(sb):.3f} | "
            f"{statistics.mean(diffs):+.3f} | {lo:+.3f} to {hi:+.3f} | {wins} / {losses} / "
            f"{len(both) - wins - losses} | {statistics.mean(ha):.3f} | {statistics.mean(hb):.3f} | "
            f"{statistics.mean(hdiffs):+.3f} | {hlo:+.3f} to {hhi:+.3f} | {ga.count('NO_ANSWER')} | "
            f"{gb.count('NO_ANSWER')} | {extra:+.4f} |")
    out("\n## Judge agreement\n")
    out(f"The Opus judge ({JUDGE_MODEL}) is the judge of record for every table above. Agreement is shown "
        "beside it, with the checker's grades (approved by Eric) and with a second judge.\n")
    if b["stale"]:
        out(f"STALE: {len(b['stale'])} Opus judgments graded an earlier answer than the current one (answer "
            f"session id differs); those items count as ungraded: {', '.join(sorted(b['stale'])[:10])}\n")
    out("### Opus judge versus the checker (Claude Fable 5.2), grades approved by Eric\n")
    out("The checker is a Claude model. No independent human grading was done.\n")
    if CHECKER_CSV.exists() and BLIND_MAP.exists():
        mapping = json.loads(BLIND_MAP.read_text(encoding="utf-8"))
        pairs, missing = [], 0
        with CHECKER_CSV.open(newline="", encoding="utf-8") as fh:
            for row in csv.DictReader(fh):
                checker = row["checker_grade"].strip().upper()
                judged = grades.get(mapping.get(row["blind_id"], ""))
                if checker in GRADES and judged:
                    pairs.append((checker, judged["grade"]))
                else:
                    missing += 1
        if pairs:
            agreement(out, pairs, "Checker", "Opus", f"{missing} rows unusable")
        else:
            out(f"- {CHECKER_CSV.name} has no usable grades yet.")
    else:
        out(f"- Not done yet ({CHECKER_CSV.name} or {BLIND_MAP.name} is missing).")
    out(f"\n### Opus judge versus {SECOND_JUDGE_MODEL} (second judge, same blind prompt)\n")
    spath = HERE / "runs" / answers_path.rsplit("/", 1)[-1].replace("answers", "judgments_sonnet")
    second = {r["key"]: r for r in read_jsonl(spath) if r.get("grade")}
    spairs = [(grades[k]["grade"], second[k]["grade"]) for k in sorted(second) if k in grades and k in answers]
    if spairs:
        agreement(out, spairs, "Opus", "Sonnet", f"{len(second)} graded by Sonnet")
    else:
        out(f"- Not done yet (judge.py --answers {answers_path} --second-judge).")
    errors = [r for r in all_rows if r.get("error")]
    counts = collections.Counter(st for st, _ in status.values())
    never = sum(1 for (_, _), rows in cells.items() for a, j in rows if j and j["grade"] == "PENDING"
                and status.get(f"{a['qid']}|{a['model']}|{a['arm']}") is None)
    out("\n## Errors and retries\n")
    out(f"- {len(errors)} answer attempts ended in an error. Each item gets one try and at most one retry.")
    out(f"- Items: {counts['answered']} answered, {counts['no_answer']} final NO_ANSWER (scored 0), "
        f"{counts['retry']} waiting for their retry and {never} never run (both PENDING, counted as not "
        f"correct).")
    ungraded = [k for k in answers if k not in grades]
    out(f"- Answered but not graded (judge failed or not run yet): {len(ungraded)}.")
    reasons = collections.Counter((r.get("error") or "")[:60] for st, r in status.values() if st == "no_answer")
    for why, n in reasons.most_common():
        out(f"  - NO_ANSWER, last error {why!r}: {n}")
    out("\n## Limits\n")
    for lim in LIMITS:
        out(f"- {lim.format(judge=JUDGE_MODEL, fetched=fetched)}")
    out("\nThe downloaded Phantom docs are not published with these results; only questions, scores and links are.")
    return "\n".join(lines) + "\n", bool(warning or b["stale"])


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--answers", required=True)
    ap.add_argument("--write", action="store_true", help="also write RESULTS.md")
    ap.add_argument("--allow-incomplete", action="store_true",
                    help="with --write: write RESULTS.md even with PENDING or ungraded items (the WARNING goes in)")
    ap.add_argument("--first", type=int, help="report only the first N questions of the set (pilot: 5)")
    args = ap.parse_args()
    text, incomplete = render_full(args.answers, args.first)
    print(text)
    if args.write:
        if incomplete and not args.allow_incomplete:
            sys.exit("NOT WRITTEN: results are incomplete (see WARNING). Finish or retry the pending items, or "
                     "pass --allow-incomplete to write RESULTS.md with the warning in it.")
        (HERE / "RESULTS.md").write_text(text, encoding="ascii", errors="replace")
        print("wrote RESULTS.md" + (" (INCOMPLETE, warning included)" if incomplete else ""))


if __name__ == "__main__":
    main()
