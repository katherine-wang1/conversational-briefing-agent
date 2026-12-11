"""Build the per-day importance ranking batch (L-importance) for Kate: validates the T1 importance labels.

    python -m eval.labels.final.build_importance [--page-json PATH]

The T1 metric "importance recall" uses hindsight coverage labels (`eval/tasks/coverage_labels.py`): a
story is important if >= k distinct outlets cover it (clusters linked within 48 h), k = 2 for the AI
beat. Importance is relative to the rest of the day, so Kate does not label stories one at a time: she
sees one whole T1 day (AI beat, Nov 24-29) at once and sorts its stories into three tiers (Top /
Worth hearing / Skip), then optionally orders the Top tier.

Per day the list holds one row per story (a cluster of `coverage_ai_2026-11-16_2026-12-01.jsonl`; the
Dec 1 build has full 48 h hindsight for Nov 28-29 and the same important set and story ids on the T1
days as the Nov 29 build T1 grades with):

- every coverage-important story of the day (n_domains >= 2). Clusters that are plainly one story the
  clusterer split (`MERGE`, checked by hand) become one row; the row's outlet count is the max.
- an equal number of not-important stories (n_domains = 1; 0-outlet stories are not candidates), at
  least enough to make the day `MIN_DAY` rows, at most `CAP` rows in all, sampled at random after
  dropping junk (section / podcast / newsletter pages, titles under 4 words), papers (at most
  `MAX_PAPERS` a day) and near-duplicates of a story already on the list.

Dec 1 (`LIVE_DAYS`, the one live-collected day) is added the same way but selected with the v2 labels
(`coverage_ai_2026-11-16_2026-12-01_v2.jsonl`, independent publishers): it is the out-of-sample check
of the v2 rule, which was designed on Nov 24-29. Its rows follow the six T1 days in the output file;
the T1 days' rows and ids are unchanged.

Each n=1 row carries a weight (population n=1 stories of that day after the junk filter / sampled n=1
rows), so `eval/analysis/importance_agreement.py` can estimate population recall.

Shown blind and shuffled: headline, one outlet (the earliest), snippet when the feed had one, link;
never the outlet count or the label (those sit in `_hidden`, which `--page-json` leaves out).

Writes `items_importance_days.jsonl` next to this file. No model calls; fixed seed.
"""

from __future__ import annotations

import argparse
import html
import json
import random
import re
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from eval.tasks.coverage_labels import _SUFFIX, DAYS_DIR, clean_title, load_window, outlet_domain

OUT = Path(__file__).resolve().parent
LABELS = Path("eval/labels/coverage_ai_2026-11-16_2026-12-01.jsonl")
LABELS_V2 = Path("eval/labels/coverage_ai_2026-11-16_2026-12-01_v2.jsonl")
T1_DAYS = [date(2026, 11, d) for d in range(24, 30)]
# The one live-collected day, added after Kate ranked the six T1 days: the out-of-sample check of the
# v2 label rule (designed on Nov 24-29), so its rows are selected with the v2 labels.
LIVE_DAYS = [date(2026, 12, 1)]
SEED = 20261206
CAP = 30
MIN_DAY = 16
MAX_PAPERS = 1
# Important clusters that are one story split by the title clusterer (checked by hand): merged into
# one row, the first id is the row's id.
MERGE = [
    ("hs-070c710c0b8a", "hs-cf485afcd6d5"),  # Nov 24 Nvidia brings Jensen Huang back
    ("hs-315df3f049f7", "hs-acceef81563d"),  # Nov 26 Nvidia halts shipments to Southeast Asia
    ("hs-da22dc8bb940", "hs-18eba7664c8b"),  # Nov 26 US chip curbs delay Chinese models (Z.AI)
    ("hs-17e39fc722a0", "hs-ec3e69c8a25f"),  # Nov 27 Nvidia chips at sites linked to Alice Huang
    ("hs-c4bf51208e6f", "hs-865a749f9ee5"),  # Nov 28 SEC to mandate the term 'SI'
    ("hs-7f838bb52a30", "hs-7ecb26df45bc"),  # Dec 1 Anthropic delays next model over safety
    ("hs-73dfbc4bc0ce", "hs-c8bcef926b50"),  # Dec 1 NeuralGarage raises $3M series A
    (  # Dec 1 Jensen Huang tells Congress he didn't believe Alice Huang was a spy
        "hs-ebb08fb6e5e7", "hs-eb5537c5f143", "hs-0aaf7f41d72a", "hs-3179b9ad877d",
        "hs-8384366b032c", "hs-5b0bf9b6be46",
    ),
]  # fmt: skip
PAPER_HOSTS = ("arxiv.org", "huggingface.co/papers", "openreview.net")
_JUNK = re.compile(
    r"^(podcast|newsletter|video|watch live|live)\b|^(markets? & stocks|tech life|tech now)$|"
    r"\b(stock price today|share price today|price chart|quote)\b",
    re.I,
)
_GENERIC = {
    "the", "and", "for", "with", "from", "after", "over", "into", "says", "said", "report", "reports",
    "ai", "artificial", "intelligence", "stock", "stocks", "shares", "new", "how", "why", "what",
    "this", "that", "its", "are", "will", "can", "could", "may", "more", "than", "here", "about",
    "opinion", "exclusive", "buy", "sell", "should", "you", "your",
}  # fmt: skip


def clean(t: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(t or "")).strip()


def snippet_for(obs: list[Any], title: str) -> str:
    """First observation's snippet that adds something beyond the headline (Google News snippets are
    just 'title outlet'), cut to ~260 characters at a word boundary. Only from an article whose title
    matches the shown headline (a big cluster can hold other stories, e.g. Dec 1 Nemotron / Amazon Ergo)."""
    from rapidfuzz import fuzz

    for o in obs:
        s = clean(o.snippet or (o.extra or {}).get("summary") or "")
        if not s or s.lower().startswith(clean(o.title).lower()[:40]):
            continue
        if fuzz.ratio(clean_title(clean(o.title)), clean_title(clean(title))) < 80:
            continue
        if len(s) > 260:
            s = s[:260].rsplit(" ", 1)[0] + " …"
        return s
    return ""


def outlet_name(o: Any) -> str:
    ex = o.extra or {}
    name = clean(ex.get("outlet") or "")
    if name and not name.startswith("http"):
        return name
    return outlet_domain(o) or o.source_id


def is_junk(title: str) -> bool:
    t = clean_title(clean(title))
    return len(t.split()) < 4 or bool(_JUNK.search(t))


def is_paper(row: dict[str, Any]) -> bool:
    return any(h in u for u in row["urls"] for h in PAPER_HOSTS)


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9.']+", clean_title(clean(title))) if w not in _GENERIC}


def near_dup(a: str, b: str) -> bool:
    """Conservative: used only to keep not-important rows from repeating a story already listed."""
    from rapidfuzz import fuzz

    ta, tb = clean_title(clean(a)), clean_title(clean(b))
    if fuzz.token_set_ratio(ta, tb) >= 70:
        return True
    wa, wb = _words(a), _words(b)
    shared = wa & wb
    return len(shared) >= 3 or (len(shared) >= 2 and len(shared) / max(1, min(len(wa), len(wb))) >= 0.5)


def day_rows(rows: list[dict[str, Any]], rng: random.Random) -> tuple[list[dict], dict[str, Any]]:
    """Rows chosen for one day: (row dicts with `members` = coverage rows), population info."""
    by_id = {r["story_id"]: r for r in rows}
    merged_into = {b: a for a, *rest in MERGE for b in rest}
    imp: list[dict] = []
    for r in sorted((r for r in rows if r["important_cov"]), key=lambda r: -r["n_domains_14d"]):
        if r["story_id"] in merged_into:
            continue
        group = next((g for g in MERGE if g[0] == r["story_id"]), (r["story_id"],))
        imp.append({"members": [by_id[s] for s in group if s in by_id]})
    pool = [r for r in rows if r["n_domains_14d"] == 1 and not is_junk(r["title"])]
    n_non = min(max(len(imp), MIN_DAY - len(imp)), CAP - len(imp))
    chosen_titles = [m["title"] for row in imp for m in row["members"]]
    non: list[dict] = []
    papers = 0
    for r in rng.sample(pool, len(pool)):
        if len(non) >= n_non:
            break
        if is_paper(r):
            if papers >= MAX_PAPERS:
                continue
        if any(near_dup(r["title"], t) for t in chosen_titles):
            continue
        papers += is_paper(r)
        non.append({"members": [r]})
        chosen_titles.append(r["title"])
    weight = len(pool) / len(non) if non else 0.0
    for row in non:
        row["weight"] = weight
    for row in imp:
        row["weight"] = 1.0
    info = {
        "important_rows": len(imp),
        "sampled_n1": len(non),
        "population_n1": len(pool),
        "population_n1_junk": sum(1 for r in rows if r["n_domains_14d"] == 1) - len(pool),
        "population_n0": sum(1 for r in rows if r["n_domains_14d"] == 0),
    }
    return imp + non, info


def build() -> tuple[list[dict[str, Any]], dict[str, Any]]:
    cov_v1 = [json.loads(line) for line in LABELS.read_text().splitlines() if line]
    cov_v2 = [json.loads(line) for line in LABELS_V2.read_text().splitlines() if line]
    obs = load_window(DAYS_DIR, date(2026, 11, 16), date(2026, 12, 1), "ai")
    by_url = {o.url: o for o in obs}
    items: list[dict[str, Any]] = []
    meta: dict[str, Any] = {}
    for d in T1_DAYS + LIVE_DAYS:
        ds = d.isoformat()
        cov = cov_v2 if d in LIVE_DAYS else cov_v1
        rows = sorted((r for r in cov if r["first_seen"][:10] == ds), key=lambda r: r["story_id"])
        rng = random.Random(f"{SEED}:{ds}")
        chosen, info = day_rows(rows, rng)
        day_items = []
        for row in chosen:
            members = row["members"]
            head = members[0]
            urls = sorted({u for m in members for u in m["urls"]})
            obs_m = sorted((by_url[u] for u in head["urls"] if u in by_url), key=lambda o: o.observed_at)
            first = obs_m[0] if obs_m else None
            if first is not None:
                title = (
                    clean(_SUFFIX.sub("", first.title)) if "news.google." in first.url else clean(first.title)
                )
            else:
                title = clean(head["title"])
            n = max(m["n_domains_14d"] for m in members)
            day_items.append(
                {
                    "item_id": f"rk:{head['story_id']}",
                    "story_id": head["story_id"],
                    "date": ds,
                    "headline": title,
                    "outlet": outlet_name(first) if first is not None else "",
                    "summary": snippet_for(obs_m, title),
                    "url": first.url if first is not None else head["urls"][0],
                    # hidden from the labeller (blind); for analysis only
                    "_hidden": {
                        "n_domains": n,
                        "important_cov": n >= 2,
                        "story_ids": [m["story_id"] for m in members],
                        "weight": round(row["weight"], 4),
                        "first_seen": head["first_seen"],
                        "urls": urls,
                    },
                }
            )
        order = list(range(1, len(day_items) + 1))
        random.Random(f"{SEED}:{ds}:order").shuffle(order)
        for it, o in zip(day_items, order, strict=True):
            it["day_order"] = o
        items += sorted(day_items, key=lambda it: it["day_order"])
        meta[ds] = {"rows": len(day_items), "labels": "v2" if d in LIVE_DAYS else "v1", **info}
    return items, meta


def page_json(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What the labelling page gets: per day, the shuffled rows without `_hidden`."""
    days: dict[str, list[dict]] = defaultdict(list)
    for it in items:
        days[it["date"]].append({k: it[k] for k in ("item_id", "headline", "outlet", "summary", "url")})
    return [{"date": d, "stories": v} for d, v in sorted(days.items())]


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.labels.final.build_importance")
    ap.add_argument("--out", type=Path, default=OUT / "items_importance_days.jsonl")
    ap.add_argument("--page-json", type=Path, default=None, help="also write the page's blind days.json")
    a = ap.parse_args(argv)
    items, meta = build()
    a.out.write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))
    if a.page_json:
        a.page_json.write_text(json.dumps(page_json(items), ensure_ascii=False, separators=(",", ":")))
    print(f"{len(items)} rows -> {a.out}")
    for d, m in meta.items():
        print(d, m)
    print("important rows:", sum(it["_hidden"]["important_cov"] for it in items))
    print("with snippet:", sum(bool(it["summary"]) for it in items))
    print("outlet counts:", dict(sorted(Counter(it["_hidden"]["n_domains"] for it in items).items())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
