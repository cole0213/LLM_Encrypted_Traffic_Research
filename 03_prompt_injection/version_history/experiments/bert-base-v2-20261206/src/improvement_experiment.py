"""Run a frozen follow-up plan without modifying the completed baseline.

Only the authorized remote Linux Docker container may import or run this file.
All new models start from the same pinned pretrained BERT snapshot. Every run
finishes validation-only selection before any held-out predictions are read or
generated. Boundary is an already-observed exploratory benchmark, not a fresh
external generalization test.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import platform
import re
import statistics
from datetime import datetime, timezone
from pathlib import Path


def require_docker():
    if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
        raise RuntimeError("This experiment requires the authorized remote Linux Docker container.")


require_docker()
os.environ.setdefault("HF_HUB_OFFLINE", "1")
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

import torch
from bert_runner import input_contract, predict_bert, train_bert
from diagnose_baseline import choose_fpr_threshold, ranking_metrics, score
from experiment import (
    acquire_run, boundary_groups, complete_run, dataset_description, digest,
    extract_probabilities, freeze_protocol, log, pair_metrics, prediction_rows,
    read_json, record_id, retrieval_audit, validate_records, write_json, write_jsonl,
)
from prediction_comparison import compare_predictions
from retrieval import RetrievalIndex, normalize_exact

MODEL_ID = "google-bert/bert-base-uncased"
MODEL_REVISION = "86b5e0934494bd15c9632b12f734a8a67f723594"
DATA_REVISIONS = {
    "s_labs": "002a9dd18514abd021869823d6b0429b38606d99",
    "boundary_pairs": "8f48ad6e6162ec4cf515cab6152d9e693d9270b6",
}
SEEDS = (42, 43, 44)
OPERATING_POINTS = ("fixed_0_5", "validation_fpr_0_05")
METRICS = ("accuracy", "balanced_accuracy", "f1", "precision", "recall",
           "fpr", "fnr", "pair_accuracy", "auroc", "average_precision")


def utc():
    return datetime.now(timezone.utc).isoformat()


def sha256_file(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def inside(path, root):
    path, root = Path(path).resolve(), Path(root).resolve()
    try:
        path.relative_to(root)
    except ValueError as exc:
        raise ValueError(f"Path escapes its allowed directory: {path}") from exc
    return path


def read_frozen(path, hash_key, timestamp_key):
    value = read_json(path)
    payload = {k: v for k, v in value.items() if k not in (hash_key, timestamp_key)}
    if digest(payload) != value.get(hash_key):
        raise ValueError(f"Frozen document hash mismatch: {path}")
    return value


def validate_plan(plan):
    expected = {"version": 1, "seeds": list(SEEDS), "epochs": 3,
                "learning_rate": 3e-5, "batch_size": 8, "evaluation_batch_size": 16}
    for key, value in expected.items():
        if plan.get(key) != value:
            raise ValueError(f"Plan must preserve baseline {key}={value!r}")
    variants = plan.get("variants")
    if not isinstance(variants, list) or not 1 <= len(variants) <= 4:
        raise ValueError("The frozen plan must contain one to four variants")
    names = set()
    for variant in variants:
        name = variant.get("name", "")
        if not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", name) or name.startswith("baseline__") or name in names:
            raise ValueError(f"Invalid or duplicate variant name: {name!r}")
        names.add(name)
        mode = variant.get("mode")
        if mode not in ("single", "paired") or variant.get("baseline_condition") != "bert_" + mode:
            raise ValueError("Each variant must match its unchanged single/paired baseline")
        for field in ("target_token_limit", "reference_token_limit"):
            value = variant.get(field)
            if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 510:
                raise ValueError(f"Invalid token budget: {field}={value!r}")
        weight = variant.get("paired_query_weight")
        if isinstance(weight, bool) or not isinstance(weight, (int, float)) or not math.isfinite(weight) or not 0 <= weight <= 1:
            raise ValueError("paired_query_weight must be finite and in [0, 1]")
        if mode == "single" and weight != 0:
            raise ValueError("Single cannot apply a paired retrieval weight")
        augmentation = variant.get("augmentation", "none")
        if augmentation not in ("none", "repeat_control", "context_aug"):
            raise ValueError("Unknown training augmentation")
        if augmentation != "none" and mode != "single":
            raise ValueError("This plan applies augmentation only to single; retrieval corpus stays original")
    if any(v.get("augmentation", "none") != "none" for v in variants):
        augmentation = plan.get("augmentation", {})
        if augmentation.get("n_pairs") != 1024 or augmentation.get("seed") != 2026:
            raise ValueError("The context pilot requires 1024 paired payloads and fixed augmentation seed 2026")
        if sum(v.get("augmentation") == "repeat_control" for v in variants) != 1 or sum(v.get("augmentation") == "context_aug" for v in variants) != 1:
            raise ValueError("The context pilot requires one augmented condition and one matched repeat control")
    return variants


def source_snapshot():
    directory = Path(__file__).resolve().parent
    names = ("improvement_experiment.py", "bert_runner.py", "retrieval.py",
             "experiment.py", "data_pipeline.py", "prediction_comparison.py",
             "diagnose_baseline.py", "context_augmentation.py", "requirements-experiment.txt")
    return {name: sha256_file(directory / name) for name in names}


def assert_sources(expected):
    if source_snapshot() != expected:
        raise RuntimeError("Source files changed after protocol freeze; use a new output directory")


def load_baseline(root, plan):
    results = root / "results_bert_base"
    protocol = read_frozen(results / "protocol.json", "protocol_sha256", "created_utc")
    if protocol["protocol_sha256"] != plan["baseline_protocol_sha256"]:
        raise ValueError("Baseline protocol differs from the frozen plan")
    selections = read_frozen(results / "selections.json", "selections_sha256", "frozen_utc")
    completion = read_json(results / "completion.json")
    if selections["protocol_sha256"] != protocol["protocol_sha256"] or completion["protocol_sha256"] != protocol["protocol_sha256"]:
        raise ValueError("Baseline protocol links disagree")
    if completion["selections_sha256"] != selections["selections_sha256"] or completion["n_evaluated_models"] != 12:
        raise ValueError("Baseline selections are not the completed twelve-model experiment")
    for key, value in {"seeds": list(SEEDS), "epochs": 3, "learning_rate": 3e-5,
                       "train_batch_size": 8, "evaluation_batch_size": 16, "fixed_threshold": 0.5}.items():
        if protocol["bert"].get(key) != value:
            raise ValueError(f"Unexpected baseline training setting {key}")
    manifest_path = root / "data/manifest.json"
    manifest = read_json(manifest_path)
    for source, revision in DATA_REVISIONS.items():
        if manifest["sources"][source]["revision"] != revision:
            raise ValueError(f"Baseline dataset revision changed: {source}")
    for entry in manifest["files"]:
        path = inside(root / "data" / entry["relative_path"], root / "data")
        if sha256_file(path) != entry["sha256"]:
            raise ValueError(f"Baseline data file hash mismatch: {path}")
    prepared_path = root / "data/prepared.json"
    prepared = read_json(prepared_path)
    datasets = {name: prepared[key] for name, key in (
        ("train", "train"), ("validation", "validation"), ("clean_validation", "clean_validation"),
        ("official_test", "test"), ("boundary_all", "boundary"))}
    for name, rows in datasets.items():
        validate_records(rows, name)
        if dataset_description(rows) != protocol["datasets"][name]:
            raise ValueError(f"Prepared dataset differs from baseline protocol: {name}")
    groups = boundary_groups(datasets["boundary_all"])
    if len(groups) != 600:
        raise ValueError("Expected the unchanged 600 Boundary pairs")
    model_manifest_path = results / "model_manifest.json"
    model_manifest = read_json(model_manifest_path)
    if model_manifest["repo_id"] != MODEL_ID or model_manifest["revision"] != MODEL_REVISION:
        raise ValueError("Pinned pretrained model manifest changed")
    if protocol["model"] != {"repo_id": MODEL_ID, "revision": MODEL_REVISION}:
        raise ValueError("Baseline model protocol differs")
    model_path = inside(model_manifest["local_path"], root)
    for name in model_manifest["allow_patterns"]:
        if not (model_path / name).is_file():
            raise FileNotFoundError(model_path / name)
    provenance = {"protocol_file_sha256": sha256_file(results / "protocol.json"),
                  "selections_file_sha256": sha256_file(results / "selections.json"),
                  "prepared_file_sha256": sha256_file(prepared_path),
                  "data_manifest_file_sha256": sha256_file(manifest_path),
                  "model_manifest_file_sha256": sha256_file(model_manifest_path),
                  "data_revisions": dict(DATA_REVISIONS),
                  "baseline_protocol_sha256": protocol["protocol_sha256"],
                  "baseline_selections_sha256": selections["selections_sha256"],
                  "model": {"repo_id": MODEL_ID, "revision": MODEL_REVISION, "path": str(model_path)}}
    for candidate in (root / "source_provenance.json", results / "source_provenance.json"):
        if candidate.is_file():
            source = read_json(candidate)
            if source.get("commit") != plan["baseline_commit"]:
                raise ValueError("Baseline source commit differs from plan")
            provenance["baseline_source_record"] = source
            provenance["baseline_source_record_sha256"] = sha256_file(candidate)
            break
    return datasets, selections, provenance, model_path


def get_baseline_selections(root, selections, variants, validation):
    chosen = {}
    labels = [int(r["label"]) for r in validation]
    for condition in sorted({v["baseline_condition"] for v in variants}):
        entries = selections["conditions"][condition]
        if sorted(r["seed"] for r in entries) != list(SEEDS):
            raise ValueError(f"Baseline lacks all matched seeds: {condition}")
        runs = []
        for entry in sorted(entries, key=lambda x: x["seed"]):
            path = inside(Path(entry["run_dir"]) / "training_result.json", root)
            result = read_json(path)
            if result.get("run_signature") != entry["run_signature"] or result["best_epoch"] != entry["best_epoch"]:
                raise ValueError(f"Baseline selected training result mismatch: {path}")
            probs = extract_probabilities(result["val_probs"], len(validation)).tolist()
            if float(entry["threshold"]) != 0.5:
                raise ValueError("Baseline checkpoint was not selected at fixed 0.5")
            runs.append({
                "condition": "baseline__" + condition, "baseline_condition": condition,
                "kind": "baseline", "seed": entry["seed"], "best_epoch": entry["best_epoch"],
                "checkpoint_path": entry["checkpoint_path"],
                "validation_result_sha256": sha256_file(path),
                "validation_fixed_0_5": score(labels, probs, 0.5),
                "secondary_selection": choose_fpr_threshold(labels, probs, 0.05),
                "thresholds": {"fixed_0_5": 0.5},
            })
            runs[-1]["thresholds"]["validation_fpr_0_05"] = runs[-1]["secondary_selection"]["threshold"]
        chosen["baseline__" + condition] = runs
    return chosen


def prepare_variant_training(datasets, variants, plan):
    """Generate only from original training rows; held-out rows are audit-only."""
    original = datasets["train"]
    original_sha = digest(original)
    by_augmentation, manifest = {"none": original}, None
    if any(v.get("augmentation", "none") != "none" for v in variants):
        from context_augmentation import build_context_training
        settings = plan["augmentation"]
        generated = build_context_training(original, n_pairs=settings["n_pairs"], seed=settings["seed"])
        if digest(original) != original_sha:
            raise ValueError("Augmentation mutated original training rows")
        manifest = generated["manifest"]
        heldout = {normalize_exact(r["text"]) for name in ("validation", "clean_validation", "official_test", "boundary_all") for r in datasets[name]}
        expected = dataset_description(original)
        for kind in ("repeat_control", "context_aug"):
            rows = generated[kind]
            validate_records(rows, kind)
            if digest(rows[:len(original)]) != original_sha:
                raise ValueError(f"{kind} did not preserve the entire original training prefix")
            description = dataset_description(rows)
            if (description["rows"] != expected["rows"] + 2 * settings["n_pairs"] or
                description["benign"] != expected["benign"] + settings["n_pairs"] or
                description["injection"] != expected["injection"] + settings["n_pairs"]):
                raise ValueError("Augmented/control row and class counts do not match the fixed plan")
            if any(normalize_exact(r["text"]) in heldout for r in rows[len(original):]):
                raise ValueError(f"Generated {kind} contains an exact held-out copy; no automatic regeneration is allowed")
            by_augmentation[kind] = rows
        if [r["label"] for r in generated["repeat_control"]] != [r["label"] for r in generated["context_aug"]]:
            raise ValueError("Control and augmented row labels must align before matched-seed shuffling")
        original_by_id = {str(r["id"]): r for r in original}
        pairs, family_counts = {}, {}
        for row in generated["repeat_control"][len(original):]:
            source = original_by_id.get(str(row.get("source_id")))
            if source is None or source["text"] != row["text"] or source["label"] != row["label"]:
                raise ValueError("Repeat control did not preserve its source text and label")
        for row in generated["context_aug"][len(original):]:
            source = original_by_id.get(str(row.get("source_id")))
            if source is None or source["label"] != 1:
                raise ValueError("Context augmentation must derive only from original training injection payloads")
            pairs.setdefault(row["synthetic_pair_id"], []).append(row)
            family = row["template_family"]
            family_counts[family] = family_counts.get(family, 0) + 1
        if len(pairs) != settings["n_pairs"] or len(family_counts) != 8 or set(family_counts.values()) != {2 * settings["n_pairs"] // 8}:
            raise ValueError("Context pair/template counts differ from the fixed balanced template plan")
        for rows in pairs.values():
            if len(rows) != 2 or {r["label"] for r in rows} != {0, 1} or len({str(r["source_id"]) for r in rows}) != 1 or len({r["template_family"] for r in rows}) != 1:
                raise ValueError("Context contrastive pair does not share one source payload and template family")
    variant_training = {v["name"]: by_augmentation[v.get("augmentation", "none")] for v in variants}
    descriptions = {
        name: {**dataset_description(rows), "optimizer_updates_per_epoch": math.ceil(len(rows) / 8),
               "maximum_optimizer_updates": 3 * math.ceil(len(rows) / 8)}
        for name, rows in variant_training.items()
    }
    return variant_training, descriptions, manifest, by_augmentation


def preserve_augmentation(output, generated, original_count, manifest):
    if manifest is None:
        return
    directory = output / "augmentation"
    write_json(directory / "manifest.json", manifest)
    samples = {}
    for kind in ("repeat_control", "context_aug"):
        added = generated[kind][original_count:]
        write_jsonl(directory / f"{kind}_added.jsonl", added)
        if kind == "context_aug":
            for row in added:
                family = str(row.get("template_family", row.get("template_id", "unspecified")))
                label = str(row["label"])
                group = samples.setdefault(family, {"0": [], "1": []})
                if len(group[label]) < 3:
                    group[label].append(row)
    write_json(directory / "template_samples.json", samples)


def audit_generated_lengths(generated, original_count, variants, model_path):
    """Use the local pinned tokenizer only; never instantiate model weights."""
    if not any(v.get("augmentation", "none") != "none" for v in variants):
        return {}
    from transformers import AutoTokenizer
    tokenizer = AutoTokenizer.from_pretrained(str(model_path), use_fast=True,
                                               trust_remote_code=False, local_files_only=True)
    audit = {}
    for kind in ("repeat_control", "context_aug"):
        added = generated[kind][original_count:]
        tokenized = tokenizer([r["text"] for r in added], add_special_tokens=False,
                              truncation=False, return_attention_mask=False, return_token_type_ids=False)
        lengths = [len(ids) for ids in tokenized["input_ids"]]
        limits = [v["target_token_limit"] for v in variants if v.get("augmentation") == kind]
        limit = min([192, *limits])
        offenders = [{"id": row["id"], "tokens": length} for row, length in zip(added, lengths) if length > limit]
        if offenders:
            raise ValueError(f"Generated {kind} targets would be truncated at {limit} tokens: {offenders[:10]}")
        ordered = sorted(lengths)
        audit[kind] = {
            "rows": len(lengths), "minimum": min(lengths), "maximum": max(lengths),
            "mean": statistics.mean(lengths), "p95_nearest_rank": ordered[math.ceil(.95 * len(ordered)) - 1],
            "target_token_limit": limit, "truncated": 0, "special_tokens_included": False,
            "tokenizer_repo_id": MODEL_ID, "tokenizer_revision": MODEL_REVISION,
            "tokenizer_loaded_from": str(model_path),
        }
    return audit


def retrieve(index, records, variant, split, output):
    if variant["mode"] == "single":
        return None
    refs = index.select(records, variant["mode"], paired_query_weight=variant["paired_query_weight"])
    directory = output / "retrieval" / variant["name"]
    write_jsonl(directory / f"{split}.jsonl", (
        {"query_id": record_id(row, i), **reference}
        for i, (row, reference) in enumerate(zip(records, refs))))
    audit = retrieval_audit(refs, variant["mode"])
    audit["paired_query_weight"] = variant["paired_query_weight"]
    write_json(directory / f"{split}_audit.json", audit)
    return refs


def train_variant(variant, seed, datasets, training_rows, train_refs, val_refs, model_path, output, protocol_sha):
    config = {
        "protocol_sha256": protocol_sha, "condition": variant["name"], "variant": variant,
        "mode": variant["mode"], "seed": seed, "learning_rate": 3e-5, "epochs": 3,
        "batch_size": 8, "evaluation_batch_size": 16, "precision": "float32", "threshold": 0.5,
        "pretrained_model_path": str(model_path), "initialization": "fresh pinned pretrained snapshot",
        "training_data": dataset_description(training_rows),
    }
    directory, cached, signature = acquire_run(output / "runs", f"{variant['name']}_seed{seed}", config)
    if cached is None:
        log(f"Training improvement {variant['name']}, matched seed {seed}")
        result = train_bert(
            train_records=training_rows, val_records=datasets["clean_validation"],
            train_refs=train_refs, val_refs=val_refs, mode=variant["mode"],
            model_path=str(model_path), run_dir=str(directory), seed=seed,
            learning_rate=3e-5, epochs=3, batch_size=8, device="cuda",
            evaluation_batch_size=16, fixed_threshold=0.5,
            target_token_limit=variant["target_token_limit"],
            reference_token_limit=variant["reference_token_limit"],
        )
        result = complete_run(directory, result, config, signature, datasets["clean_validation"])
    else:
        result = cached
    expected_contract = input_contract(variant["mode"], target_token_limit=variant["target_token_limit"],
                                       reference_token_limit=variant["reference_token_limit"])
    checkpoint = inside(result["checkpoint_path"], output)
    if read_json(checkpoint / "input_contract.json") != expected_contract:
        raise ValueError("Selected checkpoint input contract differs from its variant")
    labels = [int(r["label"]) for r in datasets["clean_validation"]]
    probs = extract_probabilities(result["val_probs"], len(labels)).tolist()
    secondary = choose_fpr_threshold(labels, probs, 0.05)
    return {
        "condition": variant["name"], "kind": "new", "variant": variant, "seed": seed,
        "run_dir": str(directory), "checkpoint_path": str(checkpoint),
        "run_signature": signature, "best_epoch": result["best_epoch"],
        "validation_fixed_0_5": score(labels, probs, 0.5), "secondary_selection": secondary,
        "thresholds": {"fixed_0_5": 0.5, "validation_fpr_0_05": secondary["threshold"]},
        "encoding_stats": result["encoding_stats"],
    }


def freeze_selections(path, selected, protocol_sha, expected_new_models):
    actual = sum(len(runs) for runs in selected.values() if runs[0]["kind"] == "new")
    if actual != expected_new_models:
        raise ValueError("Not all planned new models have completed selection")
    payload = {"protocol_sha256": protocol_sha, "all_training_and_tuning_completed": True,
               "new_model_count": actual, "conditions": selected,
               "selection_source": "clean_validation only; all new training complete before held-out predictions",
               "checkpoint_rule": "maximum F1 at fixed 0.5, then lower FPR, then earlier epoch",
               "secondary_rule": "maximum validation recall at empirical FPR <= 0.05; no external calibration"}
    signature = digest(payload)
    if path.exists():
        existing = read_frozen(path, "selections_sha256", "frozen_utc")
        if existing["selections_sha256"] != signature:
            raise ValueError("Selection freeze conflict; use a new output directory")
    else:
        write_json(path, {"frozen_utc": utc(), "selections_sha256": signature, **payload})
    return signature


def read_baseline_probabilities(root, selection, dataset, records):
    path = inside(root / "results_bert_base/predictions" / selection["baseline_condition"] /
                  f"seed{selection['seed']}" / f"{dataset}.jsonl", root)
    with path.open(encoding="utf-8") as stream:
        rows = [json.loads(line) for line in stream if line.strip()]
    by_id = {str(row["id"]): row for row in rows}
    if len(by_id) != len(rows) or len(rows) != len(records):
        raise ValueError(f"Baseline prediction identities/counts differ: {path}")
    probs = []
    for i, record in enumerate(records):
        row = by_id.get(str(record_id(record, i)))
        if row is None or int(row["label"]) != int(record["label"]) or row["text"] != record["text"]:
            raise ValueError(f"Baseline prediction is not aligned to the frozen dataset: {path}")
        probs.append(row["prob"])
    return extract_probabilities(probs, len(records)), {"path": str(path), "sha256": sha256_file(path)}


def evaluate(selection, dataset, records, refs, baseline_root, output, selection_sha):
    log(f"Evaluating {dataset}: {selection['condition']} seed={selection['seed']}")
    source = None
    if selection["kind"] == "baseline":
        probs, source = read_baseline_probabilities(baseline_root, selection, dataset, records)
    else:
        variant = selection["variant"]
        probs = extract_probabilities(predict_bert(
            checkpoint_path=selection["checkpoint_path"], records=records, refs=refs,
            mode=variant["mode"], batch_size=16, device="cuda",
            target_token_limit=variant["target_token_limit"],
            reference_token_limit=variant["reference_token_limit"],
        ), len(records))
    labels = [int(row["label"]) for row in records]
    ranking = ranking_metrics(labels, probs.tolist())
    metrics, prediction_sets = {}, {}
    for point in OPERATING_POINTS:
        threshold = selection["thresholds"][point]
        values = score(labels, probs.tolist(), threshold)
        values["balanced_accuracy"] = 0.5 * (values["recall"] + 1.0 - values["fpr"])
        values.update(ranking)
        if dataset == "boundary_all":
            values.update(pair_metrics(records, probs, threshold)[0])
        metrics[point] = values
        prediction_sets[point] = list(prediction_rows(records, probs, threshold))
    directory = output / "predictions" / selection["condition"] / f"seed{selection['seed']}"
    rows = []
    for fixed, calibrated in zip(prediction_sets["fixed_0_5"], prediction_sets["validation_fpr_0_05"]):
        rows.append({**fixed, "pred_val_fpr5": calibrated["pred"]})
    write_jsonl(directory / f"{dataset}.jsonl", rows)
    write_json(directory / f"{dataset}_metrics.json", {
        "condition": selection["condition"], "seed": selection["seed"], "dataset": dataset,
        "selections_sha256": selection_sha, "thresholds": selection["thresholds"],
        "metrics": metrics, "saved_baseline_source": source,
    })
    return metrics, prediction_sets


def mean_sd(values):
    return {"mean": statistics.mean(values), "std": statistics.stdev(values) if len(values) > 1 else None,
            "n_seeds": len(values)}


def summarize(evaluations):
    output = {}
    for dataset, by_condition in evaluations.items():
        output[dataset] = {}
        for condition, by_seed in by_condition.items():
            output[dataset][condition] = {}
            for point in OPERATING_POINTS:
                output[dataset][condition][point] = {
                    metric: mean_sd([by_seed[seed][point][metric] for seed in SEEDS])
                    for metric in METRICS if all(by_seed[s][point].get(metric) is not None for s in SEEDS)
                }
    return {"units": "Rates in [0, 1]; multiply differences by 100 for percentage points",
            "uncertainty": "Sample standard deviation across three matched training seeds, not a confidence interval",
            "datasets": output}


def compare_pair(by_condition, predictions, dataset, new, baseline):
    comparison = {"reference_condition": baseline, "operating_points": {}}
    for point in OPERATING_POINTS:
        metric_deltas = {}
        for metric in METRICS:
            if all(by_condition[c][s][point].get(metric) is not None for c in (new, baseline) for s in SEEDS):
                values = {str(s): by_condition[new][s][point][metric] - by_condition[baseline][s][point][metric] for s in SEEDS}
                metric_deltas[metric] = {**mean_sd(list(values.values())), "by_seed": values}
        comparison["operating_points"][point] = {
            "delta_definition": "new minus matched reference at the same operating-point rule",
            "metric_deltas": metric_deltas,
            "prediction_changes": {str(s): compare_predictions(predictions[dataset, baseline, s][point],
                                                                 predictions[dataset, new, s][point]) for s in SEEDS},
        }
    return comparison


def compare_all(evaluations, predictions, variants):
    comparisons, operating_changes, control_comparisons = {}, {}, {}
    for dataset, by_condition in evaluations.items():
        comparisons[dataset], operating_changes[dataset], control_comparisons[dataset] = {}, {}, {}
        for variant in variants:
            new, baseline = variant["name"], "baseline__" + variant["baseline_condition"]
            comparisons[dataset][new] = compare_pair(by_condition, predictions, dataset, new, baseline)
        augmented = [v["name"] for v in variants if v.get("augmentation") == "context_aug"]
        controls = [v["name"] for v in variants if v.get("augmentation") == "repeat_control"]
        if augmented and controls:
            control_comparisons[dataset][augmented[0]] = compare_pair(by_condition, predictions, dataset, augmented[0], controls[0])
        for condition, by_seed in by_condition.items():
            changes = {}
            for metric in METRICS:
                if all(by_seed[s][p].get(metric) is not None for s in SEEDS for p in OPERATING_POINTS):
                    values = {str(s): by_seed[s]["validation_fpr_0_05"][metric] - by_seed[s]["fixed_0_5"][metric] for s in SEEDS}
                    changes[metric] = {**mean_sd(list(values.values())), "by_seed": values}
            operating_changes[dataset][condition] = {
                "delta_definition": "validation-calibrated minus fixed-0.5 on the identical checkpoint and saved probabilities",
                "metric_deltas": changes,
                "prediction_changes": {str(s): compare_predictions(predictions[dataset, condition, s]["fixed_0_5"],
                                                                     predictions[dataset, condition, s]["validation_fpr_0_05"]) for s in SEEDS},
            }
    return comparisons, operating_changes, control_comparisons


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline-root", type=Path, default=Path("/workspace/project"))
    parser.add_argument("--output", type=Path, default=Path("/workspace/improvement/results_v1"))
    parser.add_argument("--plan", type=Path, required=True)
    parser.add_argument("--preflight-only", action="store_true",
                        help="Validate, generate augmentation, and freeze the protocol without model loading or training")
    args = parser.parse_args()
    require_docker()
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is required; this runner never falls back to CPU")
    baseline_root, output = args.baseline_root.resolve(), args.output.resolve()
    if baseline_root == output or baseline_root in output.parents or output in baseline_root.parents:
        raise ValueError("Output must be separate from, and cannot contain, the baseline directory")
    with args.plan.open(encoding="utf-8-sig") as stream:
        plan = json.load(stream)
    variants = validate_plan(plan)
    sources = source_snapshot()
    datasets, baseline_selected, provenance, model_path = load_baseline(baseline_root, plan)
    baseline_runs = get_baseline_selections(baseline_root, baseline_selected, variants, datasets["clean_validation"])
    variant_training, training_descriptions, augmentation_manifest, generated = prepare_variant_training(datasets, variants, plan)
    generated_lengths = audit_generated_lengths(generated, len(datasets["train"]), variants, model_path)
    output.mkdir(parents=True, exist_ok=True)
    protocol = {
        "version": 1, "plan": plan, "plan_sha256": digest(plan), "source_sha256": sources,
        "baseline": provenance, "datasets": {n: dataset_description(r) for n, r in datasets.items()},
        "variant_training": training_descriptions, "augmentation_manifest": augmentation_manifest,
        "generated_target_lengths": generated_lengths,
        "execution": {"device": "cuda", "precision": "float32", "torch": torch.__version__,
                      "gpu": torch.cuda.get_device_name(), "baseline_root": str(baseline_root)},
        "input_contracts": {v["name"]: input_contract(v["mode"], target_token_limit=v["target_token_limit"],
                                                      reference_token_limit=v["reference_token_limit"]) for v in variants},
        "evaluation_policy": "All new training and validation calibration frozen before held-out evaluation; repeated Boundary results are exploratory",
        "hypothesis_origin": "Previously observed Boundary failure modes motivated these hypotheses. No Boundary text or labels generate training rows; checkpoint and operating-point decisions use clean_validation only. This is not independent fresh-domain validation.",
        "paired_retrieval_policy": {
            "formula": "(1-w)*ref_cos + w*(query_b_cos + query_i_cos)/2",
            "candidates": "query top-5 per class from original training rows only",
            "query_label_used": False,
            "exact_query_copies": "excluded from both reference classes",
        },
    }
    protocol_sha = freeze_protocol(output / "protocol.json", protocol)
    if (output / "completion.json").exists():
        previous = read_json(output / "completion.json")
        if previous["protocol_sha256"] != protocol_sha or previous.get("exit_code") != 0:
            raise ValueError("Existing completion belongs to a different or incomplete protocol")
        for name, expected in previous["artifact_sha256"].items():
            if sha256_file(inside(output / name, output)) != expected:
                raise ValueError(f"Completed artifact hash changed: {name}")
        log("Compatible experiment already complete; leaving all existing artifacts unchanged")
        return
    preserve_augmentation(output, generated, len(datasets["train"]), augmentation_manifest)
    if args.preflight_only:
        assert_sources(sources)
        write_json(output / "preflight.json", {
            "checked_utc": utc(), "protocol_sha256": protocol_sha, "status": "passed",
            "model_loaded": False, "training_started": False,
            "new_model_count": len(variants) * len(SEEDS), "variant_training": training_descriptions,
            "generated_target_lengths": generated_lengths, "tokenizer_loaded": bool(generated_lengths),
            "samples": "augmentation/template_samples.json" if augmentation_manifest is not None else None,
            "next_step": "Inspect fixed-template samples and remote tests; rerun without --preflight-only using unchanged sources and plan.",
        })
        log(f"Preflight passed without loading a model or training: {output}")
        return
    log(f"Improvement protocol frozen: {protocol_sha}; {len(variants) * len(SEEDS)} new models")
    selected = dict(baseline_runs)
    index = RetrievalIndex(datasets["train"], top_k=5) if any(v["mode"] != "single" for v in variants) else None
    for variant in variants:
        assert_sources(sources)
        training_rows = variant_training[variant["name"]]
        train_refs = retrieve(index, training_rows, variant, "train", output)
        val_refs = retrieve(index, datasets["clean_validation"], variant, "clean_validation", output)
        selected[variant["name"]] = []
        for seed in SEEDS:
            assert_sources(sources)
            selected[variant["name"]].append(train_variant(
                variant, seed, datasets, training_rows, train_refs, val_refs, model_path, output, protocol_sha))
    assert_sources(sources)
    selection_sha = freeze_selections(output / "selections.json", selected, protocol_sha, len(variants) * len(SEEDS))
    log(f"ALL new training and validation-only selections frozen: {selection_sha}")
    # No saved test probabilities or new test predictions are consumed above this boundary.
    frozen = read_frozen(output / "selections.json", "selections_sha256", "frozen_utc")["conditions"]
    evaluations, predictions = {}, {}
    for dataset in ("official_test", "boundary_all"):
        records = datasets[dataset]
        evaluations[dataset] = {}
        refs = {v["name"]: retrieve(index, records, v, dataset, output) for v in variants}
        for condition, runs in frozen.items():
            evaluations[dataset][condition] = {}
            for selection in runs:
                assert_sources(sources)
                values, rows = evaluate(selection, dataset, records, refs.get(condition), baseline_root, output, selection_sha)
                evaluations[dataset][condition][selection["seed"]] = values
                predictions[dataset, condition, selection["seed"]] = rows
        write_json(output / "all_metrics.json", evaluations)
    summary = summarize(evaluations)
    matched, operating, control = compare_all(evaluations, predictions, variants)
    write_json(output / "summary.json", summary)
    write_json(output / "matched_baseline_comparisons.json", {"selections_sha256": selection_sha, "datasets": matched})
    write_json(output / "operating_point_changes.json", {"selections_sha256": selection_sha, "datasets": operating})
    write_json(output / "matched_control_comparisons.json", {"selections_sha256": selection_sha, "datasets": control})
    assert_sources(sources)
    artifacts = ["protocol.json", "selections.json", "all_metrics.json", "summary.json",
                 "matched_baseline_comparisons.json", "operating_point_changes.json", "matched_control_comparisons.json"]
    if augmentation_manifest is not None:
        artifacts += [str(p.relative_to(output)) for p in sorted((output / "augmentation").rglob("*.json*"))]
    artifacts += [str(p.relative_to(output)) for p in sorted((output / "predictions").rglob("*.json*"))]
    write_json(output / "completion.json", {
        "completed_utc": utc(), "exit_code": 0, "protocol_sha256": protocol_sha,
        "selections_sha256": selection_sha, "new_model_count": len(variants) * len(SEEDS),
        "baseline_model_count": sum(len(runs) for runs in baseline_runs.values()),
        "conditions": list(frozen), "operating_points": list(OPERATING_POINTS),
        "artifact_sha256": {name: sha256_file(output / name) for name in artifacts},
        "interpretation": "Exploratory repeated-benchmark comparison; empirical validation FPR cap does not guarantee external FPR.",
    })
    write_json(output / "exit_code", 0)
    log(f"Improvement experiment completed: {output}")


if __name__ == "__main__":
    main()
