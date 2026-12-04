"""Hindsight importance labels for the collected evaluation days (EP-10, docs/eval-plan.md).

The editor newsroom has no clustering, so stories are grouped here, offline, from the collected
observations (`eval/days/<day>/<beat>/`): titles are compared with rapidfuzz (token-sort ratio, after
removing a trailing " - Outlet") and linked when similar enough and first published within
`link_hours` of each other; connected groups are stories. Coverage counts distinct *outlets*: for
Google News items the publisher (`extra.outlet_url`), otherwise the item's own domain, minus
aggregators. Then `eval.tasks.hindsight` calibrates k so about `target_per_day` stories a day are
important.

Labels only, never agent inputs. Biases (state in the report): rebuilt days come mostly from Google
News (≤ 100 items per query), so "coverage" is coverage as Google News indexes it now; outlets' own
feeds add one domain each.

    python -m eval.tasks.coverage_labels --start 2026-11-16 --end 2026-11-30 --beat ai
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.contracts.sources import HeadlineObservation
from eval.tasks.hindsight import AGGREGATOR_DOMAINS, LabelRow, calibrate_k, domain

DAYS_DIR = Path("eval/days")
OUT_DIR = Path("eval/labels")
_SUFFIX = re.compile(r"\s+[-–—|]\s+[^-–—|]{2,60}$")


def clean_title(t: str) -> str:
    return _SUFFIX.sub("", t).strip().lower()


def outlet_domain(o: HeadlineObservation) -> str:
    url = (o.extra or {}).get("outlet_url") if "news.google." in o.url else None
    return domain(url or o.url)


def load_window(
    days_dir: Path, start: date, end: date, beat: str, pad_days: int = 2
) -> list[HeadlineObservation]:
    """Every observation collected on days start..end+pad, deduplicated by URL (earliest kept), and
    published from start-1 day to end+pad (rebuilt days carry each feed's whole history)."""
    lo = datetime(start.year, start.month, start.day, tzinfo=UTC) - timedelta(days=1)
    hi = datetime(end.year, end.month, end.day, tzinfo=UTC) + timedelta(days=pad_days + 1)
    seen: dict[str, HeadlineObservation] = {}
    d = start
    while d <= end + timedelta(days=pad_days):
        p = days_dir / d.isoformat() / beat / "observations.jsonl.gz"
        if p.exists():
            for line in gzip.decompress(p.read_bytes()).decode().splitlines():
                if not line:
                    continue
                o = HeadlineObservation.model_validate_json(line)
                pub = o.published_at
                if pub is None:
                    continue
                pub = pub if pub.tzinfo else pub.replace(tzinfo=UTC)
                if not (lo <= pub < hi):
                    continue
                o = o.model_copy(update={"observed_at": pub})  # first appearance = publish time
                if o.url not in seen or seen[o.url].observed_at > o.observed_at:
                    seen[o.url] = o
        d += timedelta(days=1)
    return sorted(seen.values(), key=lambda o: (o.observed_at, o.url))


class TitleClusterer:
    """Union of pairs with token-sort similarity ≥ `threshold` published within `link_hours`."""

    def __init__(self, threshold: float = 72.0, link_hours: float = 48.0):
        self.threshold = threshold
        self.link_hours = link_hours

    def cluster(self, items: Sequence[HeadlineObservation]) -> list[list[int]]:
        from rapidfuzz import fuzz, process

        titles = [clean_title(o.title) for o in items]
        parent = list(range(len(items)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        sim = process.cdist(
            titles, titles, scorer=fuzz.token_sort_ratio, score_cutoff=self.threshold, workers=-1
        )
        times = [o.observed_at.timestamp() for o in items]
        n = len(items)
        for i in range(n):
            if len(titles[i].split()) < 4:  # short titles match too easily
                continue
            row = sim[i]
            for j in range(i + 1, n):
                if (
                    row[j]
                    and len(titles[j].split()) >= 4
                    and abs(times[i] - times[j]) <= self.link_hours * 3600
                ):
                    a, b = find(i), find(j)
                    if a != b:
                        parent[b] = a
        groups: dict[int, list[int]] = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(i)
        return list(groups.values())


def build(
    start: date, end: date, beat: str = "ai", target_per_day: float = 12.0, days_dir: Path = DAYS_DIR
) -> tuple[list[LabelRow], dict]:
    obs = load_window(days_dir, start, end, beat)
    groups = TitleClusterer().cluster(obs)
    rows = []
    for members in groups:
        g = sorted((obs[i] for i in members), key=lambda o: o.observed_at)
        first = g[0].observed_at
        outlets = {outlet_domain(o) for o in g} - AGGREGATOR_DOMAINS
        urls = sorted({o.url for o in g})
        import hashlib

        rows.append(
            LabelRow(
                story_id="hs-" + hashlib.sha256("\n".join(urls).encode()).hexdigest()[:12],
                first_seen=first,
                title=g[0].title,
                urls=urls,
                n_domains_14d=len(outlets),
                max_hn_points_final=None,
            )
        )
    rows = [r for r in rows if start <= r.first_seen.date() <= end]
    days = (end - start).days + 1
    k = calibrate_k(rows, target_per_day, days)
    for r in rows:
        r.important_cov = r.n_domains_14d >= k
    per_day: dict[str, int] = {}
    for r in rows:
        if r.important_cov:
            per_day[r.first_seen.date().isoformat()] = per_day.get(r.first_seen.date().isoformat(), 0) + 1
    report = {
        "window": [start.isoformat(), end.isoformat()],
        "beat": beat,
        "observations": len(obs),
        "stories": len(rows),
        "k": k,
        "target_per_day": target_per_day,
        "important_per_day": per_day,
        "important_total": sum(per_day.values()),
    }
    return sorted(rows, key=lambda r: (r.first_seen, r.story_id)), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.tasks.coverage_labels")
    ap.add_argument("--start", type=date.fromisoformat, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    ap.add_argument("--beat", default="ai")
    ap.add_argument("--target-per-day", type=float, default=12.0)
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    a = ap.parse_args(argv)
    rows, report = build(a.start, a.end, a.beat, a.target_per_day)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = a.out / f"coverage_{a.beat}_{a.start}_{a.end}"
    stem.with_suffix(".jsonl").write_text("".join(r.model_dump_json() + "\n" for r in rows))
    stem.with_suffix(".report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
    top = sorted((r for r in rows if r.important_cov), key=lambda r: -r.n_domains_14d)[:15]
    for r in top:
        print(f"{r.n_domains_14d:3d}  {r.first_seen:%m-%d}  {r.title[:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
