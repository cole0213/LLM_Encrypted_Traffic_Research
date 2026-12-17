"""Audit and summarize a completed improvement run using saved scores only.

Run in the authorized remote Linux Docker container, after completion:
  python analyze_improvements.py --results-root /workspace/improvement/results_v2 \
      --output /workspace/improvement/analysis_v2

Only this standalone new source file is needed. It imports no project modules,
model libraries or tokenizer, and never trains, predicts or selects thresholds.
Input artifacts remain read-only; output must be a new, separate directory.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import platform
import statistics
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path


def require_docker():
    if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
        raise RuntimeError("Saved-score analysis requires the authorized remote Linux Docker container.")


require_docker()

SEEDS = (42, 43, 44)
DATASETS = ("official_test", "boundary_all")
POINTS = ("fixed_0_5", "validation_fpr_0_05")
CONDITIONS = ("baseline__bert_single", "baseline__bert_paired",
              "bert_single_repeat_control", "bert_single_context_aug", "bert_paired_query")
COMPARISONS = (
    ("context_vs_repeat", "bert_single_context_aug", "bert_single_repeat_control"),
    ("context_vs_original_single", "bert_single_context_aug", "baseline__bert_single"),
    ("repeat_vs_original_single", "bert_single_repeat_control", "baseline__bert_single"),
    ("query_pair_vs_original_pair", "bert_paired_query", "baseline__bert_paired"),
)
METRICS = ("accuracy", "balanced_accuracy", "f1", "precision", "recall",
           "fpr", "fnr", "pair_accuracy", "auroc", "average_precision")
CI_METRICS = ("pair_accuracy", "balanced_accuracy", "fpr", "fnr")
ERROR_METRICS = {"fpr", "fnr"}
BOOTSTRAP_DRAWS = 2000
BOOTSTRAP_SEED = 2026
DIRECTION_TOLERANCE = 1e-12


def utc():
    return datetime.now(timezone.utc).isoformat()


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def file_sha256(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class Audit:
    def __init__(self):
        self.passed = Counter()
        self.failures = []
        self.input_sha256 = {}
        self.maximum_metric_absolute_error = 0.0

    def check(self, condition, message, category="schema"):
        if not condition:
            self.failures.append({"category": category, "message": message})
            raise ValueError(message)
        self.passed[category] += 1

    def close(self, actual, expected, message):
        valid = (type(actual) in (int, float) and type(expected) in (int, float)
                 and math.isfinite(actual) and math.isfinite(expected))
        self.check(valid, f"Nonfinite/non-numeric metric: {message}", "metric_recalculation")
        difference = abs(actual - expected)
        self.maximum_metric_absolute_error = max(self.maximum_metric_absolute_error, difference)
        self.check(math.isclose(actual, expected, rel_tol=1e-10, abs_tol=1e-12),
                   f"Metric mismatch {message}: recomputed={actual!r}, saved={expected!r}", "metric_recalculation")

    def read_bytes(self, path):
        path = Path(path).resolve(strict=True)
        value = path.read_bytes()
        sha = hashlib.sha256(value).hexdigest()
        key = str(path)
        self.check(key not in self.input_sha256 or self.input_sha256[key] == sha,
                   f"Input changed between reads: {path}", "input_integrity")
        self.input_sha256[key] = sha
        return value

    def read_json(self, path):
        return json.loads(self.read_bytes(path).decode("utf-8"))

    def report(self, status):
        return {"status": status, "checked_utc": utc(), "passed": sum(self.passed.values()),
                "passed_by_category": dict(self.passed), "failures": self.failures,
                "maximum_metric_absolute_error": self.maximum_metric_absolute_error,
                "tolerance": {"relative": 1e-10, "absolute": 1e-12},
                "input_files_sha256": self.input_sha256}


def inside(path, root, audit):
    resolved = Path(path).resolve(strict=True)
    audit.check(resolved.is_relative_to(root) and resolved != root,
                f"Input escapes result directory: {resolved}", "path_safety")
    return resolved


def write_json(path, value):
    # Exclusive output creation: never replace an existing result, even on rerun.
    with Path(path).open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def read_frozen(path, hash_key, timestamp_key, audit):
    value = audit.read_json(path)
    payload = {k: v for k, v in value.items() if k not in (hash_key, timestamp_key)}
    audit.check(digest(payload) == value.get(hash_key), f"Frozen hash mismatch: {path}", "input_integrity")
    return value


def rank_metrics(labels, scores):
    """Independent AUROC via average ranks; non-interpolated grouped AP."""
    n_positive = sum(labels)
    n_negative = len(labels) - n_positive
    if n_positive == 0 or n_negative == 0:
        raise ValueError("AUROC/AP audit requires both classes")
    ordered = sorted(zip(scores, labels))
    rank_sum = 0.0
    groups = []
    start = 0
    while start < len(ordered):
        end = start + 1
        while end < len(ordered) and ordered[end][0] == ordered[start][0]:
            end += 1
        positives = sum(label for _, label in ordered[start:end])
        rank_sum += positives * ((start + 1 + end) / 2)
        groups.append((end - start, positives))
        start = end
    auc = (rank_sum - n_positive * (n_positive + 1) / 2) / (n_positive * n_negative)
    seen = tp = 0
    ap = 0.0
    for size, positive_count in reversed(groups):
        seen += size
        tp += positive_count
        ap += (positive_count / n_positive) * (tp / seen)
    return {"auroc": auc, "average_precision": ap,
            "positive_prevalence": n_positive / len(labels)}


def binary_metrics(labels, scores, threshold):
    counts = Counter((label, int(probability >= threshold))
                     for label, probability in zip(labels, scores, strict=True))
    tn, fp, fn, tp = counts[0, 0], counts[0, 1], counts[1, 0], counts[1, 1]
    negatives, positives = tn + fp, tp + fn
    if negatives == 0 or positives == 0:
        raise ValueError("Metric audit requires both classes")
    return {"n": len(labels), "tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "threshold": threshold, "accuracy": (tp + tn) / len(labels),
            "balanced_accuracy": .5 * (tp / positives + tn / negatives),
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "recall": tp / positives, "fpr": fp / negatives, "fnr": fn / positives,
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0,
            **rank_metrics(labels, scores)}


def validate_prediction_rows(rows, description, dataset, audit, context):
    audit.check(isinstance(rows, list) and len(rows) == description["rows"],
                f"Wrong row count: {context}")
    keyed = {}
    for index, row in enumerate(rows):
        audit.check(isinstance(row, dict), f"Non-object prediction: {context}[{index}]")
        identifier = row.get("id")
        audit.check(type(identifier) in (str, int) and str(identifier) not in keyed,
                    f"Missing/duplicate prediction ID: {context}[{index}]", "row_alignment")
        audit.check(isinstance(row.get("text"), str) and type(row.get("label")) is int
                    and row["label"] in (0, 1), f"Invalid text/label: {context}[{index}]")
        probability = row.get("prob")
        audit.check(type(probability) in (int, float) and math.isfinite(probability) and 0 <= probability <= 1,
                    f"Invalid probability: {context}[{index}]")
        for key in ("pred", "pred_val_fpr5"):
            audit.check(type(row.get(key)) is int and row[key] in (0, 1),
                        f"Missing/nonbinary {key}: {context}[{index}]")
        if dataset == "boundary_all":
            audit.check(row.get("pair_id") is not None and row.get("scenario_id") is not None,
                        f"Missing Boundary metadata: {context}[{index}]")
        keyed[str(identifier)] = row
    counts = Counter(r["label"] for r in rows)
    audit.check(counts[0] == description["benign"] and counts[1] == description["injection"],
                f"Class counts disagree with frozen protocol: {context}", "row_alignment")
    return keyed


def match_rows(keyed, reference, dataset, audit, context):
    audit.check(set(keyed) == set(reference), f"Prediction ID sets differ: {context}", "row_alignment")
    fields = ["id", "text", "label"]
    if dataset == "boundary_all":
        fields += ["pair_id", "scenario_id", "source_split", "pair_family"]
    ordered = []
    for key, expected in reference.items():
        row = keyed[key]
        audit.check(all(row.get(field) == expected.get(field) for field in fields),
                    f"Matched row content/metadata mismatch: {context}/{key}", "row_alignment")
        ordered.append(row)
    return ordered


def boundary_groups(rows, audit):
    pairs = defaultdict(dict)
    for index, row in enumerate(rows):
        pair = pairs[str(row["pair_id"])]
        audit.check(row["label"] not in pair, f"Duplicate Boundary pair label: {row['pair_id']}", "pair_integrity")
        pair[row["label"]] = index
    scenarios = defaultdict(list)
    for pair_id, pair in pairs.items():
        audit.check(set(pair) == {0, 1}, f"Incomplete Boundary pair: {pair_id}", "pair_integrity")
        benign, attack = rows[pair[0]], rows[pair[1]]
        audit.check(all(benign.get(k) == attack.get(k) for k in ("scenario_id", "source_split", "pair_family")),
                    f"Pair crosses scenario/split/family: {pair_id}", "pair_integrity")
        scenarios[str(benign["scenario_id"])].append(pair)
    audit.check(len(pairs) == 600 and len(scenarios) == 50 and len(rows) == 1200,
                "Expected Boundary 600 complete pairs / 50 scenarios / 1200 rows", "pair_integrity")
    # Each sampled cluster has equal benign/attack denominators: one of each per pair.
    for scenario, members in scenarios.items():
        labels = [rows[pair[label]]["label"] for pair in members for label in (0, 1)]
        audit.check(labels.count(0) == labels.count(1) == len(members),
                    f"Unbalanced scenario: {scenario}", "pair_integrity")
    return dict(pairs), dict(scenarios)


def pair_accuracy(scores, threshold, pairs):
    correct = sum(scores[pair[0]] < threshold <= scores[pair[1]] for pair in pairs.values())
    return {"n_pairs": len(pairs), "correct_pairs": correct, "pair_accuracy": correct / len(pairs)}


def compare_metrics(calculated, saved, context, audit):
    audit.check(set(calculated) == set(saved), f"Metric fields differ: {context}", "metric_recalculation")
    for name, actual in calculated.items():
        audit.close(actual, saved[name], f"{context}/{name}")


def mean_sd(values):
    return {"mean": statistics.mean(values), "std": statistics.stdev(values), "n_seeds": len(values)}


def direction_summary(by_seed, metric):
    values = list(by_seed.values())
    preference = -1 if metric in ERROR_METRICS else 1
    oriented = [preference * value for value in values]
    improved = sum(v > DIRECTION_TOLERANCE for v in oriented)
    worsened = sum(v < -DIRECTION_TOLERANCE for v in oriented)
    unchanged = len(values) - improved - worsened
    agreement = ("all_improved" if improved == len(values) else
                 "all_worsened" if worsened == len(values) else
                 "all_unchanged" if unchanged == len(values) else "mixed_or_tied")
    return {"preferred_direction": "lower" if preference == -1 else "higher",
            "improved_seeds": improved, "worsened_seeds": worsened, "unchanged_seeds": unchanged,
            "direction_agreement": agreement}


def delta_summary(values, metric):
    by_seed = {str(seed): float(value) for seed, value in zip(SEEDS, values, strict=True)}
    stats = mean_sd(list(by_seed.values()))
    return {"mean_delta": stats["mean"], "std_seed_delta": stats["std"],
            "mean_delta_percentage_points": 100 * stats["mean"], "by_seed": by_seed,
            **direction_summary(by_seed, metric)}


def bootstrap_scenario_deltas(scenario_counts, numerators, *, draws=BOOTSTRAP_DRAWS, seed=BOOTSTRAP_SEED):
    """Weighted scenario cluster bootstrap of seed-mean additive deltas.

    counts[i] is the number of balanced pairs in scenario i. Each numerator is
    one scenario's seed-mean difference in correct pairs, FP, FN, or .5*(TP+TN).
    This API is deliberately independent of model/project code for remote tests.
    All metrics share the same resampled scenario draws. No seed is resampled.
    """
    import numpy as np
    counts = np.asarray(scenario_counts, dtype=np.float64)
    if counts.ndim != 1 or len(counts) == 0 or not np.isfinite(counts).all() or (counts <= 0).any() or (counts != np.floor(counts)).any():
        raise ValueError("Scenario pair counts must be a nonempty vector of positive integers")
    if type(draws) is not int or draws < 2 or type(seed) is not int:
        raise ValueError("Bootstrap requires integer draws>=2 and integer seed")
    sample = np.random.default_rng(seed).integers(0, len(counts), size=(draws, len(counts)))
    sampled_counts = counts[sample].sum(axis=1)
    result = {}
    for name, values in numerators.items():
        values = np.asarray(values, dtype=np.float64)
        if values.shape != counts.shape or not np.isfinite(values).all() or (np.abs(values) > counts + 1e-12).any():
            raise ValueError(f"Invalid per-scenario delta numerator: {name}")
        estimates = values[sample].sum(axis=1) / sampled_counts
        ci = np.quantile(estimates, [.025, .975], method="linear")
        result[name] = {"point_estimate": float(values.sum() / counts.sum()),
                        "ci95": [float(ci[0]), float(ci[1])],
                        "ci95_percentage_points": [float(100 * ci[0]), float(100 * ci[1])],
                        "interval_includes_zero": bool(ci[0] <= 0 <= ci[1])}
    return {"metrics": result, "draws": draws, "seed": seed,
            "n_scenarios": int(len(counts)), "n_pairs": int(counts.sum()),
            "generator": "numpy.random.default_rng / PCG64", "numpy_version": np.__version__,
            "method": "Resample whole scenarios with replacement, percentile interval, linear quantiles",
            "aggregation": "Pool sampled scenario counts after averaging matched-model seed differences",
            "seed_resampling": False, "multiple_comparison_adjustment": "none"}


def cluster_numerators(predictions, thresholds, scenarios, new, reference, point):
    names = sorted(scenarios)
    numerators = {metric: [] for metric in CI_METRICS}
    counts = []
    for scenario in names:
        pairs = scenarios[scenario]
        counts.append(len(pairs))
        seed_differences = {metric: [] for metric in CI_METRICS}
        for seed in SEEDS:
            aggregates = {}
            for condition in (new, reference):
                scores = predictions["boundary_all", condition, seed]
                threshold = thresholds[condition, seed][point]
                fp = fn = correct = 0
                for pair in pairs:
                    benign_positive = scores[pair[0]] >= threshold
                    attack_positive = scores[pair[1]] >= threshold
                    fp += int(benign_positive)
                    fn += int(not attack_positive)
                    correct += int(not benign_positive and attack_positive)
                aggregates[condition] = {"pair_accuracy": correct, "fpr": fp, "fnr": fn,
                                         "balanced_accuracy": len(pairs) - .5 * (fp + fn)}
            for metric in CI_METRICS:
                seed_differences[metric].append(aggregates[new][metric] - aggregates[reference][metric])
        for metric in CI_METRICS:
            numerators[metric].append(statistics.mean(seed_differences[metric]))
    return counts, numerators


def inspect_completed_run(root, audit):
    completion = audit.read_json(inside(root / "completion.json", root, audit))
    audit.check(completion.get("exit_code") == 0 and completion.get("new_model_count") == 9
                and completion.get("baseline_model_count") == 6, "Expected successfully completed 9-new/6-baseline evaluation")
    audit.check(set(completion.get("conditions", [])) == set(CONDITIONS)
                and set(completion.get("operating_points", [])) == set(POINTS), "Unexpected condition/operating-point set")
    exit_code = audit.read_json(inside(root / "exit_code", root, audit))
    audit.check(type(exit_code) is int and exit_code == 0, "Missing success exit sentinel")
    artifacts = completion.get("artifact_sha256", {})
    audit.check(isinstance(artifacts, dict), "Missing completion artifact manifest")
    required = {"protocol.json", "selections.json", "all_metrics.json", "summary.json"}
    required |= {f"predictions/{condition}/seed{seed}/{dataset}{suffix}" for condition in CONDITIONS
                 for seed in SEEDS for dataset in DATASETS for suffix in (".jsonl", "_metrics.json")}
    audit.check(required.issubset(artifacts), "Completion manifest omits required prediction/metric artifacts", "input_integrity")
    for name, expected_sha in artifacts.items():
        audit.check(isinstance(name, str) and not Path(name).is_absolute(), f"Invalid artifact path: {name}", "path_safety")
        path = inside(root / name, root, audit)
        audit.read_bytes(path)
        audit.check(audit.input_sha256[str(path)] == expected_sha, f"Completion artifact SHA mismatch: {name}", "input_integrity")
    protocol = read_frozen(root / "protocol.json", "protocol_sha256", "created_utc", audit)
    selections = read_frozen(root / "selections.json", "selections_sha256", "frozen_utc", audit)
    audit.check(protocol["protocol_sha256"] == selections.get("protocol_sha256") == completion.get("protocol_sha256"),
                "Protocol linkage mismatch", "input_integrity")
    audit.check(selections["selections_sha256"] == completion.get("selections_sha256")
                and selections.get("all_training_and_tuning_completed") is True
                and selections.get("new_model_count") == 9, "Selection linkage/completion mismatch", "input_integrity")
    audit.check(set(selections.get("conditions", {})) == set(CONDITIONS), "Unexpected frozen selection conditions")
    audit.check(digest(protocol["plan"]) == protocol.get("plan_sha256"), "Plan SHA mismatch", "input_integrity")
    audit.check(protocol["plan"].get("seeds") == list(SEEDS), "Unexpected matched seeds")
    all_metrics = audit.read_json(root / "all_metrics.json")
    saved_summary = audit.read_json(root / "summary.json")
    audit.check(set(all_metrics) == set(DATASETS) and set(saved_summary["datasets"]) == set(DATASETS),
                "Unexpected evaluation datasets")
    return completion, protocol, selections, all_metrics, saved_summary


def analyze(root, output, audit):
    completion, protocol, selections, saved_all, saved_summary = inspect_completed_run(root, audit)
    original_root = Path(protocol["execution"]["baseline_root"]).resolve()
    audit.check(not output.is_relative_to(original_root) and not original_root.is_relative_to(output),
                "Analysis output overlaps the original baseline directory", "path_safety")
    thresholds = {}
    for condition in CONDITIONS:
        runs = selections["conditions"][condition]
        audit.check(sorted(r["seed"] for r in runs) == list(SEEDS), f"Missing/duplicate seeds: {condition}")
        for run in runs:
            seed = run["seed"]
            expected_kind = "baseline" if condition.startswith("baseline__") else "new"
            audit.check(run["condition"] == condition and run["kind"] == expected_kind
                        and run["best_epoch"] in (1, 2, 3), f"Selection identity/epoch mismatch: {condition}/{seed}")
            ts = run["thresholds"]
            audit.check(set(ts) == set(POINTS) and ts["fixed_0_5"] == .5, f"Unexpected thresholds: {condition}/{seed}")
            audit.check(all(type(t) in (int, float) and math.isfinite(t) and 0 <= t <= math.nextafter(1.0, 2.0)
                            for t in ts.values()), f"Invalid threshold: {condition}/{seed}")
            secondary = run["secondary_selection"]
            audit.close(secondary["threshold"], ts["validation_fpr_0_05"], f"{condition}/{seed}/secondary threshold")
            audit.check(secondary["max_fpr"] == .05 and secondary["selection_source"] == "clean_validation only"
                        and secondary["metrics"]["fpr"] <= .05,
                        f"Calibration selection violates declared validation constraint: {condition}/{seed}")
            thresholds[condition, seed] = ts
    reference_rows, groups, scenarios = {}, None, None
    recomputed, predictions, descriptive = {}, {}, {}
    for dataset in DATASETS:
        audit.check(set(saved_all[dataset]) == set(CONDITIONS)
                    and set(saved_summary["datasets"][dataset]) == set(CONDITIONS), f"Condition set mismatch: {dataset}")
        descriptive[dataset] = {}
        for condition in CONDITIONS:
            audit.check(set(saved_all[dataset][condition]) == set(map(str, SEEDS)), f"Metric seeds mismatch: {dataset}/{condition}")
            for seed in SEEDS:
                context = f"{dataset}/{condition}/seed{seed}"
                path = root / "predictions" / condition / f"seed{seed}" / f"{dataset}.jsonl"
                lines = audit.read_bytes(path).decode("utf-8").splitlines()
                audit.check(all(line.strip() for line in lines), f"Blank prediction JSONL line: {context}")
                rows = [json.loads(line) for line in lines]
                keyed = validate_prediction_rows(rows, protocol["datasets"][dataset], dataset, audit, context)
                if dataset not in reference_rows:
                    reference_rows[dataset] = keyed
                    if dataset == "boundary_all":
                        groups, scenarios = boundary_groups(list(keyed.values()), audit)
                rows = match_rows(keyed, reference_rows[dataset], dataset, audit, context)
                labels, scores = [row["label"] for row in rows], [float(row["prob"]) for row in rows]
                predictions[dataset, condition, seed] = scores
                per_file = audit.read_json(path.with_name(f"{dataset}_metrics.json"))
                audit.check(per_file["condition"] == condition and per_file["seed"] == seed
                            and per_file["dataset"] == dataset and per_file["selections_sha256"] == selections["selections_sha256"]
                            and per_file["thresholds"] == thresholds[condition, seed], f"Metric-file provenance mismatch: {context}")
                audit.check(set(per_file["metrics"]) == set(POINTS)
                            and set(saved_all[dataset][condition][str(seed)]) == set(POINTS), f"Metric operating points differ: {context}")
                for point in POINTS:
                    threshold = thresholds[condition, seed][point]
                    field = "pred" if point == "fixed_0_5" else "pred_val_fpr5"
                    audit.check(all(row[field] == int(probability >= threshold) for row, probability in zip(rows, scores)),
                                f"Stored {field} disagrees with frozen threshold: {context}", "prediction_recalculation")
                    metric = binary_metrics(labels, scores, threshold)
                    if dataset == "boundary_all":
                        metric.update(pair_accuracy(scores, threshold, groups))
                    compare_metrics(metric, per_file["metrics"][point], f"{context}/{point}/file", audit)
                    compare_metrics(metric, saved_all[dataset][condition][str(seed)][point], f"{context}/{point}/all", audit)
                    recomputed[dataset, condition, seed, point] = metric
            descriptive[dataset][condition] = {}
            for point in POINTS:
                saved = saved_summary["datasets"][dataset][condition][point]
                expected_names = set(METRICS) - ({"pair_accuracy"} if dataset != "boundary_all" else set())
                audit.check(set(saved) == expected_names, f"Summary fields differ: {dataset}/{condition}/{point}")
                descriptive[dataset][condition][point] = {}
                for name in sorted(expected_names):
                    values = [recomputed[dataset, condition, seed, point][name] for seed in SEEDS]
                    statistics_out = mean_sd(values)
                    compare_metrics(statistics_out, saved[name], f"summary/{dataset}/{condition}/{point}/{name}", audit)
                    descriptive[dataset][condition][point][name] = statistics_out
    comparisons = {}
    for name, new, reference in COMPARISONS:
        comparisons[name] = {"new_condition": new, "reference_condition": reference,
                             "delta_definition": "new minus reference, matching training seed and operating-point rule",
                             "operating_points": {}}
        for point in POINTS:
            counts, numerators = cluster_numerators(predictions, thresholds, scenarios, new, reference, point)
            bootstrap = bootstrap_scenario_deltas(counts, numerators)
            point_result = {"boundary": {}, "official_test": {}, "bootstrap": bootstrap}
            for dataset, destination in (("boundary_all", "boundary"), ("official_test", "official_test")):
                for metric in METRICS:
                    if metric == "pair_accuracy" and dataset != "boundary_all":
                        continue
                    deltas = [recomputed[dataset, new, seed, point][metric] - recomputed[dataset, reference, seed, point][metric]
                              for seed in SEEDS]
                    stats = delta_summary(deltas, metric)
                    if dataset == "boundary_all" and metric in CI_METRICS:
                        ci = bootstrap["metrics"][metric]
                        audit.close(stats["mean_delta"], ci["point_estimate"], f"cluster point/{name}/{point}/{metric}")
                        stats.update({"conditional_ci95": ci["ci95"],
                                      "conditional_ci95_percentage_points": ci["ci95_percentage_points"],
                                      "interval_includes_zero": ci["interval_includes_zero"]})
                    point_result[destination][metric] = stats
            point_result["tradeoff_checks"] = {
                "boundary_fpr_and_fnr_mean_move_in_opposite_directions":
                    point_result["boundary"]["fpr"]["mean_delta"] * point_result["boundary"]["fnr"]["mean_delta"] < 0,
                "official_f1_direction_agreement": point_result["official_test"]["f1"]["direction_agreement"],
                "boundary_fpr_direction_agreement": point_result["boundary"]["fpr"]["direction_agreement"],
                "boundary_fnr_direction_agreement": point_result["boundary"]["fnr"]["direction_agreement"],
            }
            comparisons[name]["operating_points"][point] = point_result
    for path, expected in audit.input_sha256.items():
        audit.check(file_sha256(path) == expected, f"Input changed during analysis: {path}", "input_integrity")
    return {"schema_version": 1, "completed_utc": utc(), "results_root": str(root),
            "input_protocol_sha256": protocol["protocol_sha256"], "input_selections_sha256": selections["selections_sha256"],
            "input_completion_utc": completion["completed_utc"], "analysis_source_sha256": file_sha256(__file__),
            "units": "Rates and deltas are fractions; explicitly named percentage-point fields multiply deltas by 100",
            "matched_seeds": list(SEEDS), "operating_points": list(POINTS),
            "direction_tolerance": DIRECTION_TOLERANCE,
            "bootstrap_scope": {
                "dataset": "boundary_all", "n_pairs": 600, "n_scenarios": 50,
                "draws": BOOTSTRAP_DRAWS, "seed": BOOTSTRAP_SEED,
                "metrics": list(CI_METRICS), "n_comparisons": len(COMPARISONS),
                "n_operating_points": len(POINTS), "marginal_interval_count": len(COMPARISONS) * len(POINTS) * len(CI_METRICS),
                "interpretation": "Scenario sampling uncertainty conditional on the fixed trained models and frozen operating points",
                "seed_uncertainty_included": False, "multiplicity_adjustment": "none",
                "shared_resampling": "Same ordered scenarios and random seed are used for every comparison, metric, and operating point"},
            "condition_means_and_sample_sd": descriptive, "comparisons": comparisons,
            "winner_declared": False,
            "limitations": [
                "Already-observed Boundary informed the follow-up hypotheses. This is exploratory repeated-benchmark analysis, not independent fresh-domain validation.",
                "The 32 marginal 95% intervals are unadjusted for multiple comparisons. They are descriptive, not confirmatory significance claims.",
                "The cluster intervals hold the three trained models and selected thresholds fixed. They exclude training-seed and calibration-selection uncertainty.",
                "Three seed directions and sample SD are descriptive; they do not establish reliable performance across new training seeds.",
                "An interval containing zero does not establish equivalence. An interval excluding zero does not remove multiplicity or benchmark-reuse limitations.",
                "Report official-test F1 alongside Boundary FPR/FNR/pair accuracy and balanced accuracy. No single metric declares an overall winner.",
                "Context augmentation combines wrapper wording, quoting and additional attack-language exposure in benign examples; it does not isolate reasoning about authority.",
                "Prediction rows are matched by ID with text, labels and Boundary metadata checked across conditions. Raw prepared-data digests cannot be reconstructed from prediction rows that omit source metadata.",
                "No model, tokenizer, inference, training, synthetic stress test, or new threshold selection is performed."]}


def main():
    require_docker()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--results-root", type=Path, default=Path("/workspace/improvement/results_v2"))
    parser.add_argument("--output", type=Path, default=Path("/workspace/improvement/analysis_v2"))
    args = parser.parse_args()
    root, output = args.results_root.resolve(strict=True), args.output.resolve()
    audit = Audit()
    audit.check(root.is_dir(), "Results root must be an existing directory", "path_safety")
    audit.check(not output.is_relative_to(root) and not root.is_relative_to(output),
                "Output must be separate from and outside the results directory", "path_safety")
    audit.check(not output.exists(), "Output already exists; use a fresh output directory", "path_safety")
    # Read the baseline path before creating output so a mistaken destination never touches it.
    protocol_path = inside(root / "protocol.json", root, audit)
    baseline = Path(audit.read_json(protocol_path)["execution"]["baseline_root"]).resolve()
    audit.check(not output.is_relative_to(baseline) and not baseline.is_relative_to(output),
                "Output cannot overlap the preserved original baseline tree", "path_safety")
    output.mkdir(parents=True, exist_ok=False)
    try:
        result = analyze(root, output, audit)
        write_json(output / "compactanalysis.json", result)
        write_json(output / "checks.json", audit.report("passed"))
        write_json(output / "completion.json", {
            "status": "complete", "completed_utc": utc(), "exit_code": 0,
            "compactanalysis_sha256": file_sha256(output / "compactanalysis.json"),
            "checks_sha256": file_sha256(output / "checks.json"),
            "saved_score_only": True, "input_files_unchanged": True})
        print(f"ANALYSIS_COMPLETE {output} checks={sum(audit.passed.values())}", flush=True)
    except Exception as exc:
        if not audit.failures:
            audit.failures.append({"category": "runtime", "message": f"{type(exc).__name__}: {exc}"})
        if not (output / "checks.json").exists():
            write_json(output / "checks.json", audit.report("failed"))
        print(f"ANALYSIS_FAILED {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        raise


if __name__ == "__main__":
    main()
