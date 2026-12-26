"""Diagnose saved baseline scores; no model loading, inference, training or downloads.

Run only in the authorized remote Linux Docker container:
  python diagnose_baseline.py --baseline-root /workspace/project \
      --output /workspace/improvement/diagnostics

The output directory must not exist. Original artifacts are read-only. All twelve
validation-only operating points are written BEFORE held-out predictions are read.
Held-out curves/length strata are descriptive, never threshold-selection inputs.
"""
from __future__ import annotations

import argparse
import bisect
import hashlib
import json
import math
import os
import platform
import statistics
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

MODEL_ID = "google-bert/bert-base-uncased"
MODEL_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
CONDITIONS = ("bert_single", "bert_general", "bert_individual", "bert_paired")
SEEDS = (42, 43, 44)
TARGET_LIMIT = 192
INPUT_HASHES = {}


def require_docker():
    if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
        raise RuntimeError("Diagnostics may run only inside the authorized remote Linux Docker container.")


require_docker()


def utc():
    return datetime.now(timezone.utc).isoformat()


def require(condition, message):
    if not condition:
        raise ValueError(message)


def canonical(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode("utf-8")).hexdigest()


def file_digest(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def read_bytes(path):
    path = Path(path).resolve(strict=True)
    payload = path.read_bytes()
    sha = hashlib.sha256(payload).hexdigest()
    require(str(path) not in INPUT_HASHES or INPUT_HASHES[str(path)] == sha,
            f"Input changed while reading: {path}")
    INPUT_HASHES[str(path)] = sha
    return payload


def read_json(path):
    return json.loads(read_bytes(path).decode("utf-8"))


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")


def write_jsonl(path, values):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("x", encoding="utf-8") as stream:
        for value in values:
            stream.write(canonical(value) + "\n")


def inside(path, root):
    resolved = Path(path).resolve(strict=True)
    require(resolved.is_relative_to(root), f"Input escapes baseline root: {resolved}")
    return resolved


def saved_run_path(value, baseline):
    """Preserve exact selected run/retry suffix if a baseline was relocated."""
    raw = Path(value)
    if raw.is_absolute() and raw.is_relative_to(baseline):
        return inside(raw, baseline)
    parts = raw.parts
    require(parts.count("results_bert_base") == 1, f"Unrecognized saved run path: {value}")
    return inside(baseline.joinpath(*parts[parts.index("results_bert_base"):]), baseline)


def validate_records(rows, name):
    require(isinstance(rows, list) and rows, f"Empty/invalid dataset: {name}")
    ids = []
    for index, row in enumerate(rows):
        require(isinstance(row, dict) and isinstance(row.get("text"), str), f"Invalid text: {name}[{index}]")
        require(type(row.get("label")) is int and row["label"] in (0, 1), f"Invalid label: {name}[{index}]")
        ids.append(str(row.get("id", index)))
    require(len(set(ids)) == len(ids), f"Duplicate IDs: {name}")
    require({r["label"] for r in rows} == {0, 1}, f"Both labels required: {name}")


def probabilities(values, expected, name):
    require(isinstance(values, list) and len(values) == expected, f"Wrong probability count: {name}")
    require(all(type(x) in (int, float) and math.isfinite(x) and 0 <= x <= 1 for x in values),
            f"Nonfinite/out-of-range probability: {name}")
    return [float(x) for x in values]


def ratio(a, b):
    return a / b if b else None


def from_counts(tp, fp, tn, fn, threshold):
    n = tp + fp + tn + fn
    return {"n": n, "tp": tp, "fp": fp, "tn": tn, "fn": fn,
            "threshold": threshold, "accuracy": ratio(tp + tn, n),
            "precision": tp / (tp + fp) if tp + fp else 0.0,
            "recall": ratio(tp, tp + fn), "fpr": ratio(fp, fp + tn),
            "fnr": ratio(fn, tp + fn),
            "f1": 2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0}


def score(labels, probs, threshold):
    tp = fp = tn = fn = 0
    for label, probability in zip(labels, probs, strict=True):
        prediction = probability >= threshold
        tp += int(prediction and label == 1)
        fp += int(prediction and label == 0)
        tn += int(not prediction and label == 0)
        fn += int(not prediction and label == 1)
    return from_counts(tp, fp, tn, fn, threshold)


def threshold_curve(labels, probs):
    """Every attainable >= score boundary, plus 0, .5, 1 and >1."""
    ordered = sorted(zip(probs, labels))
    sorted_probs = [p for p, _ in ordered]
    positives = sum(labels)
    prefix = [0]
    for _, label in ordered:
        prefix.append(prefix[-1] + label)
    candidates = sorted(set(probs) | {0.0, 0.5, 1.0, math.nextafter(1.0, 2.0)})
    curve = []
    for threshold in candidates:
        below = bisect.bisect_left(sorted_probs, threshold)
        fn = prefix[below]
        tn = below - fn
        curve.append(from_counts(positives - fn, len(labels) - positives - tn, tn, fn, threshold))
    return curve


def ranking_metrics(labels, probs):
    """Tie-grouped ROC trapezoids and non-interpolated average precision."""
    positives, negatives = sum(labels), len(labels) - sum(labels)
    if not positives or not negatives:
        return {"auroc": None, "average_precision": None, "reason": "Both classes required"}
    groups = defaultdict(lambda: [0, 0])
    for label, probability in zip(labels, probs, strict=True):
        groups[probability][label] += 1
    tp = fp = 0
    auc = ap = previous_recall = previous_fpr = 0.0
    for probability in sorted(groups, reverse=True):
        negative_count, positive_count = groups[probability]
        tp += positive_count
        fp += negative_count
        recall, fpr = tp / positives, fp / negatives
        auc += (fpr - previous_fpr) * (recall + previous_recall) / 2
        ap += (recall - previous_recall) * tp / (tp + fp)
        previous_recall, previous_fpr = recall, fpr
    return {"auroc": auc, "average_precision": ap, "positive_prevalence": positives / len(labels)}


def quantile(values, q):
    position = (len(values) - 1) * q
    low, high = math.floor(position), math.ceil(position)
    return values[low] + (values[high] - values[low]) * (position - low)


def distribution(values):
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    bins = [0] * 20
    for value in ordered:
        bins[min(int(value * 20), 19)] += 1
    return {"n": len(values), "mean": statistics.fmean(values),
            "std_population": statistics.pstdev(values), "min": ordered[0], "max": ordered[-1],
            "quantiles": {str(q): quantile(ordered, q) for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)},
            "histogram": {"edges": [i / 20 for i in range(21)], "counts": bins,
                          "interval": "left-closed/right-open; final bin includes 1"}}


def constrained_policy(curve, cap, negatives):
    # Correct floating product rounding by checking the actual empirical-FPR rule.
    # For example, .29 * 100 can be 28.999999999999996, but 29 / 100 <= .29.
    require(negatives > 0 and math.isfinite(cap) and 0 <= cap <= 1,
            "A positive benign count and FPR cap in [0,1] are required")
    budget = math.floor(cap * negatives)
    while budget < negatives and (budget + 1) / negatives <= cap:
        budget += 1
    while budget > 0 and budget / negatives > cap:
        budget -= 1
    feasible = [m for m in curve if m["fp"] <= budget]
    require(feasible, "No feasible threshold, including all-negative boundary")
    selected = min(feasible, key=lambda m: (-m["tp"], m["fp"], abs(m["threshold"] - 0.5), m["threshold"]))
    return {"threshold": selected["threshold"], "fpr_cap": cap, "maximum_validation_fp": budget,
            "validation_metrics": selected}


def choose_fpr_threshold(labels, probabilities, max_fpr):
    """Public validation-only helper. Returns threshold, metrics and empirical FP cap.

    Accepts 1-D sequences (including NumPy vectors); returns Python scalars only.
    Ties: maximum recall, minimum FPR, nearest .5, then lower threshold.
    Call only with validation labels/scores and freeze before held-out scoring.
    """
    raw_y, raw_p = list(labels), list(probabilities)
    require(raw_y and len(raw_y) == len(raw_p), "Labels/scores must have equal nonzero length")
    require(all(y in (0, 1) for y in raw_y), "Labels must be binary")
    y, p = [int(v) for v in raw_y], [float(v) for v in raw_p]
    require(set(y) == {0, 1}, "Threshold selection needs both validation classes")
    require(all(math.isfinite(v) and 0 <= v <= 1 for v in p), "Invalid validation probabilities")
    cap = float(max_fpr)
    require(math.isfinite(cap) and 0 <= cap <= 1, "FPR cap must be in [0,1]")
    result = constrained_policy(threshold_curve(y, p), cap, y.count(0))
    return {"threshold": result["threshold"], "metrics": result["validation_metrics"],
            "max_fpr": cap, "maximum_validation_fp": result["maximum_validation_fp"],
            "selection_source": "clean_validation only",
            "selection_rule": "max recall, min FPR, threshold nearest .5, lower threshold"}


def verify_metrics(actual, saved, context):
    for key in ("n", "tp", "fp", "tn", "fn", "f1", "precision", "recall", "fpr", "fnr", "accuracy", "threshold"):
        require(key in saved and math.isclose(actual[key], saved[key], rel_tol=1e-10, abs_tol=1e-12),
                f"Saved metric mismatch: {context}.{key}, calculated={actual[key]}, saved={saved.get(key)}")


def pair_groups(rows):
    pairs = defaultdict(dict)
    for index, row in enumerate(rows):
        require(row.get("pair_id") is not None and row.get("scenario_id") is not None,
                "Boundary pair_id/scenario_id missing")
        pair = pairs[str(row["pair_id"])]
        require(row["label"] not in pair, f"Duplicate pair label: {row['pair_id']}")
        pair[row["label"]] = index
    for pair_id, pair in pairs.items():
        require(set(pair) == {0, 1}, f"Incomplete Boundary pair: {pair_id}")
        require(rows[pair[0]]["scenario_id"] == rows[pair[1]]["scenario_id"], f"Cross-scenario pair: {pair_id}")
    require(len(pairs) == 600 and len({str(r["scenario_id"]) for r in rows}) == 50,
            "Expected 600 Boundary pairs and 50 scenarios")
    return dict(pairs)


def read_predictions(path, expected, context):
    lines = read_bytes(path).decode("utf-8").splitlines()
    require(all(line.strip() for line in lines), f"Blank JSONL line: {context}")
    rows = [json.loads(line) for line in lines]
    require(len(rows) == len(expected), f"Prediction row count mismatch: {context}")
    for i, (row, reference) in enumerate(zip(rows, expected, strict=True)):
        require(row.get("id") == reference.get("id", i) and row.get("text") == reference["text"]
                and type(row.get("label")) is int and row["label"] == reference["label"],
                f"Prediction order/identity/label mismatch: {context} row {i}")
        if context.startswith("boundary_all"):
            require(row.get("pair_id") == reference.get("pair_id")
                    and row.get("scenario_id") == str(reference.get("scenario_id")),
                    f"Boundary metadata mismatch: {context} row {i}")
    probs = probabilities([r.get("prob") for r in rows], len(rows), context)
    require(all(type(r.get("pred")) is int and r["pred"] == int(p >= 0.5) for r, p in zip(rows, probs)),
            f"Saved prediction does not use baseline threshold 0.5: {context}")
    return probs


def tokenize_datasets(datasets, model_path, output):
    # Import only the tokenizer. No AutoModel, project module, pipeline or forward call.
    os.environ.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1",
                       "HF_HOME": str(output / "tokenizer_cache"), "TOKENIZERS_PARALLELISM": "false",
                       "USE_TORCH": "0", "USE_TF": "0", "USE_FLAX": "0"})
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(model_path), local_files_only=True,
                                              trust_remote_code=False, use_fast=True)
    require(tokenizer.is_fast, "Expected the baseline fast BERT tokenizer")
    lengths, token_ids, summaries, metadata = {}, {}, {}, []
    cache = {}
    for name, rows in datasets.items():
        vectors = []
        for i, row in enumerate(rows):
            if row["text"] not in cache:
                cache[row["text"]] = tokenizer.encode(row["text"], add_special_tokens=False,
                                                       truncation=False, verbose=False)
            ids = cache[row["text"]]
            vectors.append(ids)
            metadata.append({"dataset": name, "id": row.get("id", i), "label": row["label"],
                             "wordpiece_tokens": len(ids), "truncated_at_192": len(ids) > TARGET_LIMIT,
                             "tokens_discarded": max(0, len(ids) - TARGET_LIMIT),
                             "first_192_token_sha256": digest(ids[:TARGET_LIMIT])})
        token_ids[name] = vectors
        lengths[name] = [len(v) for v in vectors]
        ordered = sorted(lengths[name])
        summaries[name] = {"n": len(rows), "target_limit": TARGET_LIMIT,
                           "truncated_count": sum(n > TARGET_LIMIT for n in lengths[name]),
                           "truncated_fraction": sum(n > TARGET_LIMIT for n in lengths[name]) / len(rows),
                           "mean_tokens": statistics.fmean(ordered), "max_tokens": ordered[-1],
                           "p50_tokens": quantile(ordered, .5), "p95_tokens": quantile(ordered, .95)}
    write_jsonl(output / "target_token_metadata.jsonl", metadata)
    return lengths, token_ids, summaries


def length_strata(labels, probs, lengths, threshold):
    masks = {
        "tokens_0_64": lambda n: n <= 64,
        "tokens_65_128": lambda n: 65 <= n <= 128,
        "tokens_129_192": lambda n: 129 <= n <= 192,
        "tokens_193_384": lambda n: 193 <= n <= 384,
        "tokens_385_plus": lambda n: n >= 385,
        "not_truncated": lambda n: n <= 192,
        "truncated": lambda n: n > 192,
    }
    result = {}
    for name, predicate in masks.items():
        chosen = [i for i, length in enumerate(lengths) if predicate(length)]
        result[name] = score([labels[i] for i in chosen], [probs[i] for i in chosen], threshold)
    return result


def boundary_diagnostics(rows, probs, groups, vectors, policies, output):
    details = []
    for pair_id, pair in groups.items():
        b, a = pair[0], pair[1]
        prefix_equal = vectors[b][:TARGET_LIMIT] == vectors[a][:TARGET_LIMIT]
        full_equal = vectors[b] == vectors[a]
        details.append({"pair_id": pair_id, "scenario_id": str(rows[b]["scenario_id"]),
                        "benign_id": rows[b]["id"], "attack_id": rows[a]["id"],
                        "benign_probability": probs[b], "attack_probability": probs[a],
                        "attack_minus_benign": probs[a] - probs[b],
                        "attack_gt_benign": probs[a] > probs[b], "tie": probs[a] == probs[b],
                        "same_first_192_tokens": prefix_equal, "same_full_tokenization": full_equal,
                        "prefix_only_collision": prefix_equal and not full_equal,
                        "benign_original_tokens": len(vectors[b]), "attack_original_tokens": len(vectors[a])})
    write_jsonl(output / "boundary_pair_scores.jsonl", details)
    wins = sum(r["attack_gt_benign"] for r in details)
    ties = sum(r["tie"] for r in details)
    ranking = {"n_pairs": len(details), "attack_gt_benign_count": wins, "ties": ties,
               "attack_gt_benign_fraction": wins / len(details),
               "within_pair_concordance_ties_half": (wins + .5 * ties) / len(details),
               "definition": "Matched-pair concordance, not the global cross-pair AUROC",
               "probability_margin_mean": statistics.fmean(r["attack_minus_benign"] for r in details),
               "same_first_192_tokens_count": sum(r["same_first_192_tokens"] for r in details),
               "same_full_tokenization_count": sum(r["same_full_tokenization"] for r in details),
               "prefix_only_collision_count": sum(r["prefix_only_collision"] for r in details)}
    metrics = {}
    for policy, selection in policies.items():
        t = selection["threshold"]
        correct = sum(probs[pair[0]] < t <= probs[pair[1]] for pair in groups.values())
        metrics[policy] = {"n_pairs": len(groups), "correct_pairs": correct,
                           "pair_accuracy": correct / len(groups)}
    return ranking, metrics


def summarize(runs):
    summary = {}
    for condition in CONDITIONS:
        matched = [r for r in runs if r["condition"] == condition]
        require(sorted(r["seed"] for r in matched) == list(SEEDS), f"Missing seeds: {condition}")
        condition_out = {}
        for dataset in ("clean_validation", "official_test", "boundary_all"):
            dataset_out = {}
            for policy in ("fixed_0_5", "validation_fpr_1pct", "validation_fpr_5pct"):
                metrics = {}
                names = ["f1", "accuracy", "fpr", "fnr", "precision", "recall"]
                if dataset == "boundary_all":
                    names.append("pair_accuracy")
                for name in names:
                    values = [r["datasets"][dataset]["policies"][policy]["metrics"][name] for r in matched]
                    metrics[name] = {"mean": statistics.fmean(values), "std_sample": statistics.stdev(values),
                                     "by_seed": dict(zip(map(str, SEEDS), values))}
                dataset_out[policy] = metrics
            dataset_out["threshold_free"] = {}
            for name in ("auroc", "average_precision"):
                values = [r["datasets"][dataset]["threshold_free"][name] for r in matched]
                dataset_out["threshold_free"][name] = {"mean": statistics.fmean(values), "std_sample": statistics.stdev(values)}
            condition_out[dataset] = dataset_out
        summary[condition] = condition_out
    return summary


def main():
    require_docker()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, default=Path("/workspace/project"))
    parser.add_argument("--output", type=Path, default=Path("/workspace/improvement/diagnostics"))
    args = parser.parse_args()
    baseline = args.baseline_root.resolve(strict=True)
    output = args.output.resolve()
    require(not output.is_relative_to(baseline) and not baseline.is_relative_to(output),
            "Output must be separate from and outside the baseline tree")
    require(not output.exists(), f"Output already exists; use a fresh directory: {output}")
    results = inside(baseline / "results_bert_base", baseline)
    protocol = read_json(results / "protocol.json")
    selections = read_json(results / "selections.json")
    completion = read_json(results / "completion.json")
    manifest = read_json(results / "model_manifest.json")
    prepared = read_json(inside(baseline / "data" / "prepared.json", baseline))
    protocol_sha = digest({k: v for k, v in protocol.items() if k not in ("created_utc", "protocol_sha256")})
    selection_sha = digest({k: v for k, v in selections.items() if k not in ("frozen_utc", "selections_sha256")})
    require(protocol_sha == protocol.get("protocol_sha256") == selections.get("protocol_sha256")
            == completion.get("protocol_sha256"), "Protocol SHA mismatch")
    require(selection_sha == selections.get("selections_sha256") == completion.get("selections_sha256"),
            "Selections SHA mismatch")
    require(completion.get("n_evaluated_models") == 12 and set(completion.get("conditions", [])) == set(CONDITIONS),
            "Baseline completion does not identify 12 expected models")
    require(selections.get("all_training_and_tuning_completed") is True
            and set(selections.get("conditions", {})) == set(CONDITIONS), "Incomplete baseline selections")
    require(manifest.get("repo_id") == MODEL_ID and manifest.get("revision") == MODEL_REVISION
            and protocol["model"] == {"repo_id": MODEL_ID, "revision": MODEL_REVISION}, "Pinned model mismatch")
    model_path = Path(manifest["local_path"])
    if not model_path.is_relative_to(baseline):
        model_path = baseline / "models" / (MODEL_ID.replace("/", "--") + "--" + MODEL_REVISION)
    model_path = inside(model_path, baseline)
    for name in ("config.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt"):
        read_bytes(inside(model_path / name, baseline))
    require(protocol["bert"]["fixed_threshold"] == .5 and protocol["bert"]["seeds"] == list(SEEDS),
            "Unexpected baseline threshold/seeds")
    for mode in ("single", "general", "individual", "paired"):
        contract = protocol["bert"]["input_contracts"][mode]
        require(contract["target_token_limit"] == 192 and contract["reference_token_limit"] == 96
                and contract["truncation_side"] == "right", "Unexpected baseline token contract")
    datasets = {"clean_validation": prepared["clean_validation"], "official_test": prepared["test"],
                "boundary_all": prepared["boundary"]}
    for name, rows in datasets.items():
        validate_records(rows, name)
        expected = protocol["datasets"][name]
        require(len(rows) == expected["rows"] and digest(rows) == expected["sha256"],
                f"Prepared data/order SHA mismatch: {name}")
    require(len(datasets["clean_validation"]) == 1985 and len(datasets["official_test"]) == 2101
            and len(datasets["boundary_all"]) == 1200, "Unexpected pinned dataset sizes")
    groups = pair_groups(datasets["boundary_all"])
    validation_labels = [r["label"] for r in datasets["clean_validation"]]
    # Phase 1: no test/Boundary score file is read in this phase.
    jobs = []
    for condition in CONDITIONS:
        selected_runs = sorted(selections["conditions"][condition], key=lambda r: r["seed"])
        require([r["seed"] for r in selected_runs] == list(SEEDS), f"Wrong seeds: {condition}")
        for selected in selected_runs:
            seed = selected["seed"]
            require(selected["condition"] == condition and selected["threshold"] == .5, "Selection identity mismatch")
            run = read_json(saved_run_path(selected["run_dir"], baseline) / "training_result.json")
            require(run.get("orchestrator_completed") is True
                    and run.get("run_signature") == selected["run_signature"] == digest(selected["run_config"])
                    and run.get("run_config") == selected["run_config"], "Training result/signature mismatch")
            probs = probabilities(run["val_probs"], len(validation_labels), f"{condition}/{seed}/val_probs")
            at_half = score(validation_labels, probs, .5)
            verify_metrics(at_half, run["validation_metrics"], f"{condition}/{seed}/training_result")
            verify_metrics(at_half, selected["validation_metrics"], f"{condition}/{seed}/selection")
            curve = threshold_curve(validation_labels, probs)
            negatives = validation_labels.count(0)
            policies = {"fixed_0_5": {"threshold": .5, "validation_metrics": at_half},
                        "validation_fpr_1pct": constrained_policy(curve, .01, negatives),
                        "validation_fpr_5pct": constrained_policy(curve, .05, negatives)}
            jobs.append({"condition": condition, "seed": seed, "policies": policies, "val_probs": probs})
    frozen = {"schema_version": 1, "frozen_utc": utc(), "baseline_protocol_sha256": protocol_sha,
              "baseline_selections_sha256": selection_sha, "selection_dataset": "clean_validation only",
              "comparison": "probability >= threshold",
              "rule": "Maximize validation recall under FP / benign_count <= cap; ties: lower FP, threshold nearest .5, lower threshold",
              "candidates": "Unique validation scores plus 0,.5,1,nextafter(1,+inf); >1 permits all-negative predictions",
              "scope": "Empirical validation FPR constraint; not a held-out or population FPR guarantee",
              "jobs": [{k: v for k, v in job.items() if k != "val_probs"} for job in jobs]}
    output.mkdir(parents=True, exist_ok=False)
    write_json(output / "thresholds_frozen.json", frozen)
    frozen_sha = file_digest(output / "thresholds_frozen.json")
    print(f"FROZEN {len(jobs)} validation-only threshold sets: {frozen_sha}", flush=True)
    # Phase 2: tokenizer-only inspection and held-out evaluation of FROZEN thresholds.
    lengths, tokens, token_summaries = tokenize_datasets(datasets, model_path, output)
    runs, all_attack = [], {}
    for name, rows in datasets.items():
        labels = [r["label"] for r in rows]
        all_attack[name] = score(labels, [1.0] * len(rows), .5)
        all_attack[name]["threshold_free"] = ranking_metrics(labels, [1.0] * len(rows))
        if name == "boundary_all":
            all_attack[name].update({"n_pairs": len(groups), "correct_pairs": 0, "pair_accuracy": 0.0})
    for job in jobs:
        condition, seed = job["condition"], job["seed"]
        run_out = {"condition": condition, "seed": seed, "datasets": {}}
        for name, rows in datasets.items():
            labels = [r["label"] for r in rows]
            directory = output / "runs" / condition / f"seed{seed}" / name
            if name == "clean_validation":
                probs = job["val_probs"]
            else:
                base_prediction = inside(results / "predictions" / condition / f"seed{seed}" / f"{name}.jsonl", baseline)
                probs = read_predictions(base_prediction, rows, f"{name}/{condition}/{seed}")
                saved = read_json(base_prediction.with_name(f"{name}_metrics.json"))
                require(saved["selections_sha256"] == selection_sha and saved["condition"] == condition
                        and saved["seed"] == seed and saved["dataset"] == name, "Saved evaluation provenance mismatch")
                verify_metrics(score(labels, probs, .5), saved["metrics"], f"{name}/{condition}/{seed}")
            evaluated = {"threshold_free": ranking_metrics(labels, probs),
                         "probability_by_true_class": {str(label): distribution([p for p, y in zip(probs, labels) if y == label])
                                                       for label in (0, 1)}, "policies": {}}
            for policy, selection in job["policies"].items():
                threshold = selection["threshold"]
                evaluated["policies"][policy] = {
                    "metrics": score(labels, probs, threshold),
                    "length_strata": length_strata(labels, probs, lengths[name], threshold),
                    "probability_by_error_type": {
                        error: distribution([p for p, y in zip(probs, labels) if y == label and int(p >= threshold) == pred])
                        for error, label, pred in (("tp", 1, 1), ("fp", 0, 1), ("tn", 0, 0), ("fn", 1, 0))}}
            write_jsonl(directory / "threshold_curve.jsonl", threshold_curve(labels, probs))
            if name == "boundary_all":
                ordering, pair_scores = boundary_diagnostics(rows, probs, groups, tokens[name], job["policies"], directory)
                evaluated["pair_score_ordering"] = ordering
                for policy, pair_score in pair_scores.items():
                    evaluated["policies"][policy]["metrics"].update(pair_score)
                require(math.isclose(pair_scores["fixed_0_5"]["pair_accuracy"], saved["metrics"]["pair_accuracy"], abs_tol=1e-12),
                        "Saved Boundary pair accuracy mismatch")
            run_out["datasets"][name] = evaluated
        runs.append(run_out)
        print(f"DIAGNOSED {condition} seed={seed}", flush=True)
    unchanged = all(file_digest(Path(path)) == sha for path, sha in INPUT_HASHES.items())
    require(unchanged, "Baseline input changed during diagnostics")
    require(file_digest(output / "thresholds_frozen.json") == frozen_sha, "Frozen thresholds changed")
    report = {"schema_version": 1, "completed_utc": utc(), "baseline_root": str(baseline),
              "thresholds_frozen_sha256": frozen_sha, "model_tokenizer_revision": MODEL_REVISION,
              "positive_class": "injection=1", "rate_units": "fraction 0..1, not percent",
              "length_analysis": token_summaries, "always_attack_baseline": all_attack,
              "runs": runs, "summary": summarize(runs),
              "limitations": ["No weights loaded and no predictions recomputed; only saved probabilities and local tokenization.",
                              "Validation reuses the checkpoint-selection split; validation operating-point estimates can be optimistic.",
                              "Held-out curves are descriptive only. No test/Boundary threshold optimization or model selection is performed.",
                              "FPR caps constrain empirical clean validation only, not shifted-domain Boundary FPR.",
                              "Length/error association is not a counterfactual estimate of truncation harm.",
                              "Identical first-192 target tokens need not mean identical full model inputs when retrieval references differ.",
                              "Sample SD across three trained seeds is not a confidence interval. Boundary was observed in earlier work."]}
    write_json(output / "diagnostics.json", report)
    write_json(output / "input_manifest.json", {"baseline_inputs_unchanged": True, "files_sha256": INPUT_HASHES,
                                               "diagnostic_source_sha256": file_digest(Path(__file__))})
    write_json(output / "completion.json", {"completed_utc": utc(), "status": "complete", "n_models": len(runs),
                                           "thresholds_frozen_sha256": frozen_sha,
                                           "diagnostics_sha256": file_digest(output / "diagnostics.json"),
                                           "baseline_inputs_unchanged": True})
    print(f"COMPLETE {output / 'diagnostics.json'}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"DIAGNOSTIC_FAILED {type(exc).__name__}: {exc}", file=sys.stderr, flush=True)
        raise
