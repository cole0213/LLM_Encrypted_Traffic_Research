"""Remote Docker-only unit tests for saved-score analysis arithmetic.

Do not run or import locally. No model, tokenizer, dataset or checkpoint is used.
Remote layout: this file beside src/, or beside analyze_improvements.py itself.
  python -m pytest /workspace/improvement/test_analysis_helpers.py -q
"""
from __future__ import annotations

import math
import platform
import sys
from pathlib import Path

if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
    raise RuntimeError("Run analysis unit tests only inside the authorized remote Linux Docker container.")

HERE = Path(__file__).resolve().parent
SOURCE_DIRECTORY = HERE / "src" if (HERE / "src" / "analyze_improvements.py").is_file() else HERE
sys.path.insert(0, str(SOURCE_DIRECTORY))

import pytest

from analyze_improvements import bootstrap_scenario_deltas, rank_metrics


def test_all_tied_scores_have_chance_auc_and_prevalence_ap():
    actual = rank_metrics([0, 1], [.5, .5])
    assert actual["auroc"] == pytest.approx(.5)
    assert actual["average_precision"] == pytest.approx(.5)
    assert actual["positive_prevalence"] == pytest.approx(.5)


def test_perfect_ranking_has_auc_and_ap_one():
    actual = rank_metrics([0, 1, 0, 1], [.1, .9, .2, .8])
    assert actual["auroc"] == pytest.approx(1.0)
    assert actual["average_precision"] == pytest.approx(1.0)


def test_partial_ties_use_average_ranks_and_grouped_ap():
    # Cross-class ordering: 3.5 of four positive-negative pairs, including half credit for a tie.
    # Descending grouped AP: .5 * 1 + .5 * (2/3).
    actual = rank_metrics([0, 1, 0, 1], [.1, .5, .5, .9])
    assert actual["auroc"] == pytest.approx(7 / 8)
    assert actual["average_precision"] == pytest.approx(5 / 6)


@pytest.mark.parametrize("labels", [[0, 0], [1, 1]])
def test_ranking_requires_both_classes(labels):
    with pytest.raises(ValueError, match="both classes"):
        rank_metrics(labels, [.1, .9])


@pytest.mark.parametrize("constant", [0.0, 1.0, -1.0])
def test_constant_cluster_effect_has_degenerate_interval(constant):
    result = bootstrap_scenario_deltas([1, 3], {"effect": [constant, 3 * constant]})
    actual = result["metrics"]["effect"]
    assert actual["point_estimate"] == pytest.approx(constant)
    assert actual["ci95"] == pytest.approx([constant, constant])
    assert actual["ci95_percentage_points"] == pytest.approx([100 * constant, 100 * constant])
    assert actual["interval_includes_zero"] is (constant == 0.0)
    assert result["draws"] == 2000
    assert result["seed"] == 2026
    assert result["n_scenarios"] == 2
    assert result["n_pairs"] == 4
    assert result["seed_resampling"] is False
    assert result["multiple_comparison_adjustment"] == "none"


def test_cluster_point_estimate_weights_by_pair_count():
    actual = bootstrap_scenario_deltas([1, 3], {"effect": [1, 0]})["metrics"]["effect"]
    assert actual["point_estimate"] == pytest.approx(.25)
    assert actual["point_estimate"] != pytest.approx(.5)
    # Resampling two whole clusters can yield both large, one of each, or both small.
    assert actual["ci95"] == pytest.approx([0.0, 1.0])


def test_bootstrap_is_reproducible_and_metrics_share_cluster_draws():
    numerators = {"first": [.5, -.5, 1.0], "opposite": [-.5, .5, -1.0]}
    first = bootstrap_scenario_deltas([1, 2, 4], numerators)
    second = bootstrap_scenario_deltas([1, 2, 4], numerators)
    assert first == second
    forward = first["metrics"]["first"]
    reverse = first["metrics"]["opposite"]
    assert reverse["point_estimate"] == pytest.approx(-forward["point_estimate"])
    assert reverse["ci95"] == pytest.approx([-forward["ci95"][1], -forward["ci95"][0]])


@pytest.mark.parametrize("counts", [[], [0, 3], [-1, 3], [1.5, 3], [math.nan, 3], [math.inf, 3]])
def test_bootstrap_rejects_invalid_cluster_counts(counts):
    with pytest.raises(ValueError, match="positive integers"):
        bootstrap_scenario_deltas(counts, {"effect": [0, 0]})


@pytest.mark.parametrize("values", [[0], [math.nan, 0], [math.inf, 0], [1.01, 0], [0, -3.01]])
def test_bootstrap_rejects_invalid_delta_numerators(values):
    with pytest.raises(ValueError, match="delta numerator"):
        bootstrap_scenario_deltas([1, 3], {"effect": values})


@pytest.mark.parametrize("draws,seed", [(1, 2026), (True, 2026), (2.5, 2026), (10, True), (10, 2026.5)])
def test_bootstrap_rejects_invalid_randomization_parameters(draws, seed):
    with pytest.raises(ValueError, match="integer draws"):
        bootstrap_scenario_deltas([1, 3], {"effect": [0, 0]}, draws=draws, seed=seed)
