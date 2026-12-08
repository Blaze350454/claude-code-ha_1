"""Refresh the Home Assistant docs that the home-assistant MCP searches.

Builds storage/*.md from four sources, swaps each file in only if the new copy looks
whole, then rebuilds the embedding cache so the next MCP start is fast:

  home-assistant.io.md              crawl of www.home-assistant.io/docs (+ /installation)
  home-assistant-integrations.md    crawl of www.home-assistant.io/integrations
  home-assistant-release-notes.md   crawl of this year's and last year's release posts
  home-assistant-developers.md      contributors.home-assistant.io (formerly
                                    developers.home-assistant.io), built from its GitHub
                                    repo's Markdown: the site does not crawl cleanly

Run from anywhere:  uv run --directory "D:\\Claude\\Projects\\Grow Home" python refresh_ha_docs.py
Scheduled weekly (Thursday 04:00, after Home Assistant's Wednesday releases) by the
Windows task "Refresh HA docs". Do not `uv run` anything in this project while it runs:
a uv sync of the shared .venv killed the first scheduled run (2026-12-08).

Exit status: 0 every source refreshed, 1 some source kept its old copy, 2 could not run.
Log and last-run status: storage/refresh_ha_docs.log, storage/refresh_ha_docs.json.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import re
import subprocess
import sys
import tarfile
import traceback
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent
STORAGE = ROOT / "storage"
TMP = STORAGE / "_refresh"
# The crawler's CLI (click) expands wildcards itself on Windows, so a pattern such as
# *docs* would match files in its working directory. It runs from this empty folder.
EMPTY_CWD = TMP / "cwd"
LOG = STORAGE / "refresh_ha_docs.log"
STATUS = STORAGE / "refresh_ha_docs.json"

# A new copy replaces the old file only if it is at least this big, absolutely and
# relative to what the same source produced last time (from the status file): a crawl
# that died half way must not win. The first run has no baseline (the 2025 copies were
# crawled with a different scope, so their sizes say nothing).
MIN_BYTES = 100_000
MIN_RATIO = 0.6

CONTRIB_FILE = "home-assistant-developers.md"
CONTRIB_SITE = "https://contributors.home-assistant.io/"
CONTRIB_TARBALL = "https://codeload.github.com/home-assistant/contributors.home-assistant.io/tar.gz/refs/heads/main"
CONTRIB_SKIP = ("design/", "brand/")  # UI design system and logos: noise for search


def crawl_sources(year: int) -> list[tuple[str, str, list[str], str]]:
    """(output file, start url, crawler args, a phrase the result must contain)."""
    return [
        (
            "home-assistant.io.md",
            "https://www.home-assistant.io/docs/",
            ["--max-depth", "3", "--include-pattern", "*docs*", "--include-pattern", "*/installation*"],
            "automation",
        ),
        (
            "home-assistant-integrations.md",
            "https://www.home-assistant.io/integrations/",
            ["--max-depth", "2", "--include-pattern", "*integrations*"],
            "Marketplace",
        ),
        (
            "home-assistant-release-notes.md",
            "https://www.home-assistant.io/blog/categories/release-notes/",
            [
                "--max-depth", "1",
                "--include-pattern", f"*/blog/{year}/*release-*",
                "--include-pattern", f"*/blog/{year - 1}/*release-*",
            ],
            "Backward-incompatible changes",  # HA's heading for breaking changes
        ),
    ]


def log(msg: str) -> None:
    line = f"{dt.datetime.now().isoformat(timespec='seconds')} {msg}"
    print(line, flush=True)
    with LOG.open("a", encoding="utf-8") as f:
        f.write(line + "\n")


def last_sizes() -> dict[str, int]:
    """Bytes each source produced on its last successful refresh."""
    try:
        prev = json.loads(STATUS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {r["file"]: r["new_bytes"] for r in prev.get("sources", []) if r.get("outcome") == "refreshed"}


def accept(result: dict, tmp: Path, must_contain: str, baseline: int | None) -> dict:
    """Swap tmp in over storage/<file> if it looks whole; record the outcome."""
    name = result["file"]
    new_size = tmp.stat().st_size
    old = STORAGE / name
    old_size = old.stat().st_size if old.exists() else 0
    text = tmp.read_text(encoding="utf-8", errors="replace")
    result.update(new_bytes=new_size, old_bytes=old_size, baseline_bytes=baseline)
    if new_size < MIN_BYTES or (baseline and new_size < MIN_RATIO * baseline):
        result["outcome"] = "kept old: new copy too small"
    elif must_contain.lower() not in text.lower():
        result["outcome"] = f"kept old: new copy lacks '{must_contain}'"
    else:
        tmp.replace(old)
        result["outcome"] = "refreshed"
    log(f"  {result['outcome']} (new {new_size:,} B, old {old_size:,} B, {result['seconds']}s)")
    return result


def crawl(name: str, url: str, args: list[str], must_contain: str, baseline: int | None) -> dict:
    tmp = TMP / name
    cmd = [sys.executable, str(ROOT / "crawl.py"), url, "--output", str(tmp), "--cache-mode", "bypass", *args]
    started = dt.datetime.now()
    for attempt in (1, 2):
        log(f"crawl {name} (attempt {attempt}): {url}")
        tmp.unlink(missing_ok=True)
        # Own process group: a Ctrl+C/console event raised inside the crawler (its
        # headless browser) must not take this script down with it.
        proc = subprocess.run(cmd, cwd=EMPTY_CWD, capture_output=True, text=True, encoding="utf-8",
                              errors="replace", creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0))
        if proc.returncode == 0 and tmp.exists():
            break
        log(f"  attempt {attempt} failed: exit={proc.returncode}")
    secs = round((dt.datetime.now() - started).total_seconds())
    result = {"file": name, "url": url, "seconds": secs, "exit": proc.returncode}
    if proc.returncode != 0 or not tmp.exists():
        result["outcome"] = "kept old: crawl failed"
        log(f"  FAILED exit={proc.returncode}; stderr tail: {proc.stderr[-800:]!r}")
        return result
    return accept(result, tmp, must_contain, baseline)


def _frontmatter_title(text: str) -> tuple[str, str]:
    """(title, body) from a Markdown file with optional YAML front matter."""
    title, body = "", text
    m = re.match(r"^---\s*\n(.*?)\n---\s*\n", text, re.S)
    if m:
        body = text[m.end():]
        t = re.search(r"^title:\s*(.+)$", m.group(1), re.M)
        if t:
            title = t.group(1).strip().strip("'\"")
    return title, body


def contributors_docs(year: int, baseline: int | None) -> dict:
    """Build the developer docs from the contributors site's GitHub repo."""
    name = CONTRIB_FILE
    tmp = TMP / name
    started = dt.datetime.now()
    result = {"file": name, "url": CONTRIB_TARBALL}
    log(f"download {name}: {CONTRIB_TARBALL}")
    try:
        req = urllib.request.Request(CONTRIB_TARBALL, headers={"User-Agent": "refresh-ha-docs"})
        with urllib.request.urlopen(req, timeout=180) as resp:
            data = resp.read()
    except OSError as e:
        result.update(seconds=round((dt.datetime.now() - started).total_seconds()),
                      outcome=f"kept old: download failed ({e})")
        log(f"  FAILED: {e}")
        return result

    blog_years = (str(year), str(year - 1))
    parts = ["# Home Assistant contributor docs\n\n"
             "Built from github.com/home-assistant/contributors.home-assistant.io "
             f"on {started.date()} (pages, plus blog posts from {year - 1} and {year}).\n\n"]
    pages = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tf:
        for m in tf.getmembers():
            if not m.isfile() or not m.name.endswith((".md", ".mdx")):
                continue
            rel = m.name.split("/", 1)[1] if "/" in m.name else m.name
            if rel.startswith("src/content/docs/"):
                sub = rel[len("src/content/docs/"):]
                if sub.startswith(CONTRIB_SKIP):
                    continue
                slug = re.sub(r"(^|/)index$", "", re.sub(r"\.mdx?$", "", sub))
                url = CONTRIB_SITE + (slug + "/" if slug else "")
            elif rel.startswith("src/content/blog/"):
                fname = rel.rsplit("/", 1)[-1]
                bm = re.match(r"(\d{4})-(\d{2})-(\d{2})-(.+)\.mdx?$", fname)
                if not bm or bm.group(1) not in blog_years:
                    continue
                url = f"{CONTRIB_SITE}blog/{bm.group(1)}/{bm.group(2)}/{bm.group(3)}/{bm.group(4)}/"
            else:
                continue
            f = tf.extractfile(m)
            if f is None:
                continue
            title, body = _frontmatter_title(f.read().decode("utf-8", errors="replace"))
            parts.append(f"## {title or url}\n\nSource: {url}\n\n{body.strip()}\n\n")
            pages += 1

    tmp.write_text("".join(parts), encoding="utf-8")
    result.update(seconds=round((dt.datetime.now() - started).total_seconds()), pages=pages)
    log(f"  {pages} pages")
    return accept(result, tmp, "custom card", baseline)


def rebuild_cache() -> bool:
    """Load the docs the way the MCP does, so the embedding cache is rebuilt now."""
    log("rebuilding embedding cache")
    code = "from mcp_server.data_loader import load_and_chunk_documents as f; f()"
    proc = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    ok = proc.returncode == 0 and "Saving" in proc.stderr
    log(f"  cache {'rebuilt' if ok else 'NOT rebuilt'} (exit={proc.returncode}); tail: {proc.stderr[-300:]!r}")
    return ok


def main() -> int:
    STORAGE.mkdir(exist_ok=True)
    EMPTY_CWD.mkdir(parents=True, exist_ok=True)
    if any(EMPTY_CWD.iterdir()):
        raise RuntimeError(f"{EMPTY_CWD} must be empty: the crawler globs its patterns there")
    started = dt.datetime.now()
    log("=== refresh start ===")
    base = last_sizes()
    results = [crawl(*s, base.get(s[0])) for s in crawl_sources(started.year)]
    results.append(contributors_docs(started.year, base.get(CONTRIB_FILE)))
    refreshed = any(r["outcome"] == "refreshed" for r in results)
    cache_ok = rebuild_cache() if refreshed else None
    all_ok = all(r["outcome"] == "refreshed" for r in results) and cache_ok is not False
    status = {
        "started": started.isoformat(timespec="seconds"),
        "finished": dt.datetime.now().isoformat(timespec="seconds"),
        "ok": all_ok,
        "cache_rebuilt": cache_ok,
        "sources": results,
    }
    STATUS.write_text(json.dumps(status, indent=1), encoding="utf-8")
    log(f"=== refresh end: {'OK' if all_ok else 'PARTIAL'} ===")
    return 0 if all_ok else 1


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        try:
            log("COULD NOT RUN: " + traceback.format_exc())
        finally:
            sys.exit(2)
