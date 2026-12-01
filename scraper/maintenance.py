#!/usr/bin/env python3
"""Recently maintained trails, from the Finale Outdoor Region Telegram channel.

The crew posts "TRAIL BUILDERS AT WORK!" on the mornings they work, in English then Italian:

    Today, Tuesday, 1st December, trail builders will be at work along the following trails:
    MANIE AREA:
    5 DH Donne
    ORCO - VEZZI AREA:
    133 Rocche Gianche
    Please pay attention. Thanks a lot!

This reads the channel's public web preview (https://t.me/s/FORliveinfo, no login), keeps the
English half of those posts, and writes data/maintenance.json: one entry per post, newest first,
for the last 21 days. Entries build up across runs (keyed by post id), so a busy channel can't
push older work off the preview page; the first run pages back to fill the 21 days.

A dash between names on one line is one trail ("Metanodotto - Ollewood"); a dash before a trail
number starts a new one ("176 Bric Merizzo - 179 Fast and Furious").
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

CHANNEL = "FORliveinfo"
PREVIEW_URL = f"https://t.me/s/{CHANNEL}"
USER_AGENT = "Mozilla/5.0 (compatible; finale-mtb-status maintenance scraper)"
DEFAULT_OUT = Path(__file__).resolve().parent.parent / "data" / "maintenance.json"
ROME = ZoneInfo("Europe/Rome")
KEEP_DAYS = 21
MAX_PAGES = 12  # back-fill limit: ~20 posts a page
MAX_CHECK_AGE = dt.timedelta(hours=6)

BUILDERS_RE = re.compile(r"TRAIL\s+BUILDERS\s+AT\s+WORK", re.IGNORECASE)
# The English half ends at the first line of asterisks (the Italian copy follows).
HALF_SEP = re.compile(r"^[ \t]*\*{3,}[ \t]*$", re.MULTILINE)
LIST_START = re.compile(r"following trails?\s*:", re.IGNORECASE)  # "trail:" when there is one
LIST_END = re.compile(r"please pay attention", re.IGNORECASE)
# Several numbered trails on one line: split before the next number only.
TRAIL_SPLIT = re.compile(r"\s+[-–]\s*(?=\d)")
# The crew writes areas several ways; use the closure bulletins' names (status.json).
AREA_ALIASES = {"BASE NATO AREA": "NATO BASE AREA"}
WHOLE_AREA = re.compile(r"^(all\s+)?(the\s+)?trails\s+(of|in)\s+the\s+area$", re.IGNORECASE)


def area_name(raw: str) -> str:
    """"Base Nato area" / "BASE NATOAREA" -> "NATO BASE AREA"."""
    area = re.sub(r"(?<=\S)AREA$", " AREA", _clean(raw).upper())
    if not area.endswith(" AREA"):
        area += " AREA"
    return AREA_ALIASES.get(area, area)


def trail_name(raw: str) -> str:
    """"Trails of the area" / "All trails in the area" -> "all trails in the area" (as in status.json)."""
    trail = _clean(raw)
    return "all trails in the area" if WHOLE_AREA.match(trail) else trail


class ScrapeError(RuntimeError):
    """The page could not be read into a trustworthy result."""


def fetch(before: int | None = None, timeout: int = 30) -> str:
    url = PREVIEW_URL + (f"?before={before}" if before else "")
    res = requests.get(url, headers={"User-Agent": USER_AGENT}, timeout=timeout)
    res.raise_for_status()
    return res.text


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("\xa0", " ")).strip()


def parse_posts(html: str) -> list[dict]:
    """Posts on a preview page, oldest first: id, url, Rome date, plain text with real line breaks."""
    soup = BeautifulSoup(html, "html.parser")
    posts = []
    for msg in soup.select(".tgme_widget_message[data-post]"):
        try:
            post_id = int(msg["data-post"].rsplit("/", 1)[1])
        except (ValueError, IndexError):
            continue
        body = msg.select_one(".tgme_widget_message_text")
        stamp = msg.select_one("time[datetime]")
        if body is None or stamp is None:
            continue  # photos or files without text
        for br in body.find_all("br"):
            br.replace_with("\n")
        when = dt.datetime.fromisoformat(stamp["datetime"]).astimezone(ROME)
        posts.append({
            "id": post_id,
            "url": f"https://t.me/{CHANNEL}/{post_id}",
            "date": when.date().isoformat(),
            "text": body.get_text("").replace("\xa0", " "),
        })
    return sorted(posts, key=lambda p: p["id"])


def builders_trails(text: str) -> list[dict] | None:
    """Trails from a "trail builders at work" post (English half), or None for any other post."""
    if not BUILDERS_RE.search(text):
        return None
    english = HALF_SEP.split(text, maxsplit=1)[0]
    start = LIST_START.search(english)
    if not start:
        return []
    end = LIST_END.search(english, start.end())
    block = english[start.end(): end.start() if end else len(english)]
    trails: list[dict] = []
    area = ""
    for raw in block.split("\n"):
        line = _clean(raw)
        if not line:
            continue
        if ":" in line:
            head, _, rest = line.partition(":")
            area, line = area_name(head), _clean(rest)
            if not line:
                continue
        for part in TRAIL_SPLIT.split(line):
            trail = trail_name(part)
            record = {"area": area, "trail": trail}
            if trail and record not in trails:
                trails.append(record)
    return trails


def entries_from(posts: list[dict]) -> list[dict]:
    out = []
    for post in posts:
        trails = builders_trails(post["text"])
        if trails is None:
            continue
        out.append({"post": post["id"], "url": post["url"], "date": post["date"], "trails": trails})
    return out


def merge(old: list[dict], new: list[dict], today: dt.date) -> list[dict]:
    """Old and new entries by post id (new wins), last KEEP_DAYS days, newest first."""
    cutoff = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    by_id = {e["post"]: e for e in old}
    by_id.update({e["post"]: e for e in new})
    return sorted((e for e in by_id.values() if e["date"] >= cutoff), key=lambda e: e["post"], reverse=True)


def collect(old_entries: list[dict], today: dt.date, fetch_page=fetch) -> list[dict]:
    """Reads the latest page, and older pages until 21 days are covered or the old entries are reached."""
    cutoff = (today - dt.timedelta(days=KEEP_DAYS)).isoformat()
    known = {e["post"] for e in old_entries}
    newest_known = max(known, default=0)
    posts: list[dict] = []
    before = None
    for _ in range(MAX_PAGES):
        page = parse_posts(fetch_page(before))
        if not page:
            if before is None:
                raise ScrapeError("no posts on the channel page (layout changed?)")
            break
        posts.extend(page)
        oldest = page[0]
        if oldest["date"] < cutoff or oldest["id"] <= newest_known:
            break
        before = oldest["id"]
    return merge(old_entries, entries_from(posts), today)


def dumps(data: dict) -> str:
    return json.dumps(data, indent=2, ensure_ascii=False, sort_keys=True) + "\n"


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _stamp(raw: object) -> dt.datetime | None:
    try:
        return dt.datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="print JSON, don't write")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--from-file", type=Path, help="parse a saved preview page instead of fetching")
    ap.add_argument("--today", help="YYYY-MM-DD (tests)")
    args = ap.parse_args(argv)

    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    today = dt.date.fromisoformat(args.today) if args.today else now.astimezone(ROME).date()
    old = _load(args.out) or {}
    fetch_page = (lambda before: args.from_file.read_text(encoding="utf-8") if before is None else "") if args.from_file else fetch
    try:
        entries = collect(old.get("maintained", []), today, fetch_page)
    except (requests.RequestException, ScrapeError) as exc:
        print(f"maintenance scrape failed: {exc}", file=sys.stderr)
        return 1

    stamp = now.isoformat().replace("+00:00", "Z")
    data = {
        "source": PREVIEW_URL,
        "keep_days": KEEP_DAYS,
        "generated_at": stamp,
        "checked_at": stamp,
        "maintained": entries,
    }
    if args.dry_run:
        sys.stdout.write(dumps(data))
        return 0
    if old.get("maintained") == entries:
        data["generated_at"] = old.get("generated_at", stamp)
        last = _stamp(old.get("checked_at"))
        if last and now - last < MAX_CHECK_AGE:
            print("maintenance unchanged; checked_at still fresh")
            return 0
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(dumps(data), encoding="utf-8")
    print(f"wrote {args.out} ({len(entries)} entries)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
