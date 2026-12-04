"""Build the importance labelling batch (L-importance) for Kate: validates the T1 importance labels.

    python -m eval.labels.final.build_importance [--n 50]

The T1 metric "importance recall" uses hindsight coverage labels (`eval/tasks/coverage_labels.py`): a
story is important if >= k distinct outlets cover it (clusters linked within 48 h), k = 2 for the AI
beat. This batch samples stories first seen on the T1 days (AI beat, Nov 24-29) from
`coverage_ai_2026-11-16_2026-11-29.jsonl`, stratified by outlet count so that coverage-important and
not-important stories are balanced and the threshold neighbourhood (1, 2, 3 outlets) is well covered,
which lets `eval/analysis/importance_agreement.py` compare k = 1..4. Within a stratum, stories are spread
over the six days round-robin. Shown blind: one headline, one outlet (the earliest), the date and a
snippet; never the outlet count or the label (those sit in `_hidden`).

Writes `items_importance.jsonl` next to this file. No model calls; fixed seed.

The older `eval/labels/items_L1.jsonl` was not reused: only 13 of its 50 stories are from the T1 days,
it has no snippets, and it was stratified on a different label build.
"""

from __future__ import annotations

import argparse
import html
import json
import random
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from eval.tasks.coverage_labels import _SUFFIX, DAYS_DIR, load_window, outlet_domain

OUT = Path(__file__).resolve().parent
LABELS = Path("eval/labels/coverage_ai_2026-11-16_2026-11-29.jsonl")
T1_DAYS = [date(2026, 11, d) for d in range(24, 30)]
SEED = 20261204
# Outlet-count strata (n = distinct non-aggregator outlets) and how many stories to draw from each.
# With k = 2: 26 important, 24 not. n=3 and n>=4 are small populations (6 and 9 on these days).
STRATA = {"0": 8, "1": 16, "2": 12, "3": 6, "4+": 8}


def stratum(n: int) -> str:
    return "4+" if n >= 4 else str(n)


def clean(t: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(t or "")).strip()


def snippet_for(obs: list[Any], title: str) -> str:
    """First observation's snippet that adds something beyond the headline (Google News snippets are
    just 'title outlet'), cut to ~260 characters at a word boundary."""
    for o in obs:
        s = clean(o.snippet or (o.extra or {}).get("summary") or "")
        if not s or s.lower().startswith(clean(o.title).lower()[:40]):
            continue
        if len(s) > 260:
            s = s[:260].rsplit(" ", 1)[0] + " …"
        return s
    return ""


def outlet_name(o: Any) -> str:
    ex = o.extra or {}
    if ex.get("outlet"):
        return clean(ex["outlet"])
    return outlet_domain(o) or o.source_id


def build(n_scale: float = 1.0) -> list[dict[str, Any]]:
    rows = [json.loads(line) for line in LABELS.read_text().splitlines() if line]
    days = {d.isoformat() for d in T1_DAYS}
    rows = [r for r in rows if r["first_seen"][:10] in days]
    obs = load_window(DAYS_DIR, date(2026, 11, 16), date(2026, 11, 29), "ai")
    by_url = {o.url: o for o in obs}

    rng = random.Random(SEED)
    pools: dict[str, dict[str, list[dict[str, Any]]]] = defaultdict(lambda: defaultdict(list))
    for r in sorted(rows, key=lambda r: r["story_id"]):
        pools[stratum(r["n_domains_14d"])][r["first_seen"][:10]].append(r)
    chosen: list[dict[str, Any]] = []
    for s, want in STRATA.items():
        want = round(want * n_scale)
        per_day = {d: rng.sample(v, len(v)) for d, v in sorted(pools[s].items())}
        picked: list[dict[str, Any]] = []
        while len(picked) < want and any(per_day.values()):
            for d in sorted(per_day, key=lambda _: rng.random()):
                if per_day[d] and len(picked) < want:
                    r = per_day[d].pop()
                    members = sorted(
                        (by_url[u] for u in r["urls"] if u in by_url), key=lambda o: o.observed_at
                    )
                    if not members:
                        continue
                    picked.append((r, members))  # type: ignore[arg-type]
        chosen.extend(picked)  # type: ignore[arg-type]

    items = []
    for r, members in chosen:  # type: ignore[misc]
        first = members[0]
        title = clean(_SUFFIX.sub("", first.title)) if "news.google." in first.url else clean(first.title)
        items.append(
            {
                "item_id": f"imp:{r['story_id']}",
                "story_id": r["story_id"],
                "date": r["first_seen"][:10],
                "headline": title,
                "outlet": outlet_name(first),
                "summary": snippet_for(members, title),
                "url": first.url,
                # hidden from the labeller (blind); for analysis only
                "_hidden": {
                    "n_domains": r["n_domains_14d"],
                    "important_cov": r["important_cov"],
                    "stratum": stratum(r["n_domains_14d"]),
                    "first_seen": r["first_seen"],
                },
            }
        )
    order = list(range(1, len(items) + 1))
    random.Random(SEED + 1).shuffle(order)
    for it, o in zip(items, order, strict=True):
        it["display_order"] = o
    return sorted(items, key=lambda it: it["display_order"])


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.labels.final.build_importance")
    ap.add_argument("--out", type=Path, default=OUT / "items_importance.jsonl")
    a = ap.parse_args(argv)
    items = build()
    a.out.write_text("".join(json.dumps(it, ensure_ascii=False) + "\n" for it in items))
    from collections import Counter

    print(f"{len(items)} items -> {a.out}")
    print("strata:", dict(Counter(it["_hidden"]["stratum"] for it in items)))
    print("days:", dict(sorted(Counter(it["date"] for it in items).items())))
    print("important (k=2):", sum(it["_hidden"]["important_cov"] for it in items))
    print("with snippet:", sum(bool(it["summary"]) for it in items))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
