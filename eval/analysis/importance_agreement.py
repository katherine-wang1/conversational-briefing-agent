"""Agreement between Kate's per-day importance tiers and the hindsight coverage labels (validates T1's
"importance recall"; batch built by `eval/labels/final/build_importance.py`).

    .venv/bin/python -m eval.analysis.importance_agreement \
        [--labels eval/labels/final/labels_importance_kate.jsonl] \
        [--digests eval/runs/final-full-digests/digests] \
        [--out eval/labels/final/importance_agreement.md]

Kate sorted each T1 day's stories into Top / Worth hearing / Skip (and optionally ordered Top).
`--labels`: the page's db rows of collection `ranking` (one document per day, as stored or wrapped as
`{id|key, data|value: {...}}`), or the page's "Download (JSON)" backup `{exported_at, days: [...]}`.

Reported per day and pooled:
- coverage-important (n_domains >= k, k = 1..4; T1 uses k = 2) against Kate's Top and Top+Worth:
  precision, recall, F1, κ, on the shown rows; plus recall weighted to the day's population (each
  sampled n = 1 row stands for `_hidden.weight` n = 1 stories of that day; 0-outlet stories were not
  shown and are not counted);
- the rule "top N by outlet count" (ties at the cut split pro rata) against Top, N = 3, 5, 8, 10;
- Spearman ρ and Kendall τ-b between outlet count and Kate's tier (Top 3, Worth 2, Skip 1);
- a recommendation: the k or top-N rule with the best pooled F1 against Top.
With `--coverage FILE` (e.g. the v2 labels, `coverage_ai_2026-11-16_2026-12-01_v2.jsonl`) each row's
outlet count is recomputed from that file (`recount`: the story holding the URL Kate was shown; for the
five hand-merged rows, the max over the stories holding any of the row's URLs), the report is written
for the new counts, and a before / after table (the items' own counts vs the new ones) and the
important stories per day by k over the whole label window are added. The sample stays valid: v2 counts
never exceed v1 counts, so every v2-important story was among the census of v1-important rows.
Dec 1 (`--live-days`, the one live-collected day) is the out-of-sample check of the v2 rule (designed on
Nov 24-29); its rows were selected with the v2 labels while the six T1 days' rows came from v1. So the
items' own counts are not one rule: the v1 view recounts the live day's rows from the v1 file
(`--v1-coverage`), and `--coverage` recounts every row. Each report adds a section "In-sample vs
out-of-sample" with the main numbers for the T1 days, for the live day alone and pooled over all days
(with `--coverage`, before (v1) and after (the given file)). Under v1 the live day is not a census of
its v1-important stories (some are v2 1-outlet stories, shown only if sampled), so its v1 recall is
an upper bound.
If newsroom digests for the T1 days exist (`<digests>/<date>_ai.json`, written by the final suite), the
editor's ranking is compared too: rows matched to digest entries by URL; precision/recall of "in the
digest" and of the editor's top 5 against Top, and ρ between editor importance (0 if absent) and tier.
"""

from __future__ import annotations

import argparse
import json
import math
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from eval.labeling.store import cohen_kappa

FINAL = Path("eval/labels/final")
ITEMS = FINAL / "items_importance_days.jsonl"
LABELS = FINAL / "labels_importance_kate.jsonl"
V1_COVERAGE = Path("eval/labels/coverage_ai_2026-11-16_2026-12-01.jsonl")
LIVE_DAYS = ("2026-12-01",)
DIGESTS = Path("eval/runs/final-full-digests/digests")
KS = (1, 2, 3, 4)
TOP_NS = (3, 5, 8, 10)
TIERS = ("top", "worth", "skip")
SCORE = {"top": 3, "worth": 2, "skip": 1}

Tiers = dict[str, str]  # item_id -> tier


# -- loading -------------------------------------------------------------------------------------------


def read_rows(path: Path) -> list[dict[str, Any]]:
    txt = path.read_text().strip()
    try:
        d = json.loads(txt)  # a JSON array, or the page's download backup
        return d if isinstance(d, list) else [d]
    except json.JSONDecodeError:
        return [json.loads(line) for line in txt.splitlines() if line.strip()]


def _unwrap(rows: Iterable[dict]) -> Iterable[dict]:
    for r in rows:
        if isinstance(r.get("days"), list):  # the page's download backup
            yield from _unwrap(r["days"])
            continue
        for k in ("data", "value", "doc", "document"):
            if isinstance(r.get(k), dict) and "tiers" not in r:
                inner = dict(r[k])
                inner.setdefault("date", str(r.get("id") or r.get("key") or "").rsplit("/", 1)[-1])
                yield inner
                break
        else:
            yield r


def load_kate(
    rows: Iterable[dict], items: Mapping[str, dict]
) -> tuple[Tiers, dict[str, list[str]], list[str]]:
    """(tier per item, Top order per day, problems). A story in another day's row is a problem."""
    tiers: Tiers = {}
    order: dict[str, list[str]] = {}
    problems: list[str] = []
    for r in _unwrap(rows):
        day = str(r.get("date") or "")
        for iid, t in (r.get("tiers") or {}).items():
            if iid not in items:
                problems.append(f"{day}: unknown item {iid!r} skipped")
            elif items[iid]["date"] != day:
                problems.append(f"{day}: item {iid} belongs to {items[iid]['date']}, skipped")
            elif t not in TIERS:
                problems.append(f"{iid}: unknown tier {t!r} skipped")
            else:
                tiers[iid] = t
        top = [i for i in r.get("top_order") or [] if tiers.get(i) == "top"]
        if top:
            order[day] = top
    return tiers, order, problems


def recount(items: Mapping[str, dict], rows: Sequence[dict]) -> dict[str, dict]:
    """Items with `_hidden.n_domains` / `important_cov` (k = 2) recomputed from coverage label rows.
    Kept: `_hidden.n_domains_before`. A row whose URL is in no label story gets 0."""
    by_url = {u: r for r in rows for u in r["urls"]}
    out = {}
    for iid, it in items.items():
        h = dict(it["_hidden"])
        if len(h.get("story_ids") or []) > 1:  # hand-merged row: one story split by the clusterer
            urls = h.get("urls") or [it["url"]]
        else:
            urls = [it["url"]]
        n = max((by_url[u]["n_domains_14d"] for u in urls if u in by_url), default=0)
        h["n_domains_before"] = h["n_domains"]
        h["n_domains"] = n
        h["important_cov"] = n >= 2
        out[iid] = {**it, "_hidden": h}
    return out


def stories_per_day(rows: Sequence[dict], ks: Sequence[int] = KS) -> dict[int, dict[str, int]]:
    """Important stories per first-seen day for each k (all stories in the label file)."""
    days = sorted({r["first_seen"][:10] for r in rows})
    out: dict[int, dict[str, int]] = {}
    for k in ks:
        c = Counter(r["first_seen"][:10] for r in rows if r["n_domains_14d"] >= k)
        out[k] = {d: c[d] for d in days}
    return out


# -- statistics ----------------------------------------------------------------------------------------


def _ranks(xs: Sequence[float]) -> list[float]:
    idx = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(idx):
        j = i
        while j + 1 < len(idx) and xs[idx[j + 1]] == xs[idx[i]]:
            j += 1
        for m in range(i, j + 1):
            r[idx[m]] = (i + j) / 2 + 1
        i = j + 1
    return r


def _pearson(a: Sequence[float], b: Sequence[float]) -> float | None:
    n = len(a)
    if n < 3:
        return None
    ma, mb = sum(a) / n, sum(b) / n
    va = sum((x - ma) ** 2 for x in a)
    vb = sum((y - mb) ** 2 for y in b)
    if not va or not vb:
        return None
    return sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True)) / math.sqrt(va * vb)


def spearman(a: Sequence[float], b: Sequence[float]) -> float | None:
    return _pearson(_ranks(a), _ranks(b))


def kendall_tau_b(a: Sequence[float], b: Sequence[float]) -> float | None:
    n = len(a)
    if n < 3:
        return None
    conc = disc = ta = tb = 0
    for i in range(n):
        for j in range(i + 1, n):
            da, dbb = a[i] - a[j], b[i] - b[j]
            if da == 0 and dbb == 0:
                continue
            if da == 0:
                ta += 1
            elif dbb == 0:
                tb += 1
            elif (da > 0) == (dbb > 0):
                conc += 1
            else:
                disc += 1
    den = math.sqrt((conc + disc + ta) * (conc + disc + tb))
    return (conc - disc) / den if den else None


def prf(pred: Mapping[str, float], gold: Mapping[str, bool], w: Mapping[str, float] | None = None) -> dict:
    """pred: item -> share selected (0..1, fractional for ties), gold: item -> Kate positive.
    With weights, each row counts w[i] times (population estimate)."""
    w = w or {}
    tp = sum(pred[i] * w.get(i, 1.0) for i in gold if gold[i])
    fp = sum(pred[i] * w.get(i, 1.0) for i in gold if not gold[i])
    fn = sum((1 - pred[i]) * w.get(i, 1.0) for i in gold if gold[i])
    p = tp / (tp + fp) if tp + fp else None
    r = tp / (tp + fn) if tp + fn else None
    f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
    return {"precision": p, "recall": r, "f1": f, "tp": tp, "fp": fp, "fn": fn}


def top_n_pred(ids: Sequence[str], n_dom: Mapping[str, int], n: int) -> dict[str, float]:
    """Top n rows of one day by outlet count; rows tied at the cut get a pro-rata share."""
    vals = sorted((n_dom[i] for i in ids), reverse=True)
    if n >= len(vals):
        return {i: 1.0 for i in ids}
    cut = vals[n - 1]
    above = sum(v > cut for v in vals)
    tied = sum(v == cut for v in vals)
    share = (n - above) / tied
    return {i: 1.0 if n_dom[i] > cut else share if n_dom[i] == cut else 0.0 for i in ids}


def _kappa(pred: Mapping[str, float], gold: Mapping[str, bool]) -> float | None:
    keys = sorted(gold)
    if len(keys) < 2:
        return None
    a = [str(pred[i] >= 0.5) for i in keys]
    b = [str(gold[i]) for i in keys]
    return cohen_kappa(a, b, categories=["True", "False"])


def day_stats(ids: Sequence[str], items: Mapping[str, dict], tiers: Tiers) -> dict[str, Any]:
    ids = [i for i in ids if i in tiers]
    n_dom = {i: items[i]["_hidden"]["n_domains"] for i in ids}
    w = {i: float(items[i]["_hidden"].get("weight", 1.0)) for i in ids}
    gold = {"top": {i: tiers[i] == "top" for i in ids}, "top_worth": {i: tiers[i] != "skip" for i in ids}}
    out: dict[str, Any] = {"n": len(ids), "tiers": dict(Counter(tiers[i] for i in ids)), "k": {}, "top_n": {}}
    for k in KS:
        pred = {i: float(n_dom[i] >= k) for i in ids}
        out["k"][k] = {
            g: {
                **prf(pred, gold[g]),
                "kappa": _kappa(pred, gold[g]),
                "recall_pop": prf(pred, gold[g], w)["recall"],
            }
            for g in gold
        }
    for n in TOP_NS:
        pred = top_n_pred(ids, n_dom, n) if ids else {}
        out["top_n"][n] = {g: prf(pred, gold[g]) for g in gold}
    xs = [float(n_dom[i]) for i in ids]
    ys = [float(SCORE[tiers[i]]) for i in ids]
    out["spearman"] = spearman(xs, ys)
    out["kendall"] = kendall_tau_b(xs, ys)
    return out


def pooled(per_day: Mapping[str, dict]) -> dict[str, Any]:
    """Sum tp/fp/fn over days (top-N rules are per day, so they pool this way too)."""

    def add(parts: Iterable[dict]) -> dict:
        path = list(parts)
        tp = sum(x["tp"] for x in path)
        fp = sum(x["fp"] for x in path)
        fn = sum(x["fn"] for x in path)
        p = tp / (tp + fp) if tp + fp else None
        r = tp / (tp + fn) if tp + fn else None
        f = 2 * p * r / (p + r) if p and r else (0.0 if p is not None and r is not None else None)
        return {"precision": p, "recall": r, "f1": f, "tp": tp, "fp": fp, "fn": fn}

    days = [d for d in per_day.values() if d["n"]]
    out: dict[str, Any] = {"k": {}, "top_n": {}}
    for k in KS:
        out["k"][k] = {g: add(d["k"][k][g] for d in days) for g in ("top", "top_worth")}
    for n in TOP_NS:
        out["top_n"][n] = {g: add(d["top_n"][n][g] for d in days) for g in ("top", "top_worth")}
    return out


def pooled_population_recall(
    ids_by_day: Mapping[str, Sequence[str]], items: Mapping, tiers: Tiers, k: int, g: str
):
    tp = fn = 0.0
    for ids in ids_by_day.values():
        for i in ids:
            if i not in tiers or not (tiers[i] == "top" if g == "top" else tiers[i] != "skip"):
                continue
            w = float(items[i]["_hidden"].get("weight", 1.0))
            if items[i]["_hidden"]["n_domains"] >= k:
                tp += w
            else:
                fn += w
    return tp / (tp + fn) if tp + fn else None


def recommend(pool: Mapping[str, Any]) -> tuple[str, float | None]:
    cands = [(f"k = {k}", pool["k"][k]["top"]["f1"]) for k in KS] + [
        (f"top {n} by outlet count", pool["top_n"][n]["top"]["f1"]) for n in TOP_NS
    ]
    cands = [c for c in cands if c[1] is not None]
    return max(cands, key=lambda c: c[1]) if cands else ("–", None)


# -- newsroom ------------------------------------------------------------------------------------------


def load_digest_ranks(digests: Path, day: str, items: Mapping[str, dict], ids: Sequence[str]) -> dict | None:
    """item_id -> (editor importance, editor rank) for rows matched by URL to the day's digest."""
    p = digests / f"{day}_ai.json"
    if not p.exists():
        return None
    entries = json.loads(p.read_text()).get("entries", [])
    ranked = sorted(entries, key=lambda e: -float(e.get("importance") or 0))
    out: dict[str, tuple[float, int]] = {}
    for rank, e in enumerate(ranked, 1):
        urls = set(e.get("urls") or [])
        for i in ids:
            if i not in out and urls & set(items[i]["_hidden"].get("urls") or []):
                out[i] = (float(e.get("importance") or 0), rank)
    return out


def newsroom_stats(ids: Sequence[str], tiers: Tiers, ed: Mapping[str, tuple[float, int]]) -> dict[str, Any]:
    ids = [i for i in ids if i in tiers]
    gold = {i: tiers[i] == "top" for i in ids}
    in_dig = {i: float(i in ed) for i in ids}
    top5 = {i: float(i in ed and ed[i][1] <= 5) for i in ids}
    imp = [ed[i][0] if i in ed else 0.0 for i in ids]
    sc = [float(SCORE[tiers[i]]) for i in ids]
    return {
        "matched": len([i for i in ids if i in ed]),
        "in_digest_vs_top": prf(in_dig, gold),
        "editor_top5_vs_top": prf(top5, gold),
        "spearman_importance_tier": spearman(imp, sc),
    }


# -- report --------------------------------------------------------------------------------------------


def _f(x: float | None) -> str:
    return "–" if x is None else f"{x:.2f}"


def report(
    tiers: Tiers,
    order: Mapping[str, list[str]],
    items: Mapping[str, dict],
    digests: Path | None = None,
) -> tuple[str, dict[str, Any]]:
    ids_by_day: dict[str, list[str]] = {}
    for iid, it in sorted(items.items(), key=lambda kv: (kv[1]["date"], kv[1].get("day_order", 0))):
        ids_by_day.setdefault(it["date"], []).append(iid)
    done = {d: ids for d, ids in ids_by_day.items() if any(i in tiers for i in ids)}
    per_day = {d: day_stats(ids, items, tiers) for d, ids in done.items()}
    pool = pooled(per_day)
    all_ids = [i for ids in done.values() for i in ids if i in tiers]
    xs = [float(items[i]["_hidden"]["n_domains"]) for i in all_ids]
    ys = [float(SCORE[tiers[i]]) for i in all_ids]
    pool["spearman"], pool["kendall"] = spearman(xs, ys), kendall_tau_b(xs, ys)
    for k in KS:
        for g in ("top", "top_worth"):
            pool["k"][k][g]["recall_pop"] = pooled_population_recall(done, items, tiers, k, g)
    best, best_f1 = recommend(pool)

    lines = [
        "# Importance tiers vs coverage labels",
        "",
        f"Kate ranked {len(done)} of {len(ids_by_day)} days ({len(all_ids)} stories: "
        + ", ".join(f"{t} {sum(tiers[i] == t for i in all_ids)}" for t in TIERS)
        + "). Coverage label: important if ≥ k distinct outlets (T1 uses k = 2). Every coverage-important "
        "story of a day was shown, plus a sample of 1-outlet stories.",
        "",
        "## Per day",
        "",
        "| day | shown | sorted | Top | Worth | Skip | cov. important (k=2) "
        "| P vs Top | R vs Top | ρ | τ-b |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for d, ids in ids_by_day.items():
        if d not in per_day:
            lines.append(f"| {d} | {len(ids)} | 0 | | | | | | | | |")
            continue
        s = per_day[d]
        t = s["tiers"]
        k2 = s["k"][2]["top"]
        n_imp = sum(items[i]["_hidden"]["important_cov"] for i in ids)
        lines.append(
            f"| {d} | {len(ids)} | {s['n']} | {t.get('top', 0)} | {t.get('worth', 0)} | {t.get('skip', 0)} | "
            f"{n_imp} | {_f(k2['precision'])} | {_f(k2['recall'])} | "
            f"{_f(s['spearman'])} | {_f(s['kendall'])} |"
        )
    lines += [
        "",
        "## Pooled: coverage rule vs Kate",
        "",
        "Recall (pop.) weights each shown 1-outlet story by the number of 1-outlet stories it stands for "
        "that day, so it estimates recall over all ≥1-outlet stories, not just the shown ones.",
        "",
        "| rule | vs | precision | recall | recall (pop.) | F1 |",
        "|---|---|---|---|---|---|",
    ]
    for k in KS:
        for g, lab in (("top", "Top"), ("top_worth", "Top+Worth")):
            r = pool["k"][k][g]
            lines.append(
                f"| ≥ {k} outlets | {lab} | {_f(r['precision'])} | {_f(r['recall'])} | "
                f"{_f(r['recall_pop'])} | {_f(r['f1'])} |"
            )
    for n in TOP_NS:
        for g, lab in (("top", "Top"), ("top_worth", "Top+Worth")):
            r = pool["top_n"][n][g]
            lines.append(
                f"| top {n} by outlets / day | {lab} | {_f(r['precision'])} | {_f(r['recall'])} | – "
                f"| {_f(r['f1'])} |"
            )
    lines += [
        "",
        f"Rank correlation, outlet count vs tier (Top 3, Worth 2, Skip 1), pooled: Spearman ρ = "
        f"{_f(pool['spearman'])}, Kendall τ-b = {_f(pool['kendall'])}.",
        "",
        f"**Recommendation:** {best} matches Kate's Top tier best (pooled F1 {_f(best_f1)}).",
        "",
        "## Kate's tier by outlet count",
        "",
        "| outlets | shown | Top | Worth | Skip | Top share |",
        "|---|---|---|---|---|---|",
    ]
    by_n: dict[str, list[str]] = {}
    for i in all_ids:
        n = items[i]["_hidden"]["n_domains"]
        by_n.setdefault("4+" if n >= 4 else str(n), []).append(i)
    for b in sorted(by_n):
        c = Counter(tiers[i] for i in by_n[b])
        lines.append(
            f"| {b} | {len(by_n[b])} | {c['top']} | {c['worth']} | {c['skip']} | "
            f"{_f(c['top'] / len(by_n[b]))} |"
        )
    if order:
        ords = []
        for o in order.values():
            if len(o) >= 3:
                ords.append(
                    spearman(
                        [float(-p) for p in range(len(o))],
                        [float(items[i]["_hidden"]["n_domains"]) for i in o],
                    )
                )
        ords = [x for x in ords if x is not None]
        if ords:
            lines += [
                "",
                f"Within Top, Kate's order vs outlet count: mean Spearman ρ {_f(sum(ords) / len(ords))} over "
                f"{len(ords)} days with ≥ 3 Top stories.",
            ]
    news: dict[str, Any] = {}
    if digests is not None:
        for d, ids in done.items():
            ed = load_digest_ranks(digests, d, items, ids)
            if ed is not None:
                news[d] = newsroom_stats(ids, tiers, ed)
        lines += ["", "## Newsroom editor vs Kate", ""]
        if not news:
            lines.append(f"No newsroom digests found in `{digests}` for the ranked days; not compared.")
        else:
            lines += [
                "| day | matched rows | in digest: P / R vs Top | editor top 5: P / R vs Top "
                "| ρ importance vs tier |",
                "|---|---|---|---|---|",
            ]
            for d, s in news.items():
                a, b = s["in_digest_vs_top"], s["editor_top5_vs_top"]
                lines.append(
                    f"| {d} | {s['matched']} | {_f(a['precision'])} / {_f(a['recall'])} | "
                    f"{_f(b['precision'])} / {_f(b['recall'])} | {_f(s['spearman_importance_tier'])} |"
                )
    disagree = [
        i
        for i in all_ids
        if (tiers[i] == "top") != items[i]["_hidden"]["important_cov"] and tiers[i] != "worth"
    ]
    if disagree:
        lines += [
            "",
            "## Disagreements at k = 2 (Top but < 2 outlets, or ≥ 2 outlets but Skip)",
            "",
            "| day | Kate | outlets | headline |",
            "|---|---|---|---|",
        ]
        for i in sorted(disagree, key=lambda i: (items[i]["date"], -items[i]["_hidden"]["n_domains"])):
            it = items[i]
            lines.append(
                f"| {it['date']} | {tiers[i]} | {it['_hidden']['n_domains']} | "
                f"{it['headline'].replace('|', '/')} |"
            )
    res = {"per_day": per_day, "pooled": pool, "recommendation": best, "newsroom": news}
    return "\n".join(lines) + "\n", res


def before_after(
    before: Mapping[str, Any],
    after: Mapping[str, Any],
    per_day: Mapping[int, Mapping[str, int]],
    name: str,
    live_days: Sequence[str] = (),
) -> str:
    """Markdown: pooled agreement with the items' own counts vs recounted ones, and stories per day."""
    t1 = sorted(d for d in after["per_day"] if d not in live_days)
    lines = [
        f"## Before / after: counts as built for the batch vs recounted from `{name}`",
        "",
        "| k | vs | P before | P after | R before | R after | F1 before | F1 after |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for k in KS:
        for g, lab in (("top", "Top"), ("top_worth", "Top+Worth")):
            b, a = before["pooled"]["k"][k][g], after["pooled"]["k"][k][g]
            lines.append(
                f"| {k} | {lab} | {_f(b['precision'])} | {_f(a['precision'])} | {_f(b['recall'])} | "
                f"{_f(a['recall'])} | {_f(b['f1'])} | {_f(a['f1'])} |"
            )
    lines += [
        "",
        f"Spearman ρ, outlet count vs tier: {_f(before['pooled']['spearman'])} before, "
        f"{_f(after['pooled']['spearman'])} after; Kendall τ-b {_f(before['pooled']['kendall'])} → "
        f"{_f(after['pooled']['kendall'])}.",
        "",
        f"Important stories per day in `{name}` (all stories, not only the labelled sample):",
        "",
        "| k | "
        + " | ".join(d[5:] for d in t1)
        + " | mean T1 days | mean other rebuilt days | live "
        + (", ".join(d[5:] for d in live_days) or "–")
        + " |",
        "|---|" + "---|" * (len(t1) + 3),
    ]
    for k, row in per_day.items():
        other = [n for d, n in row.items() if d not in t1 and d not in live_days]
        live = [row[d] for d in live_days if d in row]
        lines.append(
            f"| {k} | "
            + " | ".join(str(row.get(d, 0)) for d in t1)
            + f" | {sum(row.get(d, 0) for d in t1) / len(t1):.1f} | "
            + (f"{sum(other) / len(other):.1f}" if other else "–")
            + " | "
            + (", ".join(str(x) for x in live) or "–")
            + " |"
        )
    return "\n".join(lines) + "\n"


def subset(items: Mapping[str, dict], days: Iterable[str], keep: bool = True) -> dict[str, dict]:
    """Items of the given days (keep=True) or of all other days (keep=False)."""
    ds = set(days)
    return {i: it for i, it in items.items() if (it["date"] in ds) == keep}


def split_stats(
    tiers: Tiers, order: Mapping[str, list[str]], items: Mapping[str, dict], live_days: Sequence[str]
) -> dict[str, Any]:
    """Pooled results for the T1 days (in-sample), the live days (out-of-sample) and all days; None where
    no story of that part is ranked yet."""
    parts = {
        "in_sample": subset(items, live_days, keep=False),
        "out_of_sample": subset(items, live_days, keep=True),
        "all": dict(items),
    }
    out: dict[str, Any] = {}
    for name, its in parts.items():
        if not any(i in tiers for i in its):
            out[name] = None
            continue
        ords = {d: o for d, o in order.items() if all(i in its for i in o)}
        _, res = report(tiers, ords, its, None)
        out[name] = {"n": sum(i in tiers for i in its), "days": sorted(res["per_day"]), **res["pooled"]}
    return out


def split_section(splits: Mapping[str, Mapping[str, Any]], live_days: Sequence[str]) -> str:
    """Markdown: per rule view (v1, v2, ...), k = 2 and 3 vs Top and Top+Worth for each part."""
    names = {
        "in_sample": "T1 days (in-sample)",
        "out_of_sample": f"{', '.join(live_days) or 'live'} (out-of-sample)",
        "all": "all days pooled",
    }
    lines = [
        "## In-sample vs out-of-sample",
        "",
        "The v2 rule was designed on the T1 days (Nov 24–29); the live day "
        f"({', '.join(live_days) or '–'}) is the out-of-sample check (its rows were selected with v2). "
        "P / R / F1 of ≥ k outlets against Kate's tiers; ρ = Spearman, outlet count vs tier.",
        "",
        "| rule | part | stories | k=2 vs Top (P / R / F1) | k=2 vs Top+Worth | k=3 vs Top "
        "| k=3 vs Top+Worth | ρ |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for rule, sp in splits.items():
        for part, lab in names.items():
            r = sp.get(part)
            if r is None:
                lines.append(f"| {rule} | {lab} | 0 | not ranked yet | | | | |")
                continue
            cells = []
            for k in (2, 3):
                for g in ("top", "top_worth"):
                    x = r["k"][k][g]
                    cells.append(f"{_f(x['precision'])} / {_f(x['recall'])} / {_f(x['f1'])}")
            lines.append(f"| {rule} | {lab} | {r['n']} | " + " | ".join(cells) + f" | {_f(r['spearman'])} |")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.importance_agreement")
    ap.add_argument("--labels", type=Path, default=LABELS)
    ap.add_argument("--items", type=Path, default=ITEMS)
    ap.add_argument("--digests", type=Path, default=DIGESTS)
    ap.add_argument("--coverage", type=Path, default=None, help="recount outlets from this label file")
    ap.add_argument("--live-days", nargs="*", default=list(LIVE_DAYS), help="collected live (not rebuilt)")
    ap.add_argument(
        "--v1-coverage", type=Path, default=V1_COVERAGE, help="v1 labels: recount the live days' rows"
    )
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    items = {it["item_id"]: it for it in map(json.loads, a.items.read_text().splitlines()) if it}
    tiers, order, problems = load_kate(read_rows(a.labels), items)
    for p in problems:
        print("warning:", p)
    # v1 view: the T1 rows as built (v1), the live rows recounted from the v1 file
    live = subset(items, a.live_days)
    if live and a.v1_coverage and a.v1_coverage.exists():
        v1_rows = [json.loads(x) for x in a.v1_coverage.read_text().splitlines() if x.strip()]
        v1_items = {**items, **recount(live, v1_rows)}
    else:
        v1_items = dict(items)
    if a.coverage:
        rows = [json.loads(x) for x in a.coverage.read_text().splitlines() if x.strip()]
        new = recount(items, rows)
        _, before = report(tiers, order, v1_items, None)
        md, res = report(tiers, order, new, a.digests)
        extra = before_after(before, res, stories_per_day(rows), a.coverage.name, a.live_days)
        md = md.replace("\n## Per day\n", "\n" + extra + "\n## Per day\n", 1)
        res["before"] = before["pooled"]
        splits = {
            "v1 (before)": split_stats(tiers, order, v1_items, a.live_days),
            f"after (`{a.coverage.name}`)": split_stats(tiers, order, new, a.live_days),
        }
    else:
        md, res = report(tiers, order, v1_items, a.digests)
        splits = {"v1": split_stats(tiers, order, v1_items, a.live_days)}
    sec = split_section(splits, a.live_days)
    md = md.replace("\n## Per day\n", "\n" + sec + "\n## Per day\n", 1)
    res["splits"] = splits
    print(md)
    if a.out:
        a.out.write_text(md)
        a.out.with_suffix(".json").write_text(json.dumps(res, indent=1, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
