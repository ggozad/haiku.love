import json
from pathlib import Path
from typing import Any

import pytest

from evals.pair import Refused, load, mcnemar_exact, pair, render, resolution


def row(
    id: str, behaves: bool, fingerprint: str = "f", **scores: bool
) -> dict[str, Any]:
    return {
        "id": id,
        "fingerprint": fingerprint,
        "ui_valid": scores.get("ui_valid", True),
        "logic_runs": scores.get("logic_runs", True),
        "behaves": behaves,
        "metadata": {"model": "m", "output": "tool"},
    }


def written(path: Path, rows: list[dict[str, Any]]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    return path


def test_mcnemar_exact_matches_the_binomial():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 6) == pytest.approx(2 / 64)
    assert mcnemar_exact(3, 3) == 1.0


def test_resolution_is_the_smallest_significant_split():
    assert resolution(5) is None
    assert resolution(6) == 6
    assert resolution(10) == 8


def test_load_refuses_a_partial_file(tmp_path: Path):
    path = written(tmp_path / "m.abc.partial.jsonl", [row("a", True)])

    with pytest.raises(Refused, match="unfinished"):
        load(path)


def test_load_refuses_a_duplicate_case(tmp_path: Path):
    path = written(tmp_path / "m.abc.jsonl", [row("a", True), row("a", False)])

    with pytest.raises(Refused, match="'a' twice"):
        load(path)


def test_pair_refuses_a_case_whose_definition_changed():
    with pytest.raises(Refused, match="'a' differs"):
        pair([row("a", True, "f1")], [row("a", True, "f2")])


def test_pair_compares_the_shared_cases_and_lists_the_rest():
    treated = [row("a", True), row("b", True), row("c", False), row("t", True)]
    baseline = [row("a", False), row("b", True), row("c", True), row("z", True)]

    result = pair(treated, baseline)

    assert result.shared == 3
    assert result.only_treated == ["t"]
    assert result.only_baseline == ["z"]
    assert result.rates["behaves"] == (2 / 3, 2 / 3)
    assert result.rates["ui_valid"] == (1.0, 1.0)
    assert (result.b, result.c) == (1, 1)
    assert result.p == 1.0


def test_render_shows_rates_and_the_test():
    result = pair([row("a", True), row("b", False)], [row("a", False), row("b", False)])

    text = render(result)

    assert "behaves" in text
    assert "50%" in text
    assert "McNemar" in text
    assert "only in" not in text


def test_render_names_cases_in_one_file_only():
    text = render(pair([row("a", True), row("t", True)], [row("a", True)]))

    assert "only in treated: t" in text
    assert "only in baseline: z" in render(
        pair([row("a", True)], [row("a", True), row("z", True)])
    )


def test_load_reads_a_finished_file(tmp_path: Path):
    path = written(tmp_path / "m.abc.jsonl", [row("a", True), row("b", False)])

    assert [r["id"] for r in load(path)] == ["a", "b"]


@pytest.mark.parametrize(
    "treated, baseline",
    [([row("a", True)], [row("b", True)]), ([], [row("a", True)]), ([], [])],
    ids=["disjoint", "one empty", "both empty"],
)
def test_pair_refuses_runs_with_no_shared_case(
    treated: list[dict[str, Any]], baseline: list[dict[str, Any]]
):
    with pytest.raises(Refused, match="no case in common"):
        pair(treated, baseline)


def test_render_labels_each_arm_by_model_and_output():
    native = [{**row("a", True), "metadata": {"model": "m", "output": "native"}}]

    text = render(pair(native, [row("a", True)]))

    assert "treated m/native, baseline m/tool" in text


def test_load_refuses_a_run_that_does_not_record_its_output(tmp_path: Path):
    old = {**row("a", True), "metadata": {"model": "m"}}
    path = written(tmp_path / "m.abc.jsonl", [old])

    with pytest.raises(Refused, match="does not record its output mode"):
        load(path)
