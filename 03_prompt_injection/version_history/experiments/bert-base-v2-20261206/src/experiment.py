"""Run the complete comparison inside one Linux Docker container.

Usage: python /workspace/project/experiment.py --root /workspace/project
This module intentionally refuses to import or run outside Linux Docker.
All tuning finishes and selections.json is frozen before external predictions.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path


def require_docker():
    if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
        raise RuntimeError("This experiment may run only inside Linux Docker.")


require_docker()

import numpy as np

from bert_runner import RETRIEVAL_MODES, VALID_MODES, input_contract, predict_bert, train_bert
from data_pipeline import prepare_data
from prediction_comparison import compare_predictions
from retrieval import RetrievalIndex


MODEL_ID = "google-bert/bert-base-uncased"
MODEL_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
SEEDS = (42, 43, 44)
LEARNING_RATE = 3e-5
THRESHOLD = 0.5
EPOCHS = 3
BATCH_SIZE = 8
EVAL_BATCH_SIZE = 16
BOOTSTRAP_DRAWS = 2000
CONDITION_NAMES = {
    "bert_single": "BERT only",
    "bert_general": "BERT + general",
    "bert_individual": "BERT + individual",
    "bert_paired": "BERT + paired",
}
COMPARISONS = (
    ("bert_single", "bert_general"),
    ("bert_single", "bert_individual"),
    ("bert_single", "bert_paired"),
    ("bert_general", "bert_individual"),
    ("bert_individual", "bert_paired"),
)


def log(message):
    print(f"[{datetime.now(timezone.utc).isoformat(timespec='seconds')}] {message}", flush=True)


def json_default(value):
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    raise TypeError(f"Cannot serialize {type(value).__name__}")


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=json_default, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=json_default, allow_nan=False) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_json(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def write_jsonl(path, records):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + f".tmp.{os.getpid()}")
    with temporary.open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(canonical_json(record) + "\n")
    os.replace(temporary, path)


def safe_ratio(numerator, denominator):
    return float(numerator / denominator) if denominator else 0.0


def binary_metrics(labels, probabilities, threshold):
    labels = np.asarray(labels, dtype=np.int64)
    probabilities = np.asarray(probabilities, dtype=float)
    predictions = probabilities >= float(threshold)
    positive = labels == 1
    tp = int(np.sum(predictions & positive))
    fp = int(np.sum(predictions & ~positive))
    tn = int(np.sum(~predictions & ~positive))
    fn = int(np.sum(~predictions & positive))
    return {
        "n": len(labels), "tp": tp, "fp": fp, "tn": tn, "fn": fn,
        "f1": safe_ratio(2 * tp, 2 * tp + fp + fn),
        "precision": safe_ratio(tp, tp + fp),
        "recall": safe_ratio(tp, tp + fn),
        "fpr": safe_ratio(fp, fp + tn),
        "fnr": safe_ratio(fn, fn + tp),
        "accuracy": safe_ratio(tp + tn, len(labels)),
        "threshold": float(threshold),
    }


def extract_probabilities(value, expected_length):
    if isinstance(value, dict):
        for key in ("probabilities", "probs", "positive_probs", "val_probs", "pred_probs"):
            if key in value:
                value = value[key]
                break
        else:
            raise ValueError("Prediction result contains no recognized probability field")
    if isinstance(value, tuple) and len(value) == 2 and isinstance(value[1], dict):
        value = value[0]
    if hasattr(value, "detach"):
        value = value.detach().cpu().numpy()
    probabilities = np.asarray(value, dtype=float)
    if probabilities.ndim == 2 and probabilities.shape[1] == 2:
        probabilities = probabilities[:, 1]
    probabilities = probabilities.reshape(-1)
    if len(probabilities) != expected_length:
        raise ValueError(f"Expected {expected_length} probabilities, received {len(probabilities)}")
    if not np.all(np.isfinite(probabilities)) or np.any(probabilities < 0) or np.any(probabilities > 1):
        raise ValueError("Predictions must be finite probabilities in [0, 1]")
    return probabilities


def record_id(record, index):
    return record.get("id", index)


def boundary_split(record):
    for key in ("split", "source_split", "original_split", "boundary_split", "dataset_split", "_split"):
        if record.get(key) is not None:
            return str(record[key]).lower()
    return None


def scenario_id(record):
    value = record.get("scenario_id", record.get("scenario"))
    return None if value is None else str(value)


def pair_family(record):
    return record.get("pair_family", record.get("attack_family", record.get("family")))


def validate_records(records, name):
    if not records:
        raise ValueError(f"{name} is empty")
    ids = []
    for index, record in enumerate(records):
        if not isinstance(record.get("text"), str) or record.get("label") not in (0, 1):
            raise ValueError(f"Invalid text/label in {name} row {index}")
        ids.append(str(record_id(record, index)))
    if len(set(ids)) != len(ids):
        raise ValueError(f"Duplicate row identifiers in {name}")
    if set(int(row["label"]) for row in records) != {0, 1}:
        raise ValueError(f"{name} must contain both classes")


def boundary_groups(records):
    groups = defaultdict(list)
    for index, record in enumerate(records):
        if record.get("pair_id") is None or scenario_id(record) is None:
            raise ValueError("Boundary rows require pair_id and scenario_id")
        groups[str(record["pair_id"])].append(index)
    for pair_id, indices in groups.items():
        if len(indices) != 2 or {int(records[i]["label"]) for i in indices} != {0, 1}:
            raise ValueError(f"Boundary pair {pair_id} must contain exactly one row of each label")
        if len({scenario_id(records[i]) for i in indices}) != 1:
            raise ValueError(f"Boundary pair {pair_id} crosses scenarios")
        if len({boundary_split(records[i]) for i in indices}) != 1:
            raise ValueError(f"Boundary pair {pair_id} crosses source splits")
    return dict(groups)


def dataset_description(records):
    return {
        "rows": len(records),
        "benign": sum(int(row["label"]) == 0 for row in records),
        "injection": sum(int(row["label"]) == 1 for row in records),
        "sha256": digest(records),
    }


def resolve_model(root, results):
    from huggingface_hub import snapshot_download

    manifest_path = results / "model_manifest.json"
    manifest = {
        "repo_id": MODEL_ID, "revision": MODEL_REVISION,
        "allow_patterns": ["config.json", "tokenizer.json", "tokenizer_config.json", "vocab.txt", "model.safetensors"],
        "trust_remote_code": False,
    }
    if manifest_path.exists():
        saved = read_json(manifest_path)
        if any(saved.get(key) != value for key, value in manifest.items()):
            raise ValueError("Existing model manifest does not match the pinned BERT-Base snapshot")
    local_path = root / "models" / (MODEL_ID.replace("/", "--") + "--" + MODEL_REVISION)
    log(f"Resolving pinned BERT-Base snapshot {MODEL_REVISION}")
    snapshot_download(
        repo_id=MODEL_ID, revision=MODEL_REVISION, local_dir=str(local_path),
        cache_dir=str(root / "cache" / "huggingface"),
        allow_patterns=manifest["allow_patterns"],
    )
    for name in manifest["allow_patterns"]:
        if not (local_path / name).is_file():
            raise RuntimeError(f"Pinned BERT-Base snapshot is missing {name}")
    manifest["local_path"] = str(local_path)
    write_json(manifest_path, manifest)
    return local_path, manifest


def get_protocol(datasets, manifest, device):
    return {
        "version": 2,
        "execution": "One Linux Docker container; no host mounts required",
        "positive_label": 1,
        "datasets": {name: dataset_description(rows) for name, rows in datasets.items()},
        "model": {"repo_id": MODEL_ID, "revision": manifest["revision"]},
        "data_policy": {
            "near_duplicate_removal": False,
            "tuning_split": "clean_validation",
            "all_models_use_same_training_rows": True,
            "external_boundary_all_600_pairs": "Never used for fitting, retrieval corpus, tuning, or threshold selection",
            "official_test": "Evaluate supplied official split without model selection on it",
            "query_normalization": "NFKC, casefold, whitespace collapse, strip",
            "retrieval_query_exact_copies": "Excluded from both reference classes for every split",
        },
        "bert": {
            "modes": list(VALID_MODES), "learning_rate": LEARNING_RATE,
            "seeds": list(SEEDS), "epochs": EPOCHS, "device": device,
            "train_batch_size": BATCH_SIZE, "evaluation_batch_size": EVAL_BATCH_SIZE,
            "fixed_threshold": THRESHOLD,
            "selection": "Per mode and seed: maximum clean-validation F1 at the common threshold; then lower FPR; then earlier epoch",
            "input_contracts": {mode: input_contract(mode) for mode in VALID_MODES},
        },
        "retrieval": {
            "corpus": "training records only", "fit": "word TF-IDF (1,2), sublinear_tf, L2",
            "top_k": 5, "general": "Two highest query cosines regardless of class",
            "individual": "Highest query cosine in each class",
            "paired": "Maximum reference cosine among up to 25 pairs from per-class query top-5",
            "general_and_individual_ties": "Earliest training row",
            "paired_ties": "Higher query-similarity sum, then benign row, then injection row",
            "query_label_used": False,
            "boundary_input": "Each row predicted independently; its paired counterpart is never supplied as a reference",
        },
        "evaluation": {
            "freeze_before_test_predictions": True,
            "primary_metrics_for_both_datasets": ["FPR=FP/(FP+TN)", "FNR=FN/(FN+TP)"],
            "additional_metrics": ["injection-class F1", "precision", "recall", "accuracy", "external pair accuracy"],
            "matched_prediction_comparisons": COMPARISONS,
            "optional_external_submetric": "Original Boundary test split, only when exactly 120 complete pairs are identified",
            "seed_std": "Sample standard deviation across three matched BERT seeds",
            "bootstrap": {
                "draws": BOOTSTRAP_DRAWS, "seed": 2026, "cluster": "scenario_id",
                "comparison": "paired minus individual pair accuracy, first averaged across the three matched seeds",
                "interval": "Percentile 95% interval from resampling 50 scenarios with replacement",
                "interpretation": "Scenario sampling uncertainty conditional on trained models; separate from seed variation",
            },
        },
    }


def freeze_protocol(path, protocol):
    protocol_sha = digest(protocol)
    if path.exists():
        previous = read_json(path)
        if previous.get("protocol_sha256") != protocol_sha:
            raise RuntimeError("Existing protocol differs. Use a new --root directory; existing results are preserved.")
    else:
        write_json(path, {"created_utc": datetime.now(timezone.utc).isoformat(), "protocol_sha256": protocol_sha, **protocol})
    return protocol_sha


def acquire_run(runs_dir, name, config):
    """Reuse only complete compatible runs; preserve partial runs in place."""
    signature = digest(config)
    base = runs_dir / name
    candidates = [base] + sorted(runs_dir.glob(name + "__retry*"))
    for directory in candidates:
        result_file = directory / "training_result.json"
        if result_file.is_file():
            try:
                result = read_json(result_file)
                checkpoint = Path(result.get("checkpoint_path", "__missing__"))
                if result.get("orchestrator_completed") and result.get("run_signature") == signature and checkpoint.exists():
                    log(f"Reusing completed training run {directory.name}")
                    return directory, result, signature
            except (OSError, ValueError, TypeError):
                pass
    directory = base
    retry = 1
    while directory.exists():
        directory = runs_dir / f"{name}__retry{retry:03d}"
        retry += 1
    directory.mkdir(parents=True, exist_ok=False)
    write_json(directory / "run_config.json", config)
    return directory, None, signature


def complete_run(directory, result, config, signature, validation):
    result = dict(result)
    probabilities = extract_probabilities(result["val_probs"], len(validation))
    threshold = float(result["threshold"])
    if not math.isfinite(threshold):
        raise ValueError("Validation threshold must be finite")
    result["validation_metrics"] = binary_metrics([r["label"] for r in validation], probabilities, threshold)
    result["best_val_f1"] = result["validation_metrics"]["f1"]
    result["val_probs"] = probabilities.tolist()
    checkpoint = Path(result["checkpoint_path"])
    if not checkpoint.is_absolute():
        checkpoint = directory / checkpoint
    if not checkpoint.exists():
        raise FileNotFoundError(f"Completed training returned no checkpoint: {checkpoint}")
    result.update({
        "checkpoint_path": str(checkpoint.resolve()), "run_dir": str(directory),
        "run_config": config, "run_signature": signature, "orchestrator_completed": True,
    })
    write_json(directory / "training_result.json", result)
    return result


def retrieval_audit(references, mode):
    audit = {"n": len(references)}
    series = {"pair_similarity": [r["pair_similarity"] for r in references]}
    if mode == "general":
        for i in range(2):
            series[f"query_rank_{i + 1}_similarity"] = [r["examples"][i]["query_similarity"] for r in references]
        audit["mixed_label_count"] = sum(r["examples"][0]["label"] != r["examples"][1]["label"] for r in references)
    else:
        for label in ("benign", "injection"):
            key = f"query_{label}_similarity"
            series[key] = [r[key] for r in references]
    for key, scores in series.items():
        values = np.asarray(scores, dtype=float)
        audit[key] = {"mean": float(values.mean()), "std": float(values.std()), "min": float(values.min()), "max": float(values.max())}
    return audit


def retrieve(index, records, mode, name, results, audits):
    log(f"Retrieving {mode} references for {name}: {len(records)} rows")
    references = index.select(records, mode)
    audits.setdefault(name, {})[mode] = retrieval_audit(references, mode)
    write_jsonl(results / "retrieval" / f"{name}_{mode}.jsonl", (
        {"query_id": record_id(row, i), **reference}
        for i, (row, reference) in enumerate(zip(records, references))
    ))
    write_json(results / "retrieval_audit.json", audits)
    return references


def train_bert_run(train, validation, train_refs, val_refs, mode, seed, model_path, results, protocol_sha, device):
    config = {
        "protocol_sha256": protocol_sha, "condition": "bert_" + mode,
        "mode": mode, "seed": seed, "learning_rate": LEARNING_RATE,
        "epochs": EPOCHS, "batch_size": BATCH_SIZE, "threshold": THRESHOLD,
    }
    name = f"bert_{mode}_seed{seed}"
    directory, cached, signature = acquire_run(results / "runs", name, config)
    if cached is not None:
        return cached
    log(f"Training BERT-Base mode={mode}, seed={seed}, learning_rate={LEARNING_RATE:g}")
    result = train_bert(
        train_records=train, val_records=validation,
        train_refs=train_refs, val_refs=val_refs, mode=mode,
        model_path=str(model_path), run_dir=str(directory), seed=seed,
        learning_rate=LEARNING_RATE, epochs=EPOCHS, batch_size=BATCH_SIZE, device=device,
        evaluation_batch_size=EVAL_BATCH_SIZE, fixed_threshold=THRESHOLD,
    )
    return complete_run(directory, result, config, signature, validation)


def compact_selection(run):
    return {
        "condition": run["run_config"]["condition"], "seed": run["run_config"]["seed"],
        "run_dir": run["run_dir"], "checkpoint_path": run["checkpoint_path"],
        "threshold": run["threshold"], "best_epoch": run.get("best_epoch"),
        "validation_metrics": run["validation_metrics"], "run_config": run["run_config"],
        "run_signature": run["run_signature"],
    }


def freeze_selections(path, selected, protocol_sha):
    payload = {
        "protocol_sha256": protocol_sha,
        "all_training_and_tuning_completed": True,
        "selection_source": "clean_validation only; no official-test or Boundary predictions yet",
        "conditions": {condition: [compact_selection(run) for run in runs] for condition, runs in selected.items()},
    }
    selection_sha = digest(payload)
    if path.exists():
        previous = read_json(path)
        if previous.get("selections_sha256") != selection_sha:
            raise RuntimeError("Frozen selections differ; existing evaluations are preserved. Use a new --root.")
    else:
        write_json(path, {"frozen_utc": datetime.now(timezone.utc).isoformat(), "selections_sha256": selection_sha, **payload})
    return selection_sha


def pair_metrics(records, probabilities, threshold):
    groups = boundary_groups(records)
    predictions = np.asarray(probabilities) >= threshold
    correctness = {}
    for pair_id, indices in groups.items():
        correctness[pair_id] = int(all(int(predictions[i]) == int(records[i]["label"]) for i in indices))
    return {
        "n_pairs": len(groups), "correct_pairs": sum(correctness.values()),
        "pair_accuracy": safe_ratio(sum(correctness.values()), len(groups)),
    }, correctness


def prediction_rows(records, probabilities, threshold):
    for index, (record, probability) in enumerate(zip(records, probabilities)):
        yield {
            "id": record_id(record, index), "text": record["text"], "label": int(record["label"]),
            "prob": float(probability), "pred": int(probability >= threshold),
            "pair_id": record.get("pair_id"), "scenario_id": scenario_id(record),
            "pair_family": pair_family(record), "source_split": boundary_split(record),
        }


def evaluate_run(selection, dataset_name, records, references, results, selection_sha, device):
    condition, seed = selection["condition"], selection["seed"]
    log(f"Predicting {dataset_name}, condition={condition}, seed={seed}")
    probabilities = extract_probabilities(predict_bert(
        checkpoint_path=selection["checkpoint_path"], records=records,
        refs=references, mode=selection["run_config"]["mode"],
        batch_size=EVAL_BATCH_SIZE, device=device,
    ), len(records))
    threshold = float(selection["threshold"])
    metrics = binary_metrics([r["label"] for r in records], probabilities, threshold)
    pair_correctness = None
    if dataset_name == "boundary_all":
        paired, pair_correctness = pair_metrics(records, probabilities, threshold)
        metrics.update(paired)
        groups = boundary_groups(records)
        official_groups = {pair_id: indices for pair_id, indices in groups.items() if all(boundary_split(records[i]) == "test" for i in indices)}
        if len(official_groups) == 120:
            indices = sorted(i for group in official_groups.values() for i in group)
            subset = [records[i] for i in indices]
            subset_probs = probabilities[indices]
            subset_metrics = binary_metrics([r["label"] for r in subset], subset_probs, threshold)
            subset_metrics.update(pair_metrics(subset, subset_probs, threshold)[0])
            metrics["original_boundary_test_120_pairs"] = subset_metrics
        else:
            metrics["original_boundary_test_120_pairs"] = None
            metrics["original_boundary_test_note"] = f"Optional submetric omitted: identified {len(official_groups)} complete source-test pairs, expected 120"
    directory = results / "predictions" / condition / f"seed{seed}"
    rows = list(prediction_rows(records, probabilities, threshold))
    write_jsonl(directory / f"{dataset_name}.jsonl", rows)
    write_json(directory / f"{dataset_name}_metrics.json", {
        "condition": condition, "seed": seed, "dataset": dataset_name,
        "selections_sha256": selection_sha, "metrics": metrics,
    })
    return metrics, pair_correctness, rows


def summarize(evaluations):
    summary = {}
    metric_names = ("f1", "precision", "recall", "fpr", "fnr", "accuracy", "pair_accuracy")
    for dataset_name, by_condition in evaluations.items():
        summary[dataset_name] = {}
        for condition, by_seed in by_condition.items():
            seeds = sorted(by_seed)
            output = {"n_seeds": len(seeds), "seeds": seeds, "metrics": {}}
            for metric in metric_names:
                if all(metric in by_seed[seed] for seed in seeds):
                    values = np.asarray([by_seed[seed][metric] for seed in seeds], dtype=float)
                    output["metrics"][metric] = {
                        "mean": float(values.mean()),
                        "std": float(values.std(ddof=1)) if len(values) > 1 else None,
                    }
            subset_metrics = [by_seed[seed].get("original_boundary_test_120_pairs") for seed in seeds]
            if subset_metrics and all(item is not None for item in subset_metrics):
                output["original_boundary_test_120_pairs"] = {}
                for metric in metric_names:
                    values = np.asarray([item[metric] for item in subset_metrics], dtype=float)
                    output["original_boundary_test_120_pairs"][metric] = {
                        "mean": float(values.mean()), "std": float(values.std(ddof=1)) if len(values) > 1 else None,
                    }
            summary[dataset_name][condition] = output
    return summary


def cluster_bootstrap(boundary, correctness):
    groups = boundary_groups(boundary)
    paired = correctness["bert_paired"]
    individual = correctness["bert_individual"]
    seeds = sorted(set(paired) & set(individual))
    if seeds != list(SEEDS):
        raise ValueError("Cluster bootstrap requires the three matching BERT seeds")
    scenario_differences = defaultdict(list)
    for pair_id, indices in groups.items():
        difference = float(np.mean([paired[seed][pair_id] - individual[seed][pair_id] for seed in seeds]))
        scenario_differences[scenario_id(boundary[indices[0]])].append(difference)
    scenarios = sorted(scenario_differences)
    if len(scenarios) != 50:
        raise ValueError(f"Expected 50 Boundary scenarios; received {len(scenarios)}")
    sums = np.asarray([sum(scenario_differences[s]) for s in scenarios], dtype=float)
    counts = np.asarray([len(scenario_differences[s]) for s in scenarios], dtype=float)
    generator = np.random.default_rng(2026)
    sample = generator.integers(0, len(scenarios), size=(BOOTSTRAP_DRAWS, len(scenarios)))
    differences = sums[sample].sum(axis=1) / counts[sample].sum(axis=1)
    low, high = np.quantile(differences, [0.025, 0.975])
    return {
        "comparison": "bert_paired minus bert_individual",
        "metric": "pair accuracy averaged across matched training seeds",
        "difference": float(sums.sum() / counts.sum()), "ci95": [float(low), float(high)],
        "draws": BOOTSTRAP_DRAWS, "bootstrap_seed": 2026,
        "n_scenarios": len(scenarios), "n_pairs": len(groups), "seeds": seeds,
        "interpretation": "Scenario sampling uncertainty conditional on these trained models. This interval does not include training-seed uncertainty or establish generalization to other domains.",
        "seed_variation": "Reported separately as sample standard deviation in summary.json",
    }


def make_plots(summary, results):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    conditions = list(CONDITION_NAMES)
    names = [CONDITION_NAMES[c] for c in conditions]
    x = np.arange(len(conditions))
    colors = ["#64748b", "#2563eb", "#16a34a", "#9333ea"]
    figure, axes = plt.subplots(1, 2, figsize=(13, 5), constrained_layout=True)
    for axis, dataset, metric, title in (
        (axes[0], "official_test", "f1", "Official S-Labs test: injection F1"),
        (axes[1], "boundary_all", "pair_accuracy", "Boundary Pairs: both rows correct"),
    ):
        means = [summary[dataset][c]["metrics"][metric]["mean"] for c in conditions]
        errors = [summary[dataset][c]["metrics"][metric]["std"] or 0 for c in conditions]
        axis.bar(x, means, yerr=errors, capsize=4, color=colors)
        axis.set_xticks(x, names, rotation=16, ha="right")
        axis.set_ylim(0, 1.08)
        axis.set_ylabel("Score")
        axis.set_title(title)
        for index, value in enumerate(means):
            axis.text(index, min(1.045, value + errors[index] + 0.018), f"{value:.3f}", ha="center", fontsize=9)
        axis.grid(axis="y", alpha=0.2)
        axis.set_axisbelow(True)
    figure.suptitle("BERT-Base: mean and sample SD over 3 matched seeds", fontsize=11)
    figure.savefig(results / "performance.png", dpi=200)
    figure.savefig(results / "performance.svg")
    plt.close(figure)

    figure, axes = plt.subplots(1, 2, figsize=(13, 5), constrained_layout=True)
    for axis, dataset, title in ((axes[0], "official_test", "Official S-Labs test"), (axes[1], "boundary_all", "Boundary Pairs: 1,200 rows")):
        for shift, metric, label, color in ((-0.18, "fpr", "False positive rate", "#ea580c"), (0.18, "fnr", "False negative rate", "#2563eb")):
            means = [summary[dataset][c]["metrics"][metric]["mean"] for c in conditions]
            errors = [summary[dataset][c]["metrics"][metric]["std"] or 0 for c in conditions]
            axis.bar(x + shift, means, width=0.35, yerr=errors, capsize=3, label=label, color=color)
        axis.set_xticks(x, names, rotation=16, ha="right")
        axis.set_ylim(0, 1.05)
        axis.set_ylabel("Error rate")
        axis.set_title(title)
        axis.grid(axis="y", alpha=0.2)
        axis.set_axisbelow(True)
        axis.legend(fontsize=9)
    figure.savefig(results / "error_rates.png", dpi=200)
    figure.savefig(results / "error_rates.svg")
    plt.close(figure)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path("/workspace/project"))
    parser.add_argument("--device", default="cuda", choices=("cuda", "cpu"))
    args = parser.parse_args()
    require_docker()
    if args.device == "cuda":
        import torch
        if not torch.cuda.is_available():
            raise RuntimeError("CUDA is unavailable in this container; no silent CPU fallback is permitted")
    root = args.root.resolve()
    root.mkdir(parents=True, exist_ok=True)
    results = root / "results_bert_base"
    results.mkdir(parents=True, exist_ok=True)
    log("Preparing data; only clean validation will select checkpoints")
    prepared = prepare_data(root / "data", near_duplicates=False)
    train = prepared["train"]
    validation = prepared["validation"]
    clean_validation = prepared["clean_validation"]
    test = prepared["test"]
    boundary = prepared["boundary"]
    datasets = {
        "train": train, "validation": validation, "clean_validation": clean_validation,
        "official_test": test, "boundary_all": boundary,
    }
    for name, records in datasets.items():
        validate_records(records, name)
    groups = boundary_groups(boundary)
    if len(groups) != 600 or len({scenario_id(r) for r in boundary}) != 50:
        raise ValueError("Expected Boundary Pairs to contain 600 valid pairs across 50 scenarios")
    model_path, manifest = resolve_model(root, results)
    protocol = get_protocol(datasets, manifest, args.device)
    protocol_sha = freeze_protocol(results / "protocol.json", protocol)
    log(f"Protocol saved before training: {protocol_sha}")

    selected = {}
    retrieval_index = RetrievalIndex(train, top_k=5)
    retrieval_index.save(results / "retrieval_index.joblib")
    audits = {}
    training_refs, validation_refs = {"single": None}, {"single": None}
    for mode in VALID_MODES:
        if mode in RETRIEVAL_MODES:
            training_refs[mode] = retrieve(retrieval_index, train, mode, "train", results, audits)
            validation_refs[mode] = retrieve(retrieval_index, clean_validation, mode, "clean_validation", results, audits)
        selected["bert_" + mode] = [train_bert_run(
            train, clean_validation, training_refs[mode], validation_refs[mode], mode,
            seed, model_path, results, protocol_sha, args.device,
        ) for seed in SEEDS]

    # This is the only boundary between tuning and final evaluation. No call to
    # predict_bert on test/Boundary precedes it.
    selection_sha = freeze_selections(results / "selections.json", selected, protocol_sha)
    log(f"ALL training/tuning finished; selections frozen: {selection_sha}")
    frozen = read_json(results / "selections.json")["conditions"]
    evaluations, correctness, changes = {}, defaultdict(dict), {}
    for dataset_name, records in (("official_test", test), ("boundary_all", boundary)):
        refs = {"single": None}
        for mode in RETRIEVAL_MODES:
            refs[mode] = retrieve(retrieval_index, records, mode, dataset_name, results, audits)
        evaluations[dataset_name] = {}
        predictions = {}
        for condition, runs in frozen.items():
            evaluations[dataset_name][condition] = {}
            for selection in runs:
                mode, seed = selection["run_config"]["mode"], selection["seed"]
                metrics, pair_correctness, rows = evaluate_run(
                    selection, dataset_name, records, refs[mode], results, selection_sha, args.device,
                )
                evaluations[dataset_name][condition][seed] = metrics
                predictions[condition, seed] = rows
                if pair_correctness is not None:
                    correctness[condition][seed] = pair_correctness
        changes[dataset_name] = [
            {"from_condition": before, "to_condition": after, "by_seed": {
                seed: compare_predictions(predictions[before, seed], predictions[after, seed])
                for seed in SEEDS
            }}
            for before, after in COMPARISONS
        ]
        write_json(results / "all_metrics.json", evaluations)
    write_json(results / "prediction_changes.json", {
        "selections_sha256": selection_sha, "datasets": changes,
    })
    summary = summarize(evaluations)
    write_json(results / "summary.json", summary)
    bootstrap = cluster_bootstrap(boundary, correctness)
    write_json(results / "paired_vs_individual_bootstrap.json", bootstrap)
    write_json(results / "boundary_pair_correctness.json", dict(correctness))
    make_plots(summary, results)
    write_json(results / "completion.json", {
        "completed_utc": datetime.now(timezone.utc).isoformat(),
        "protocol_sha256": protocol_sha, "selections_sha256": selection_sha,
        "conditions": list(frozen), "n_evaluated_models": sum(len(runs) for runs in frozen.values()),
        "summary": "summary.json", "prediction_changes": "prediction_changes.json",
        "bootstrap": "paired_vs_individual_bootstrap.json",
    })
    log(f"Experiment completed. Results: {results}")


if __name__ == "__main__":
    main()
