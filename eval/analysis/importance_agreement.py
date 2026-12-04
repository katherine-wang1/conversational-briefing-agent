"""Agreement between Kate's importance labels and the hindsight coverage labels (validates T1's
"importance recall"; batch built by `eval/labels/final/build_importance.py`).

    .venv/bin/python -m eval.analysis.importance_agreement \
        [--labels eval/labels/final/labels_importance_kate.jsonl] \
        [--out eval/labels/final/importance_agreement.md]

`--labels`: the page's db rows of collection `labels` (one record per line as stored, or wrapped as
`{key|id, data|value: {...}}`), or the page's "Download labels (JSON)" backup. Kate's `yes`/`no` is
compared with the coverage label `n_domains >= k` for k = 1..4 (k = 2 is the one T1 uses); `unsure`
and unlabelled items are left out and counted.

The batch is stratified by outlet count (0, 1, 2, 3, 4+), so plain accuracy is over the *sample*. The
report also gives a population-weighted accuracy (each stratum weighted by its share of all stories on
the T1 days), which is what the coverage label's accuracy would be on a random T1-day story.
"""

from __future__ import annotations

import argparse
import json
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from eval.analysis.select_judge import _unwrap
from eval.labeling.store import cohen_kappa

FINAL = Path("eval/labels/final")
ITEMS = FINAL / "items_importance.jsonl"
LABELS = FINAL / "labels_importance_kate.jsonl"
COVERAGE = Path("eval/labels/coverage_ai_2026-11-16_2026-11-29.jsonl")
T1_DAYS = {f"2026-11-{d}" for d in range(24, 30)}
KS = (1, 2, 3, 4)


def stratum(n: int) -> str:
    return "4+" if n >= 4 else str(n)


def read_rows(path: Path) -> list[dict[str, Any]]:
    txt = path.read_text().strip()
    try:
        d = json.loads(txt)  # a JSON array, or the page's download backup
        return d if isinstance(d, list) else [d]
    except json.JSONDecodeError:
        return [json.loads(line) for line in txt.splitlines() if line.strip()]


def load_kate(rows: Iterable[dict], items: Mapping[str, dict]) -> tuple[dict[str, str], list[str]]:
    by_key = {f"i{int(it['display_order']):02d}": iid for iid, it in items.items()}
    out: dict[str, str] = {}
    problems: list[str] = []
    for key, r in _unwrap(rows):
        key = str(key).rsplit("/", 1)[-1] if key else ""
        iid = r.get("item_id") or by_key.get(key)
        if iid not in items:
            problems.append(f"row {key!r}: unknown item {iid!r} skipped")
            continue
        v = str(r.get("label") or "").lower()
        if v in {"yes", "no", "unsure"}:
            out[iid] = v
        elif v:
            problems.append(f"{iid}: unknown label {v!r} skipped")
    return out, problems


def population_strata(path: Path = COVERAGE) -> Counter:
    c: Counter = Counter()
    for line in path.read_text().splitlines():
        if line:
            r = json.loads(line)
            if r["first_seen"][:10] in T1_DAYS:
                c[stratum(r["n_domains_14d"])] += 1
    return c


def agreement(kate: Mapping[str, str], items: Mapping[str, dict], k: int, pop: Mapping[str, int]) -> dict:
    keys = sorted(i for i, v in kate.items() if v in {"yes", "no"})
    h = [kate[i] == "yes" for i in keys]
    c = [items[i]["_hidden"]["n_domains"] >= k for i in keys]
    n = len(keys)
    conf = Counter(zip(h, c, strict=True))
    acc = sum(a == b for a, b in zip(h, c, strict=True)) / n if n else None
    kap = cohen_kappa([str(x) for x in h], [str(x) for x in c], categories=["True", "False"]) if n else None
    # population-weighted accuracy: per-stratum accuracy weighted by the stratum's share of T1 stories
    strata: dict[str, list[bool]] = {}
    for i, a, b in zip(keys, h, c, strict=True):
        strata.setdefault(items[i]["_hidden"]["stratum"], []).append(a == b)
    tot = sum(pop[s] for s in strata)
    wacc = sum(pop[s] / tot * sum(v) / len(v) for s, v in strata.items()) if tot else None
    tp, fp, fn = conf[(True, True)], conf[(False, True)], conf[(True, False)]
    return {
        "k": k,
        "n": n,
        "accuracy": acc,
        "kappa": kap,
        "weighted_accuracy": wacc,
        # coverage label as a predictor of Kate's "yes"
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn) if tp + fn else None,
        "confusion": {
            "kate_yes_cov_yes": tp,
            "kate_yes_cov_no": fn,
            "kate_no_cov_yes": fp,
            "kate_no_cov_no": conf[(False, False)],
        },
    }


def _f(x: float | None) -> str:
    return "–" if x is None else f"{x:.2f}"


def report(
    kate: Mapping[str, str], items: Mapping[str, dict], pop: Mapping[str, int]
) -> tuple[str, list[dict]]:
    res = [agreement(kate, items, k, pop) for k in KS]
    cnt = Counter(kate.values())
    lines = [
        "# Importance labels vs coverage labels",
        "",
        f"Kate labelled {len(kate)} of {len(items)} items: yes {cnt['yes']}, no {cnt['no']}, unsure "
        f"{cnt['unsure']} (unsure left out). Coverage label: important if ≥ k distinct outlets "
        "(T1 uses k = 2).",
        "",
        "| k | n | accuracy | κ | weighted acc. | precision | recall "
        "| Kate yes & cov yes | yes & no | no & yes | no & no |",
        "|---|---|---|---|---|---|---|---|---|---|---|",
    ]
    for r in res:
        c = r["confusion"]
        lines.append(
            f"| {r['k']} | {r['n']} | {_f(r['accuracy'])} | {_f(r['kappa'])} | "
            f"{_f(r['weighted_accuracy'])} | "
            f"{_f(r['precision'])} | {_f(r['recall'])} | {c['kate_yes_cov_yes']} | {c['kate_yes_cov_no']} | "
            f"{c['kate_no_cov_yes']} | {c['kate_no_cov_no']} |"
        )
    lines += [
        "",
        "Precision / recall treat the coverage label as a predictor of Kate's yes. Weighted accuracy "
        "weights each outlet-count stratum by its share of all T1-day stories "
        f"({', '.join(f'{s}: {pop[s]}' for s in sorted(pop))}).",
        "",
        "## Kate's yes rate by outlet count",
        "",
        "| outlets | labelled | yes | no | unsure | yes share (of yes+no) |",
        "|---|---|---|---|---|---|",
    ]
    for s in ["0", "1", "2", "3", "4+"]:
        ids = [i for i in kate if items[i]["_hidden"]["stratum"] == s]
        c2 = Counter(kate[i] for i in ids)
        yn = c2["yes"] + c2["no"]
        lines.append(
            f"| {s} | {len(ids)} | {c2['yes']} | {c2['no']} | {c2['unsure']} | "
            f"{_f(c2['yes'] / yn if yn else None)} |"
        )
    best = max((r for r in res if r["kappa"] is not None), key=lambda r: r["kappa"], default=None)
    if best:
        lines += ["", f"Highest κ at k = {best['k']} (κ = {_f(best['kappa'])})."]
    dis = [
        i
        for i in sorted(kate, key=lambda i: items[i]["display_order"])
        if kate[i] in {"yes", "no"} and (kate[i] == "yes") != items[i]["_hidden"]["important_cov"]
    ]
    if dis:
        lines += [
            "",
            "## Disagreements at k = 2",
            "",
            "| Kate | outlets | date | headline |",
            "|---|---|---|---|",
        ]
        for i in dis:
            it = items[i]
            lines.append(
                f"| {kate[i]} | {it['_hidden']['n_domains']} | {it['date']} | "
                f"{it['headline'].replace('|', '/')} |"
            )
    return "\n".join(lines) + "\n", res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m eval.analysis.importance_agreement")
    ap.add_argument("--labels", type=Path, default=LABELS)
    ap.add_argument("--items", type=Path, default=ITEMS)
    ap.add_argument("--out", type=Path, default=None)
    a = ap.parse_args(argv)
    items = {it["item_id"]: it for it in map(json.loads, a.items.read_text().splitlines()) if it}
    kate, problems = load_kate(read_rows(a.labels), items)
    for p in problems:
        print("warning:", p)
    md, res = report(kate, items, population_strata())
    print(md)
    if a.out:
        a.out.write_text(md)
        a.out.with_suffix(".json").write_text(json.dumps(res, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
