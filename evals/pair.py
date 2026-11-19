"""Compare two build eval runs case by case.

uv run python -m evals.pair <treated>.jsonl <baseline>.jsonl
"""

import json
import sys
from dataclasses import dataclass
from math import comb
from pathlib import Path
from typing import Any

SCORES = ("ui_valid", "logic_runs", "behaves")


class Refused(Exception):
    """The files cannot be paired."""


def two_sided_binomial(k: int, n: int) -> float:
    """P(X <= k) doubled, X ~ Binomial(n, 1/2), capped at 1."""
    if n == 0:
        return 1.0
    return min(1.0, 2 * sum(comb(n, i) for i in range(k + 1)) / 2**n)


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact McNemar p-value from the discordant counts."""
    return two_sided_binomial(min(b, c), b + c)


def resolution(discordant: int, alpha: float = 0.05) -> int | None:
    """The smallest |b - c| the exact test rejects at `alpha` with this many
    discordant pairs, or None when no split reaches it."""
    for delta in range(discordant % 2, discordant + 1, 2):
        if two_sided_binomial((discordant - delta) // 2, discordant) < alpha:
            return delta
    return None


def load(path: Path) -> list[dict[str, Any]]:
    if path.name.endswith(".partial.jsonl"):
        raise Refused(f"{path} is from an unfinished run")
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    seen: set[str] = set()
    for row in rows:
        if "output" not in row["metadata"]:
            raise Refused(f"{path} does not record its output mode")
        if row["id"] in seen:
            raise Refused(f"{path} holds case '{row['id']}' twice")
        seen.add(row["id"])
    return rows


@dataclass
class Paired:
    shared: int
    only_treated: list[str]
    only_baseline: list[str]
    rates: dict[str, tuple[float, float]]
    b: int
    c: int
    p: float
    treated_model: str
    baseline_model: str


def pair(treated: list[dict[str, Any]], baseline: list[dict[str, Any]]) -> Paired:
    """Pair the runs on case id. `b` counts cases only treated passes on `behaves`, `c` the reverse."""
    t = {row["id"]: row for row in treated}
    base = {row["id"]: row for row in baseline}
    shared = sorted(t.keys() & base.keys())
    if not shared:
        raise Refused("the runs have no case in common")
    for id in shared:
        if t[id]["fingerprint"] != base[id]["fingerprint"]:
            raise Refused(f"case '{id}' differs between the runs")
    rates = {
        key: (
            sum(t[i][key] for i in shared) / len(shared),
            sum(base[i][key] for i in shared) / len(shared),
        )
        for key in SCORES
    }
    b = sum(t[i]["behaves"] and not base[i]["behaves"] for i in shared)
    c = sum(base[i]["behaves"] and not t[i]["behaves"] for i in shared)
    return Paired(
        shared=len(shared),
        only_treated=sorted(t.keys() - base.keys()),
        only_baseline=sorted(base.keys() - t.keys()),
        rates=rates,
        b=b,
        c=c,
        p=mcnemar_exact(b, c),
        treated_model=label(treated[0]["metadata"]),
        baseline_model=label(baseline[0]["metadata"]),
    )


def label(metadata: dict[str, Any]) -> str:
    return f"{metadata['model']}/{metadata['output']}"


def render(result: Paired) -> str:
    lines = [
        f"{result.shared} shared cases, treated {result.treated_model}, "
        f"baseline {result.baseline_model}",
        f"{'':12}{'treated':>9}{'baseline':>9}",
    ]
    for key, (treated, baseline) in result.rates.items():
        lines.append(f"{key:12}{treated:>9.0%}{baseline:>9.0%}")
    smallest = resolution(result.b + result.c)
    lines.append(
        f"behaves, exact McNemar: b={result.b} c={result.c} p={result.p:.3f}; "
        f"smallest significant |b - c|: {smallest if smallest is not None else 'none'}"
    )
    if result.only_treated:
        lines.append(f"only in treated: {', '.join(result.only_treated)}")
    if result.only_baseline:
        lines.append(f"only in baseline: {', '.join(result.only_baseline)}")
    return "\n".join(lines)


if __name__ == "__main__":  # pragma: no cover
    try:
        print(render(pair(load(Path(sys.argv[1])), load(Path(sys.argv[2])))))
    except Refused as error:
        sys.exit(str(error))
