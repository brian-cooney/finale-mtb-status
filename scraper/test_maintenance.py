#!/usr/bin/env python3
"""Tests for maintenance.py (trail builders at work). Run: python scraper/test_maintenance.py"""

import datetime as dt
import sys
from pathlib import Path

import maintenance as m

FIX = Path(__file__).resolve().parent / "fixtures"
failures: list[str] = []


def check(name: str, cond: bool, detail: str = "") -> None:
    print(f"[{'ok  ' if cond else 'FAIL'}] {name}" + (f" - {detail}" if detail and not cond else ""))
    if not cond:
        failures.append(name)


def pairs(trails):
    return [(t["area"], t["trail"]) for t in trails]


# --- saved channel page (1 Dec 2026) ----------------------------------------------
page = (FIX / "telegram-2026-12-01.html").read_text(encoding="utf-8")
posts = m.parse_posts(page)
check("page: 20 posts with text or media", len(posts) >= 15, str(len(posts)))
entries = m.entries_from(posts)
check("page: 3 builders posts", [e["post"] for e in entries] == [4188, 4196, 4198], str([e["post"] for e in entries]))
dec1 = next(e for e in entries if e["post"] == 4198)
check("page: 1 Dec trails", pairs(dec1["trails"]) == [
    ("MANIE AREA", "5 DH Donne"), ("ORCO - VEZZI AREA", "133 Rocche Gianche"), ("FEGLINO AREA", "405 Ca Bianca")],
    str(pairs(dec1["trails"])))
check("page: Rome date of the post", dec1["date"] == "2026-12-01")
nov27 = next(e for e in entries if e["post"] == 4188)
check("page: 'Metanodotto - Ollewood' is one trail",
      ("CAPRAZOPPA AREA", "Metanodotto - Ollewood") in pairs(nov27["trails"]), str(pairs(nov27["trails"])))
check("page: closure bulletins are not maintenance", all(m.builders_trails(p["text"]) is None
      for p in posts if "TRAIL STATUS" in p["text"]))

# --- text variants seen on the channel ---------------------------------------------
single = ("TRAIL BUILDERS AT WORK!\nToday, Saturday 14th November, trail builders will also be at work along "
          "the following trail:\nSPOTORNO AREA: 298 La Rete\n\nPlease pay attention. Thanks a lot!\n\n*****\nITALIANO: 1 x")
check("text: singular 'trail:' and area on the same line", pairs(m.builders_trails(single)) == [("SPOTORNO AREA", "298 La Rete")],
      str(m.builders_trails(single)))
several = ("TRAIL BUILDERS AT WORK!\nthe following trails:\n\nBASE NATOAREA: 97 115\n"
           "VAL NEVA AREA: 530 Tobogazzo - 531 Trail della Foglia - 540 Scravaion\nBase Nato area:\nTrails of the area\n"
           "Please pay attention.")
got = pairs(m.builders_trails(several))
check("text: numbered trails split at the dash", ("VAL NEVA AREA", "531 Trail della Foglia") in got and len(got) == 5, str(got))
check("text: area spellings unified", got[0] == ("NATO BASE AREA", "97 115"), str(got))
check("text: whole-area wording unified", ("NATO BASE AREA", "all trails in the area") in got, str(got))

# --- merging and the 21-day window --------------------------------------------------
today = dt.date(2026, 12, 1)
old = [{"post": 4000, "url": "", "date": "2026-11-05", "trails": []},
       {"post": 4100, "url": "", "date": "2026-11-12", "trails": [{"area": "A AREA", "trail": "x"}]}]
merged = m.merge(old, entries, today)
check("merge: older than 21 days dropped", 4000 not in [e["post"] for e in merged])
check("merge: kept from earlier runs", 4100 in [e["post"] for e in merged])
check("merge: newest first", [e["post"] for e in merged] == sorted((e["post"] for e in merged), reverse=True))

calls = []
def fake_fetch(before):
    calls.append(before)
    return page if before is None else ""
m.collect([], today, fake_fetch)
check("collect: pages back from the oldest post when there is no history", calls[:2] == [None, posts[0]["id"]], str(calls))
calls.clear()
m.collect([{"post": 4190, "url": "", "date": "2026-11-28", "trails": []}], today, fake_fetch)
check("collect: stops once it reaches posts it already has", calls == [None], str(calls))
try:
    m.collect([], today, lambda before: "<html></html>")
    check("collect: empty page is an error", False)
except m.ScrapeError:
    check("collect: empty page is an error", True)

print()
if failures:
    print(f"{len(failures)} failing: {', '.join(failures)}")
    sys.exit(1)
print("all green")
