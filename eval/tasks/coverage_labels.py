"""Hindsight importance labels for the collected evaluation days (EP-10, docs/eval-plan.md).

The editor newsroom has no clustering, so stories are grouped here, offline, from the collected
observations (`eval/days/<day>/<beat>/`): titles are compared with rapidfuzz (token-sort ratio, after
removing a trailing " - Outlet") and linked when similar enough and first published within
`link_hours` of each other; connected groups are stories. Outlet of an item: for Google News items the
publisher (`extra.outlet_url`), otherwise the item's own domain. Then k is fixed (`--k`) or
`eval.tasks.hindsight` calibrates it so about `target_per_day` stories a day are important.

Two rules (`--rule`):

- **v1** (the original; `coverage_ai_<start>_<end>.jsonl`): coverage = distinct outlet domains minus
  aggregators; titles linked at token-sort ≥ 72.
- **v2** (default; `coverage_ai_<start>_<end>_v2.jsonl`): coverage = distinct **independent
  publishers**. Kate's importance tiers showed that most 2-outlet stories she skipped were one article
  counted twice (`eval/labels/final/importance_skip_analysis.md`), so v2 changes three things, each a
  fixed rule stated here (none tuned item by item to her labels):
  1. *Syndicator hosts do not count* (`SYNDICATOR_DOMAINS`: Yahoo, MSN, AOL, ...). They mostly
     republish partner articles (Motley Fool, Bloomberg, Axios, press releases) and Google News gives
     no byline to tell their own pieces apart, so they are treated like aggregators.
  2. *Copies count once.* Within a story, items from different hosts whose titles are near-identical
     (`same_article`: normalised `fuzz.ratio` ≥ `COPY_RATIO` = 90, or one title a prefix of at least
     25 characters of the other, which catches truncated scraper copies and "Title | Section | Site"
     suffixes) are one publisher: wire copies (AP on PBS, Reuters on the Times of India), Motley Fool
     on the Globe and Mail, scraper blogs. Google News items carry no byline, so the title is the only
     evidence of a copy. A rewrite that credits another outlet ("..., FT reports") is a separate
     article, i.e. an independent decision to cover the story, and still counts.
  3. *Tighter clustering.* Two titles link only if they also share ≥ `MIN_SHARED` = 2 distinctive words
     (`distinctive_words`: no stop words, beat words such as "artificial intelligence", stock-picking
     filler, months or weekdays). Token-sort ≥ 72 alone merged different articles that share a
     template ("The Expansion Of State Artificial Intelligence Laws" + "The Human Limitation of
     Artificial Intelligence"; three different Motley Fool "Prediction: ... Anthropic's Stock Price"
     pieces).
  Clusters only split and publishers ≤ domains, so a story's v2 count never exceeds its v1 count.

Labels only, never agent inputs. Biases (state in the report): rebuilt days come mostly from Google
News (≤ 100 items per query), so "coverage" is coverage as Google News indexes it now; outlets' own
feeds add one domain each.

    python -m eval.tasks.coverage_labels --start 2026-11-16 --end 2026-12-01 --beat ai --rule v2 --k 2
"""

from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

from app.contracts.sources import HeadlineObservation
from eval.tasks.hindsight import AGGREGATOR_DOMAINS, LabelRow, calibrate_k, domain

DAYS_DIR = Path("eval/days")
OUT_DIR = Path("eval/labels")
_SUFFIX = re.compile(r"\s+[-–—|]\s+[^-–—|]{2,60}$")
RULES = ("v1", "v2")

# v2: hosts that mostly republish other publishers' articles (registrable domains, see `domain`).
SYNDICATOR_DOMAINS = {
    "yahoo.com",  # finance / news / tech.yahoo.com: Motley Fool, Bloomberg, Axios, press releases
    "msn.com",
    "aol.com",
    "newsbreak.com",
    "inkl.com",
    "flipboard.com",
    "smartnews.com",
    "ground.news",
}
COPY_RATIO = 90.0  # normalised fuzz.ratio at or above which two titles are one article
COPY_PREFIX_CHARS = 25
MIN_SHARED = 2  # distinctive words two linked titles must share (v2)
_QUOTES = str.maketrans({"’": "'", "‘": "'", "`": "'", "´": "'", "“": '"', "”": '"'})
_STOP = set(
    "a an the and or but nor of to in on at for with from by as into onto over under after before amid "
    "about than then this that these those it its is are was were be been being am will would can "
    "could may might should must shall do does did done has have had having not no yes so if up down out "
    "off just now still also all any some more most less new what why how who whom which when where "
    "here there their they them we our us you your i i'd i'm my me he she his her him says said "
    "say saying vs via per".split()
)
_BEAT = {"ai", "artificial", "intelligence", "generative", "genai"}
_FILLER = set(
    "stock stocks share shares buy buying sell selling prediction predictions price prices investor "
    "investors invest investing hint top best biggest cheap incredibly right forever opinion exclusive "
    "report reports update live watch analysis today week weeks year years month months day days next "
    "end time".split()
)
_DATES = set(
    "january february march april may june july august september october november december jan feb mar "
    "apr jun jul aug sep sept oct nov dec monday tuesday wednesday thursday friday saturday sunday".split()
)
GENERIC_WORDS = _STOP | _BEAT | _FILLER | _DATES


def clean_title(t: str) -> str:
    return _SUFFIX.sub("", t).strip().lower()


def outlet_domain(o: HeadlineObservation) -> str:
    url = (o.extra or {}).get("outlet_url") if "news.google." in o.url else None
    return domain(url or o.url)


# -- v2 rule pieces ------------------------------------------------------------------------------------


def norm_title(t: str) -> str:
    """Lower-case title without the " - Outlet" suffix, quotes unified, apostrophes, punctuation and a
    trailing ellipsis removed, whitespace collapsed: the form `same_article` compares."""
    t = clean_title(html.unescape(t or "")).translate(_QUOTES)
    t = re.sub(r"(\.\.\.|…)\s*$", "", t)
    t = re.sub(r"[^a-z0-9$%]+", " ", t.replace("'", ""))
    return re.sub(r"\s+", " ", t).strip()


def same_article(a: str, b: str) -> bool:
    """Two titles are copies of one article (v2 rule 2): normalised `fuzz.ratio` ≥ COPY_RATIO, or the
    shorter normalised title (≥ COPY_PREFIX_CHARS characters) is a prefix of the longer."""
    from rapidfuzz import fuzz

    na, nb = norm_title(a), norm_title(b)
    if not na or not nb:
        return False
    short, long_ = sorted((na, nb), key=len)
    if len(short) >= COPY_PREFIX_CHARS and long_.startswith(short):
        return True
    return fuzz.ratio(na, nb) >= COPY_RATIO


def distinctive_words(t: str) -> set[str]:
    """Words of a title that can identify a story (v2 rule 3): no stop words, beat words, stock-picking
    filler, months, weekdays or one-character tokens; possessive 's dropped; hyphens split."""
    t = clean_title(html.unescape(t or "")).translate(_QUOTES)
    out = set()
    for w in re.findall(r"[a-z0-9]+(?:[.'][a-z0-9]+)*", t):
        w = w.removesuffix("'s")
        if len(w) > 1 and w not in GENERIC_WORDS:
            out.add(w)
    return out


def count_publishers(group: Sequence[HeadlineObservation]) -> list[str]:
    """Independent publishers of one story (v2), one host each, sorted. Aggregator and syndicator hosts
    are dropped; hosts whose items are copies of one article (`same_article`) are merged into one
    publisher (named by the alphabetically first host)."""
    items = [
        (h, o)
        for o in group
        if (h := outlet_domain(o)) and h not in AGGREGATOR_DOMAINS and h not in SYNDICATOR_DOMAINS
    ]
    parent = {h: h for h, _ in items}

    def find(h: str) -> str:
        while parent[h] != h:
            parent[h] = parent[parent[h]]
            h = parent[h]
        return h

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[max(ra, rb)] = min(ra, rb)

    for i, (ha, oa) in enumerate(items):
        for hb, ob in items[i + 1 :]:
            if hb != ha and find(ha) != find(hb) and same_article(oa.title, ob.title):
                union(ha, hb)
    return sorted({find(h) for h in parent})


# -- loading and clustering ----------------------------------------------------------------------------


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
    """Union of pairs with token-sort similarity ≥ `threshold` published within `link_hours` that share
    at least `min_shared` distinctive words (`distinctive_words`; 0 = the v1 rule, no such check)."""

    def __init__(self, threshold: float = 72.0, link_hours: float = 48.0, min_shared: int = 0):
        self.threshold = threshold
        self.link_hours = link_hours
        self.min_shared = min_shared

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
        words = [distinctive_words(o.title) for o in items] if self.min_shared else []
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
                    and (not self.min_shared or len(words[i] & words[j]) >= self.min_shared)
                ):
                    a, b = find(i), find(j)
                    if a != b:
                        parent[b] = a
        groups: dict[int, list[int]] = {}
        for i in range(n):
            groups.setdefault(find(i), []).append(i)
        return list(groups.values())


# -- labels --------------------------------------------------------------------------------------------


def story_label_rows(obs: Sequence[HeadlineObservation], rule: str = "v2") -> list[LabelRow]:
    """One row per story. `n_domains_14d` is the coverage count the graders read: distinct outlet
    domains (v1) or independent publishers (v2; then `n_domains_raw` keeps the domain count of the
    same cluster and `publishers` the publisher hosts)."""
    if rule not in RULES:
        raise ValueError(f"unknown rule {rule!r}")
    groups = TitleClusterer(min_shared=MIN_SHARED if rule == "v2" else 0).cluster(obs)
    rows = []
    for members in groups:
        g = sorted((obs[i] for i in members), key=lambda o: o.observed_at)
        outlets = {outlet_domain(o) for o in g} - AGGREGATOR_DOMAINS
        urls = sorted({o.url for o in g})
        pubs = count_publishers(g) if rule == "v2" else None
        rows.append(
            LabelRow(
                story_id="hs-" + hashlib.sha256("\n".join(urls).encode()).hexdigest()[:12],
                first_seen=g[0].observed_at,
                title=g[0].title,
                urls=urls,
                n_domains_14d=len(pubs) if pubs is not None else len(outlets),
                max_hn_points_final=None,
                n_domains_raw=len(outlets) if pubs is not None else None,
                publishers=pubs or [],
            )
        )
    return rows


def build(
    start: date,
    end: date,
    beat: str = "ai",
    target_per_day: float = 12.0,
    days_dir: Path = DAYS_DIR,
    rule: str = "v2",
    k: int | None = None,
) -> tuple[list[LabelRow], dict]:
    obs = load_window(days_dir, start, end, beat)
    rows = [r for r in story_label_rows(obs, rule) if start <= r.first_seen.date() <= end]
    days = (end - start).days + 1
    k = k if k is not None else calibrate_k(rows, target_per_day, days)
    for r in rows:
        r.important_cov = r.n_domains_14d >= k
    day_keys = sorted({r.first_seen.date().isoformat() for r in rows})

    def per_day_at(kk: int) -> dict[str, int]:
        c = Counter(r.first_seen.date().isoformat() for r in rows if r.n_domains_14d >= kk)
        return {d: c[d] for d in day_keys}

    per_day = {d: n for d, n in per_day_at(k).items() if n}
    report = {
        "window": [start.isoformat(), end.isoformat()],
        "beat": beat,
        "rule": rule,
        "observations": len(obs),
        "stories": len(rows),
        "k": k,
        "target_per_day": target_per_day,
        "important_per_day": per_day,
        "important_total": sum(per_day.values()),
        "stories_per_day_by_k": {kk: per_day_at(kk) for kk in (1, 2, 3, 4)},
    }
    return sorted(rows, key=lambda r: (r.first_seen, r.story_id)), report


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.tasks.coverage_labels")
    ap.add_argument("--start", type=date.fromisoformat, required=True)
    ap.add_argument("--end", type=date.fromisoformat, required=True)
    ap.add_argument("--beat", default="ai")
    ap.add_argument("--target-per-day", type=float, default=12.0)
    ap.add_argument("--rule", choices=RULES, default="v2")
    ap.add_argument("--k", type=int, default=None, help="fix k instead of calibrating to --target-per-day")
    ap.add_argument("--out", type=Path, default=OUT_DIR)
    a = ap.parse_args(argv)
    rows, report = build(a.start, a.end, a.beat, a.target_per_day, rule=a.rule, k=a.k)
    a.out.mkdir(parents=True, exist_ok=True)
    stem = f"coverage_{a.beat}_{a.start}_{a.end}" + ("" if a.rule == "v1" else f"_{a.rule}")
    (a.out / f"{stem}.jsonl").write_text("".join(r.model_dump_json() + "\n" for r in rows))
    (a.out / f"{stem}.report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "stories_per_day_by_k"}, indent=1))
    top = sorted((r for r in rows if r.important_cov), key=lambda r: -r.n_domains_14d)[:15]
    for r in top:
        print(f"{r.n_domains_14d:3d}  {r.first_seen:%m-%d}  {r.title[:100]}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
