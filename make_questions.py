#!/usr/bin/env python3
"""SPEC steps 2 and 3: write questions from corpus/, check every quote word for word, then freeze the set.

Paid (Agent SDK, Opus). Eric runs it with ANTHROPIC_API_KEY set in his own shell.

  python make_questions.py --dry-run            # free: prints the batch plan and one prompt, starts nothing
  python make_questions.py --total-usd 15       # paid: writes questions_draft.json and questions_rejected.json
  python make_questions.py --sample 25          # free: prints a random sample for Eric to read
  python make_questions.py --recollect          # free: re-parse every logged batch answer, rewrite the draft
  python make_questions.py --freeze --strike q007,q031   # free: writes questions.json and questions.sha256

Each writer agent may only Read, Glob and Grep inside corpus/ (enforced by the evalkit gate). It is given a fixed
list of files and writes about one question per file. The script then checks mechanically that every source file
is one it was given, exists, and contains the quote word for word (after collapsing whitespace). Items that fail
are dropped and listed in questions_rejected.json. Deprecated pages (corpus_deprecated/) are never shown.
"""
import argparse
import asyncio
import json
import random
import sys

from evalkit import (CORPUS, DEADLINE, HERE, RUNS, Budget, append_jsonl, deadline_ok, exclusive_lock, extract_json,
                     need_key, now, read_jsonl, run_agent, sha256_bytes, spent_in, squash)

WRITER_MODEL = "claude-opus-5-5"
DRAFT = HERE / "questions_draft.json"
REJECTED = HERE / "questions_rejected.json"
FROZEN = HERE / "questions.json"
FROZEN_HASH = HERE / "questions.sha256"
LOG = RUNS / "make_questions.jsonl"
MIN_BYTES = 400                 # pages smaller than this rarely hold a non-trivial fact
QUOTE_MIN, QUOTE_MAX = 20, 400

WRITER_SYSTEM = (
    "You write evaluation questions from documentation files. You can only read files in your working folder. "
    "Your final message must be a single JSON array and nothing else."
)

WRITER_PROMPT = """Read each file listed below (paths are relative to your working folder) and write {n} questions
in total, about one per file, that test knowledge of Phantom's developer documentation.

Files:
{files}

Each question must:
- be answerable from its source file alone, with one specific answer: an exact name, parameter, value, method,
  error, limit, URL path or short ordered set of steps. No opinion, no "what is Phantom".
- stand alone: never say "this page", "the docs above" or similar. A developer should be able to ask it cold.
- not be answerable by common sense or generic crypto knowledge alone.
- not copy the quote into the question.

For each question give:
- "source_file": the file path exactly as listed above
- "question": the question
- "reference_answer": the correct answer in at most 60 words
- "quote": one or two consecutive sentences or code lines copied EXACTLY from the source file (same words, same
  punctuation, same case; Markdown symbols included) that support the answer. Between {qmin} and {qmax} characters.
- "kind": one of "api-name", "parameter", "value", "steps", "error", "concept-specific"

If a file holds nothing that meets these rules, skip it. Reply with only the JSON array:
[{{"source_file": "...", "question": "...", "reference_answer": "...", "quote": "...", "kind": "..."}}]
"""


def live_pages():
    manifest = json.loads((CORPUS / "MANIFEST.json").read_text(encoding="utf-8"))
    pages = [p for p in manifest["pages"] if not p["deprecated"] and p["bytes"] >= MIN_BYTES]
    return sorted(pages, key=lambda p: (p["section"], p["file"]))


def plan_batches(pages, target, batch_size):
    """Spread `target` questions across pages: every page once, round robin across sections, then the largest
    pages again until the target is met. Returns [{"batch": id, "files": [...], "n": count}]."""
    by_section = {}
    for p in pages:
        by_section.setdefault(p["section"], []).append(p)
    order = []
    while any(by_section.values()):
        for sec in list(by_section):
            if by_section[sec]:
                order.append(by_section[sec].pop(0))
    picks = order[:target]
    extra = sorted(pages, key=lambda p: -p["bytes"])
    i = 0
    while len(picks) < target and extra:
        picks.append(extra[i % len(extra)])
        i += 1
    batches = []
    for b in range(0, len(picks), batch_size):
        chunk = picks[b:b + batch_size]
        files = list(dict.fromkeys(p["file"] for p in chunk))
        batches.append({"batch": f"b{len(batches) + 1:02d}", "files": files, "n": len(chunk)})
    return batches


def validate(items, allowed_files, corpus=None):
    """Return (kept, rejected). Mechanical checks only; T2 plants a made-up quote here."""
    corpus = CORPUS if corpus is None else corpus
    kept, rejected, cache = [], [], {}
    for item in items if isinstance(items, list) else []:
        why = None
        if not isinstance(item, dict):
            rejected.append({"item": item, "why": "not an object"})
            continue
        src = str(item.get("source_file", ""))
        quote = squash(str(item.get("quote", "")))
        q = squash(str(item.get("question", "")))
        ref = squash(str(item.get("reference_answer", "")))
        if not q or not ref:
            why = "empty question or reference answer"
        elif src not in allowed_files:
            why = f"source_file not in this batch: {src}"
        elif not (corpus / src).is_file():
            why = f"source_file missing: {src}"
        elif not (QUOTE_MIN <= len(quote) <= QUOTE_MAX):
            why = f"quote length {len(quote)} outside {QUOTE_MIN}-{QUOTE_MAX}"
        else:
            if src not in cache:
                cache[src] = squash((corpus / src).read_text(encoding="utf-8", errors="replace"))
            if quote not in cache[src]:
                why = "quote not found word for word in source_file"
            elif quote.lower() in q.lower():
                why = "question contains the quote"
        if why:
            rejected.append({"item": item, "why": why})
        else:
            kept.append({"question": q, "reference_answer": ref, "source_file": src, "quote": quote,
                         "kind": str(item.get("kind", ""))})
    return kept, rejected


def dedupe(items):
    seen, out, dropped = set(), [], []
    for it in items:
        key = squash(it["question"].lower())
        if key in seen:
            dropped.append({"item": it, "why": "duplicate question"})
        else:
            seen.add(key)
            out.append(it)
    return out, dropped


def writer_prompt(batch):
    return WRITER_PROMPT.format(n=batch["n"], files="\n".join(f"- {f}" for f in batch["files"]),
                                qmin=QUOTE_MIN, qmax=QUOTE_MAX)


async def write_all(args):
    pages = live_pages()
    batches = plan_batches(pages, args.target, args.batch_size)
    print(f"{len(pages)} live pages >= {MIN_BYTES} bytes, {len(batches)} batches, target {args.target} questions")
    if args.dry_run:
        for b in batches:
            print(f"  {b['batch']}: {b['n']} questions from {len(b['files'])} files")
        print("\n--- prompt for", batches[0]["batch"], "---\n" + writer_prompt(batches[0]))
        return
    with exclusive_lock(LOG):         # fix 12: one writer per output file, held for the whole run
        need_key()
        # re-parsed with the current extract_json, so a batch lost to the old parser (b07) is not paid for again
        done = {r["batch"]: r for r in logged_batches(read_jsonl(LOG)) if r["items"] is not None}
        carried = spent_in(LOG)
        budget = Budget(args.total_usd, already_spent=carried)
        pending = [b for b in batches if b["batch"] not in done]
        print(f"{len(done)} batches already done (skipped, $0), {len(pending)} to run, total cap ${args.total_usd:.2f} "
              f"for the whole step; carried from {LOG.name}: ${carried:.2f}")
        for b in pending:
            if not deadline_ok(900 + 30):
                print(f"STOP: deadline: no writer may end after {DEADLINE.isoformat()}; {b['batch']} and later not run")
                break
            if not budget.can_start(args.per_batch_usd):
                print(f"STOP: total cap ${args.total_usd:.2f} reached (spent ${budget.spent:.2f}); "
                      f"{b['batch']} and later not run")
                break
            rec = await run_agent(writer_prompt(b), model=WRITER_MODEL, system=WRITER_SYSTEM,
                                  tools=["Read", "Glob", "Grep"], allow_names=("Read", "Glob", "Grep"),
                                  path_root=CORPUS, cwd=CORPUS, max_turns=40, max_usd=args.per_batch_usd,
                                  timeout_s=900)
            budget.add(rec["cost_usd"])
            try:
                items = extract_json(rec["answer"] or "")
            except ValueError as exc:
                items, rec["parse_error"] = None, str(exc)
            rec.update(batch=b["batch"], files=b["files"], items=items)
            append_jsonl(LOG, rec)
            n = len(items) if isinstance(items, list) else 0
            denied = sum(1 for g in rec["gate"] if g["decision"] == "deny")
            print(f"  {b['batch']}: {n} items, ${rec['cost_usd'] or 0:.2f}, {rec.get('num_turns')} turns, "
                  f"{denied} gate denials, session {rec.get('session_id')}, error {rec['error']}")
            if items is not None:
                done[b["batch"]] = rec
        collect(list(done.values()))
        print(f"spent in {LOG.name} in all ${budget.spent:.2f} (cap ${args.total_usd:.2f})")


def logged_batches(rows):
    """Last record per batch id, in batch order, with items re-parsed from the stored answer (fix 1)."""
    last = {}
    for r in rows:
        if r.get("batch"):
            last[r["batch"]] = r
    out = []
    for bid in sorted(last):
        r = dict(last[bid])
        try:
            r["items"] = extract_json(r.get("answer") or "")
            r["parse_error"] = None
        except ValueError as exc:
            r["items"], r["parse_error"] = None, str(exc)
        out.append(r)
    return out


def recollect():
    """Free. Re-parse every logged batch answer with the current extract_json and rewrite the draft and the
    rejected list. Starts no agent. Existing ids are kept (matched on batch + question); new items get new ids."""
    with exclusive_lock(LOG):         # fix 12: never re-collect while a paid writer run is appending
        recs = logged_batches(read_jsonl(LOG))
        if not recs:
            sys.exit(f"no batches in {LOG.relative_to(HERE)}")
        for r in recs:
            n = len(r["items"]) if isinstance(r["items"], list) else 0
            print(f"  {r['batch']}: {n} items parsed{'' if r['parse_error'] is None else ', ' + r['parse_error']}")
        collect([r for r in recs if r["items"] is not None])


def collect(records, old=None):
    """Validate every batch record against the files that batch was given, dedupe, assign ids, write files.

    Ids: an item already in questions_draft.json (same batch, same question text) keeps its id; any other item
    gets the next free id. So recollecting never renumbers questions someone has already read.
    """
    if old is None:
        old = json.loads(DRAFT.read_text(encoding="utf-8")) if DRAFT.exists() else []
    old_ids = {(it.get("batch"), squash(it["question"].lower())): it["id"] for it in old}
    kept, rejected = [], []
    for rec in sorted(records, key=lambda r: r["batch"]):
        k, r = validate(rec["items"], set(rec["files"]))
        for it in k:
            it["batch"], it["writer_session"] = rec["batch"], rec.get("session_id")
        kept += k
        rejected += [dict(x, batch=rec["batch"]) for x in r]
    for it in kept:
        it["id"] = old_ids.get((it["batch"], squash(it["question"].lower())))
    # items that already have an id go first, so an exact duplicate never costs an existing id
    kept.sort(key=lambda it: (it["id"] is None, it["id"] or "", it["batch"]))
    kept, dup = dedupe(kept)
    rejected += dup
    used = {int(i[1:]) for i in old_ids.values()}
    next_id = max(used, default=0) + 1
    new_ids, lost = [], set(old_ids.values())
    for it in kept:
        if it["id"]:
            lost.discard(it["id"])
        else:
            it["id"] = f"q{next_id:03d}"
            next_id += 1
            new_ids.append(it["id"])
    kept.sort(key=lambda it: it["id"])
    if new_ids:
        print(f"new ids: {new_ids[0]} to {new_ids[-1]} ({len(new_ids)})")
    if lost:
        print(f"ids in the old draft that are no longer kept: {sorted(lost)}")
    DRAFT.write_text(json.dumps(kept, indent=2, ensure_ascii=True), encoding="utf-8")
    REJECTED.write_text(json.dumps(rejected, indent=2, ensure_ascii=True), encoding="utf-8")
    print(f"kept {len(kept)}, rejected {len(rejected)} -> {DRAFT.name}, {REJECTED.name}")
    reasons = {}
    for r in rejected:
        reasons[r["why"].split(":")[0]] = reasons.get(r["why"].split(":")[0], 0) + 1
    for why, n in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"  rejected {n:>3}: {why}")


def sample(n, seed):
    items = json.loads(DRAFT.read_text(encoding="utf-8"))
    pick = random.Random(seed).sample(items, min(n, len(items)))
    for it in sorted(pick, key=lambda x: x["id"]):
        print(f"\n[{it['id']}] ({it['kind']}, {it['source_file']})\nQ: {it['question']}\nA: {it['reference_answer']}"
              f"\nQuote: {it['quote']}")
    print(f"\n{len(pick)} of {len(items)} shown (seed {seed}). Strike bad ones with --freeze --strike id,id")


def freeze(strike, limit):
    if FROZEN.exists():
        sys.exit(f"{FROZEN.name} already exists: the set is frozen. Move it aside yourself if you mean to refreeze.")
    items = json.loads(DRAFT.read_text(encoding="utf-8"))
    ids = {it["id"] for it in items}
    unknown = sorted(set(strike) - ids)
    if unknown:
        sys.exit(f"unknown ids in --strike: {unknown}")
    keep = [it for it in items if it["id"] not in strike]
    if limit:
        keep = keep[:limit]
    data = json.dumps({"frozen": now(), "struck": sorted(strike), "count": len(keep), "items": keep}, indent=2,
                      ensure_ascii=True).encode("utf-8")
    FROZEN.write_bytes(data)
    digest = sha256_bytes(data)
    FROZEN_HASH.write_text(f"{digest}  {FROZEN.name}\n", encoding="ascii")
    print(f"froze {len(keep)} questions ({len(strike)} struck) -> {FROZEN.name}, sha256 {digest}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--target", type=int, default=125, help="questions to write (100 kept after drops + strikes)")
    ap.add_argument("--batch-size", type=int, default=10)
    ap.add_argument("--per-batch-usd", type=float, default=1.5)
    ap.add_argument("--total-usd", type=float, default=15.0)
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--sample", type=int)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--recollect", action="store_true", help="free: re-parse logged batches, rewrite the draft")
    ap.add_argument("--freeze", action="store_true")
    ap.add_argument("--strike", default="")
    ap.add_argument("--limit", type=int, help="with --freeze: keep only the first N after strikes (e.g. 100)")
    args = ap.parse_args()
    if args.sample:
        return sample(args.sample, args.seed)
    if args.recollect:
        return recollect()
    if args.freeze:
        return freeze({s.strip() for s in args.strike.split(",") if s.strip()}, args.limit)
    asyncio.run(write_all(args))


if __name__ == "__main__":
    main()
