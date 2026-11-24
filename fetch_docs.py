#!/usr/bin/env python3
"""SPEC step 1: download Phantom's public developer docs as Markdown into corpus/. No API cost.

Reads https://docs.phantom.com/llms.txt, then fetches each linked docs.phantom.com page as <url>.md, one request
per second, standard library only. Deprecated sections go to corpus_deprecated/ so the question writer never sees
them. Writes corpus/MANIFEST.json and prints listed / fetched / failed counts and a per-section table.

Rewritten 2026-11-23 by Claude Code (Opus 5.5) from draft/fetch_docs.py. Changes from the draft, and why:
- MANIFEST goes to corpus/MANIFEST.json (SPEC step 1); the draft wrote it beside the script.
- Relative links in llms.txt are resolved; links that already end in .md are not given a second .md.
- Deprecated = section, title or URL path mentions deprecated, Bitcoin or Sui (SPEC step 2 names Bitcoin and Sui),
  or matches --exclude. The per-section table lets Eric check this by eye.
- Any per-page error (including dropped connections, which the draft did not catch) is recorded, not fatal.
- Two URLs that slug to the same file name get a short hash suffix instead of overwriting each other.
- Refuses to overwrite an existing corpus unless --force, so frozen questions keep matching their source files.
- --verify re-checks every MANIFEST sha256 and byte count against the files on disk (test T1).

The downloaded pages are Phantom's. Keep them private; do not publish corpus/ or corpus_deprecated/.
"""
import argparse
import hashlib
import json
import pathlib
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request

from evalkit import CORPUS, HERE, now, sha256_bytes

INDEX_URL = "https://docs.phantom.com/llms.txt"
HOST = "docs.phantom.com"
UA = "phantom-docs-eval/0.2 (one-time research download; 1 request per second)"
MAX_BYTES = 2_000_000
DEPRECATED_DIR = HERE / "corpus_deprecated"
MANIFEST = CORPUS / "MANIFEST.json"
LINK = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")
DEPRECATED_WORDS = re.compile(r"deprecat|bitcoin|\bsui\b", re.I)


def slug(text):
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80] or "x"


def canonical(url):
    """https://docs.phantom.com/a/b(.md)? -> https://docs.phantom.com/a/b, or None if off-site or not a page."""
    parts = urllib.parse.urlsplit(urllib.parse.urljoin(INDEX_URL, url))
    if parts.scheme != "https" or parts.netloc != HOST:
        return None
    path = parts.path.rstrip("/")
    if path.endswith(".md"):
        path = path[:-3]
    if not path.strip("/") or path in ("/llms.txt", "/llms-full.txt", "/mcp"):
        return None
    return urllib.parse.urlunsplit(("https", HOST, path, "", ""))


def parse_index(text):
    """Return [(section, title, url)] for docs.phantom.com page links, in file order, without duplicates."""
    section, out, seen = "top", [], set()
    for line in text.splitlines():
        head = re.match(r"^#{1,6}\s+(.*)$", line)
        if head:
            section = head.group(1).strip()
            continue
        for title, url in LINK.findall(line):
            clean = canonical(url)
            if clean is None or clean in seen:
                continue
            seen.add(clean)
            out.append((section, title.strip(), clean))
    return out


def is_deprecated(section, title, url, extra=None):
    path = urllib.parse.urlsplit(url).path
    text = f"{section} | {title} | {path}"
    return bool(DEPRECATED_WORDS.search(text) or (extra and extra.search(text)))


def md_url(url):
    return url + ".md"


def plan_files(links, extra=None):
    """Give each link a relative file name and a deprecated flag; resolve name collisions."""
    used, plan = set(), []
    for section, title, url in links:
        deprecated = is_deprecated(section, title, url, extra)
        name = slug(urllib.parse.urlsplit(url).path)
        rel = pathlib.PurePosixPath(slug(section)) / f"{name}.md"
        key = (deprecated, str(rel))
        if key in used:
            rel = rel.with_name(f"{name}-{hashlib.sha256(url.encode()).hexdigest()[:8]}.md")
            key = (deprecated, str(rel))
        used.add(key)
        plan.append({"section": section, "title": title, "url": url, "deprecated": deprecated, "file": str(rel)})
    return plan


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/markdown, text/plain;q=0.9"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        final = urllib.parse.urlsplit(resp.geturl())
        if final.netloc != HOST:
            raise ValueError(f"redirected off {HOST}: {resp.geturl()}")
        ctype = resp.headers.get("Content-Type", "")
        data = resp.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("larger than 2 MB")
    return data, ctype


def looks_like_html(data, ctype=""):
    head = data[:300].lstrip().lower()
    return "text/html" in ctype.lower() or head.startswith(b"<!doctype html") or head.startswith(b"<html")


def verify():
    """Test T1: listed == fetched + failed, and every MANIFEST sha256 and byte count matches its file."""
    if not MANIFEST.exists():
        sys.exit(f"no {MANIFEST.relative_to(HERE)}; run fetch_docs.py first")
    m = json.loads(MANIFEST.read_text(encoding="utf-8"))
    bad = []
    for page in m["pages"]:
        root = DEPRECATED_DIR if page["deprecated"] else CORPUS
        path = root / page["file"]
        if not path.exists():
            bad.append(f"missing {path.relative_to(HERE)}")
            continue
        data = path.read_bytes()
        if len(data) != page["bytes"] or sha256_bytes(data) != page["sha256"]:
            bad.append(f"changed {path.relative_to(HERE)}")
    on_disk = {str(p.relative_to(CORPUS)) for p in CORPUS.rglob("*.md")}
    listed_live = {p["file"] for p in m["pages"] if not p["deprecated"]}
    bad += [f"not in MANIFEST: corpus/{f}" for f in sorted(on_disk - listed_live)]
    count_ok = m["listed"] == len(m["pages"]) + len(m["failed"])
    print(f"T1: listed {m['listed']}, fetched {len(m['pages'])}, failed {len(m['failed'])}: "
          f"{'counts match' if count_ok else 'COUNT MISMATCH'}")
    print(f"T1: {len(m['pages'])} files checked, {len(bad)} problems")
    for line in bad:
        print("  " + line)
    if bad or not count_ok:
        sys.exit("T1 FAILED")
    print("T1 PASSED")


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--verify", action="store_true", help="check MANIFEST against the files (test T1), no network")
    ap.add_argument("--force", action="store_true", help="replace an existing corpus")
    ap.add_argument("--exclude", help="extra regex; matching section/title/path also counts as deprecated")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests (minimum 1)")
    args = ap.parse_args()
    if args.verify:
        return verify()
    if MANIFEST.exists() and not args.force:
        sys.exit("corpus/MANIFEST.json exists. The corpus may already back frozen questions. "
                 "Use --force only if you mean to replace it.")
    extra = re.compile(args.exclude, re.I) if args.exclude else None
    delay = max(1.0, args.delay)

    index, _ = get(INDEX_URL)
    started = now()
    plan = plan_files(parse_index(index.decode("utf-8", "replace")), extra)
    print(f"llms.txt: {len(index)} bytes, lists {len(plan)} docs.phantom.com pages")
    for d in (CORPUS, DEPRECATED_DIR):
        if d.exists():
            shutil.rmtree(d)
    CORPUS.mkdir(parents=True)
    (HERE / "llms.txt").write_bytes(index)

    pages, failed = [], []
    for n, item in enumerate(plan, 1):
        time.sleep(delay)
        try:
            data, ctype = get(md_url(item["url"]))
            if looks_like_html(data, ctype):
                raise ValueError(f"got HTML, not Markdown ({ctype or 'no content type'})")
            if not data.strip():
                raise ValueError("empty body")
        except Exception as exc:  # any network or HTTP failure is recorded, never fatal
            failed.append({**item, "error": f"{type(exc).__name__}: {exc}"[:200]})
            print(f"  [{n}/{len(plan)}] FAILED {item['url']}: {exc}")
            continue
        dest = (DEPRECATED_DIR if item["deprecated"] else CORPUS) / item["file"]
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        pages.append({**item, "bytes": len(data), "sha256": sha256_bytes(data), "content_type": ctype,
                      "fetched": now()})
        tag = "DEPRECATED " if item["deprecated"] else ""
        print(f"  [{n}/{len(plan)}] {len(data):>7} bytes  {tag}{item['file']}")

    MANIFEST.write_text(json.dumps({"index_url": INDEX_URL, "index_sha256": sha256_bytes(index),
                                    "started": started, "finished": now(), "listed": len(plan),
                                    "pages": pages, "failed": failed}, indent=2), encoding="utf-8")

    print("\nper section (listed / fetched / failed, D = deprecated):")
    for section in dict.fromkeys(p["section"] for p in plan):
        rows = [p for p in plan if p["section"] == section]
        got = sum(1 for p in pages if p["section"] == section)
        bad = sum(1 for p in failed if p["section"] == section)
        mark = "D" if all(p["deprecated"] for p in rows) else ("d" if any(p["deprecated"] for p in rows) else " ")
        print(f"  {mark} {len(rows):>3} / {got:>3} / {bad:>3}  {section}")
    live = sum(1 for p in pages if not p["deprecated"])
    print(f"\nlisted {len(plan)}, fetched {len(pages)} ({live} live, {len(pages) - live} deprecated), "
          f"failed {len(failed)}")
    if len(plan) != len(pages) + len(failed):
        sys.exit("COUNT MISMATCH: listed != fetched + failed")
    print("Next: python fetch_docs.py --verify")


if __name__ == "__main__":
    main()
