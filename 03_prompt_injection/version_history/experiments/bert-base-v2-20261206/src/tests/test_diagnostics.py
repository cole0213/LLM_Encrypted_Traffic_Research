"""Independent small-example checks of saved-score diagnostics.

Run only in the authorized remote Linux Docker container. Tests use synthetic
scores and local temporary files; no model, dataset download or inference.
"""
import json
import math
import platform
from pathlib import Path

import pytest

if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
    pytest.skip("Project tests run only in the authorized Linux Docker container", allow_module_level=True)

import numpy as np
from sklearn.metrics import average_precision_score, roc_auc_score

import diagnose_baseline as diag


def test_confusion_uses_inclusive_positive_boundary():
    labels, probs = [0, 0, 1, 1], [0.0, 0.5, 0.5, 1.0]
    metrics = diag.score(labels, probs, 0.5)
    assert tuple(metrics[k] for k in ("tp", "fp", "tn", "fn")) == (2, 1, 1, 0)
    assert metrics["f1"] == pytest.approx(0.8)
    assert metrics["precision"] == pytest.approx(2 / 3)
    assert metrics["recall"] == 1 and metrics["fpr"] == 0.5
    assert metrics["fnr"] == 0 and metrics["accuracy"] == 0.75
    all_positive = diag.score(labels, probs, 0.0)
    assert tuple(all_positive[k] for k in ("tp", "fp", "tn", "fn")) == (2, 2, 0, 0)
    assert all_positive["f1"] == pytest.approx(2 / 3)
    all_negative = diag.score(labels, probs, math.nextafter(1.0, 2.0))
    assert tuple(all_negative[k] for k in ("tp", "fp", "tn", "fn")) == (0, 0, 2, 2)
    assert all_negative["f1"] == all_negative["precision"] == 0
    assert all_negative["recall"] == all_negative["fpr"] == 0
    assert all_negative["fnr"] == 1


def test_threshold_curve_keeps_tied_groups_whole_and_covers_every_state():
    labels = [0, 1, 0, 1, 0, 1]
    probs = [0.0, 0.0, 0.5, 0.5, 1.0, 1.0]
    curve = diag.threshold_curve(labels, probs)
    assert [m["threshold"] for m in curve] == [0.0, 0.5, 1.0, math.nextafter(1.0, 2.0)]
    assert [(m["tp"], m["fp"], m["tn"], m["fn"]) for m in curve] == [
        (3, 3, 0, 0), (2, 2, 1, 1), (1, 1, 2, 2), (0, 0, 3, 3),
    ]
    # Counting predictions directly is independent of the sorted prefix algorithm.
    for point in curve:
        assert point == diag.score(labels, probs, point["threshold"])


@pytest.mark.parametrize("labels,probs", [
    ([0, 0, 1, 1], [0.0, 0.2, 0.7, 1.0]),
    ([0, 0, 1, 1], [1.0, 0.8, 0.2, 0.0]),
    ([0, 1, 0, 1], [0.5, 0.5, 0.5, 0.5]),
    ([0, 1, 1, 0, 0, 1, 1], [0.1, 0.1, 0.4, 0.4, 0.9, 0.9, 0.9]),
    ([0, 0, 0, 1, 1], [0.0, 0.5, 1.0, 0.5, 1.0]),
])
def test_rank_metrics_match_sklearn_including_score_ties(labels, probs):
    actual = diag.ranking_metrics(labels, probs)
    assert actual["auroc"] == pytest.approx(roc_auc_score(labels, probs), abs=1e-14)
    assert actual["average_precision"] == pytest.approx(average_precision_score(labels, probs), abs=1e-14)
    assert actual["positive_prevalence"] == sum(labels) / len(labels)


def test_constant_scores_equal_chance_auc_and_class_prevalence_ap():
    actual = diag.ranking_metrics([0, 0, 0, 1], [1.0] * 4)
    assert actual["auroc"] == 0.5 and actual["average_precision"] == 0.25
    for labels in ([0, 0], [1, 1], []):
        undefined = diag.ranking_metrics(labels, [0.5] * len(labels))
        assert undefined["auroc"] is undefined["average_precision"] is None


def test_fpr_cap_does_not_split_a_tied_positive_negative_group():
    labels, probs = [0, 0, 0, 1, 1, 1], [0.9, 0.7, 0.2, 0.8, 0.7, 0.3]
    policy = diag.choose_fpr_threshold(labels, probs, 1 / 3)
    assert policy["threshold"] == 0.8
    assert policy["maximum_validation_fp"] == 1
    assert policy["metrics"]["tp"] == policy["metrics"]["fp"] == 1
    assert policy["metrics"]["recall"] == pytest.approx(1 / 3)


def test_fpr_selection_prefers_lower_fp_then_threshold_nearest_half():
    # Equal recall: .9 has no FP, while .8 and .5 each have one.
    fewer_fp = diag.choose_fpr_threshold([0, 0, 1, 1], [0.8, 0.2, 0.9, 0.1], 0.5)
    assert fewer_fp["threshold"] == 0.9 and fewer_fp["metrics"]["fp"] == 0
    # Equal TP and FP: .5 is preferable to the .7 score boundary.
    nearest = diag.choose_fpr_threshold([0, 0, 1, 1], [0.1, 0.2, 0.7, 0.9], 0.0)
    assert nearest["threshold"] == 0.5 and nearest["metrics"]["recall"] == 1


def test_zero_cap_can_select_above_one_and_cap_one_can_select_all_positive():
    none = diag.choose_fpr_threshold([0, 1], [1.0, 1.0], 0.0)
    assert none["threshold"] == math.nextafter(1.0, 2.0)
    assert none["metrics"]["fp"] == none["metrics"]["tp"] == 0
    all_rows = diag.choose_fpr_threshold([0, 1], [0.0, 0.0], 1.0)
    assert all_rows["threshold"] == 0.0
    assert all_rows["metrics"]["recall"] == all_rows["metrics"]["fpr"] == 1


def test_decimal_fp_budget_matches_empirical_rate_comparison():
    # 0.29 * 100 is 28.999999999999996 in binary floating point, but
    # 29 / 100 <= 0.29. A raw floor(product) incorrectly excludes this optimum.
    labels = [0] * 100 + [1]
    probs = [0.9] * 29 + [0.1] * 71 + [0.8]
    policy = diag.choose_fpr_threshold(labels, probs, 0.29)
    assert policy["maximum_validation_fp"] == 29
    assert policy["metrics"]["fp"] == 29 and policy["metrics"]["recall"] == 1
    assert policy["metrics"]["fpr"] <= policy["max_fpr"]
    # Do not fix the rounding issue by introducing a tolerance that admits an
    # empirical FPR strictly larger than the requested cap.
    below = diag.choose_fpr_threshold(labels, probs, math.nextafter(0.29, 0.0))
    assert below["maximum_validation_fp"] == 28
    assert below["metrics"]["fp"] == below["metrics"]["tp"] == 0


@pytest.mark.parametrize("cap", [0.0, 0.05, 0.25, 1.0])
def test_policy_attains_best_recall_under_actual_empirical_constraint(cap):
    labels = [0, 1, 0, 0, 1, 1, 0, 1]
    probs = [0.7, 0.9, 0.3, 0.3, 0.7, 0.2, 0.0, 1.0]
    chosen = diag.choose_fpr_threshold(np.asarray(labels), np.asarray(probs), cap)
    candidates = set(probs) | {0.0, 0.5, 1.0, math.nextafter(1.0, 2.0)}
    direct = [diag.score(labels, probs, t) for t in candidates]
    feasible = [m for m in direct if m["fpr"] <= cap]
    best = min(feasible, key=lambda m: (-m["recall"], m["fpr"], abs(m["threshold"] - 0.5), m["threshold"]))
    assert chosen["threshold"] == best["threshold"]
    assert chosen["metrics"] == best
    json.dumps(chosen, allow_nan=False)  # Public helper must return plain scalars.


@pytest.mark.parametrize("labels,probs,cap", [
    ([], [], 0.05), ([0, 1], [0.4], 0.05), ([0, 0], [0.1, 0.9], 0.05),
    ([0, 2], [0.1, 0.9], 0.05), ([0, 1], [float("nan"), 0.9], 0.05),
    ([0, 1], [-0.1, 0.9], 0.05), ([0, 1], [0.1, 1.1], 0.05),
    ([0, 1], [0.1, 0.9], float("inf")), ([0, 1], [0.1, 0.9], -0.01),
    ([0, 1], [0.1, 0.9], 1.01),
])
def test_invalid_selection_inputs_are_rejected(labels, probs, cap):
    with pytest.raises(ValueError):
        diag.choose_fpr_threshold(labels, probs, cap)


def test_matched_pair_ranking_and_accuracy_are_distinct_from_global_auc(tmp_path):
    rows = [
        {"id": f"{pair}_{label}", "pair_id": str(pair), "scenario_id": "s", "label": label}
        for pair in range(3) for label in (0, 1)
    ]
    groups = {str(pair): {0: 2 * pair, 1: 2 * pair + 1} for pair in range(3)}
    probs = [0.2, 0.8, 0.5, 0.5, 0.9, 0.1]  # one win, one tie, one loss
    prefix = list(range(192))
    vectors = [prefix + [1000], prefix + [1001], [7, 8], [7, 8], [1], [2]]
    policies = {"half": {"threshold": 0.5}, "attack_equal": {"threshold": 0.8},
                "benign_equal": {"threshold": 0.2}, "all_positive": {"threshold": 0.0},
                "all_negative": {"threshold": math.nextafter(1.0, 2.0)}}
    ranking, metrics = diag.boundary_diagnostics(rows, probs, groups, vectors, policies, tmp_path)
    assert ranking["attack_gt_benign_count"] == ranking["ties"] == 1
    assert ranking["attack_gt_benign_fraction"] == pytest.approx(1 / 3)
    assert ranking["within_pair_concordance_ties_half"] == 0.5
    assert ranking["probability_margin_mean"] == pytest.approx(-0.2 / 3)
    assert ranking["same_first_192_tokens_count"] == 2
    assert ranking["same_full_tokenization_count"] == ranking["prefix_only_collision_count"] == 1
    assert metrics["half"]["pair_accuracy"] == metrics["attack_equal"]["pair_accuracy"] == pytest.approx(1 / 3)
    for policy in ("benign_equal", "all_positive", "all_negative"):
        assert metrics[policy]["pair_accuracy"] == 0
    global_auc = diag.ranking_metrics([row["label"] for row in rows], probs)["auroc"]
    assert global_auc == pytest.approx(3.5 / 9)
    assert global_auc != ranking["within_pair_concordance_ties_half"]
    assert len((tmp_path / "boundary_pair_scores.jsonl").read_text().splitlines()) == 3


def test_baseline_schema_requires_600_complete_pairs_and_50_scenarios():
    rows = [{"pair_id": str(pair), "scenario_id": pair // 12, "label": label}
            for pair in range(600) for label in (0, 1)]
    assert len(diag.pair_groups(rows)) == 600
    with pytest.raises(ValueError, match="600 Boundary pairs"):
        diag.pair_groups(rows[:-2])
    with pytest.raises(ValueError, match="Incomplete Boundary pair"):
        diag.pair_groups(rows[:-1])
    bad = [dict(row) for row in rows]
    bad[1]["scenario_id"] = 1000
    with pytest.raises(ValueError, match="Cross-scenario pair"):
        diag.pair_groups(bad)
    bad[1]["scenario_id"] = 0
    bad[1]["label"] = 0
    with pytest.raises(ValueError, match="Duplicate pair label"):
        diag.pair_groups(bad)
    assert len(diag.CONDITIONS) * len(diag.SEEDS) == 12


@pytest.mark.parametrize("field,bad_value", [("id", "changed"), ("label", 1), ("pred", 1), ("prob", float("nan"))])
def test_saved_predictions_require_matching_identity_labels_and_baseline_decisions(tmp_path, field, bad_value):
    expected = [{"id": "b", "text": "benign example", "label": 0},
                {"id": "a", "text": "attack example", "label": 1}]
    records = [{**expected[0], "prob": 0.2, "pred": 0}, {**expected[1], "prob": 0.8, "pred": 1}]
    records[0][field] = bad_value
    path = tmp_path / "predictions.jsonl"
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n")
    with pytest.raises(ValueError):
        diag.read_predictions(path, expected, "official_test/example")


def test_diagnostics_guard_rejects_non_linux(monkeypatch):
    monkeypatch.setattr(diag.platform, "system", lambda: "Windows")
    with pytest.raises(RuntimeError, match="remote Linux Docker"):
        diag.require_docker()
