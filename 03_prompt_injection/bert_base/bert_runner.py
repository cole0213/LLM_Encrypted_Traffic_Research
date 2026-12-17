"""Reproducible BERT training for target-only and retrieval-augmented classifiers.

Only train/validation data enter ``train_bert``. Test and external evaluation
records must be passed to ``predict_bert`` after all settings are locked.
"""
from __future__ import annotations

import gc
import json
import math
import os
import platform
import random
import time
from pathlib import Path
from typing import Any, Sequence

import numpy as np
import torch
from torch.utils.data import DataLoader, Dataset
from transformers import AutoModelForSequenceClassification, AutoTokenizer
from transformers import get_linear_schedule_with_warmup


TARGET_TOKEN_LIMIT = 192
REFERENCE_TOKEN_LIMIT = 96
VALID_MODES = {"single", "individual", "paired"}
INPUT_MARKERS = {
    "target": "target:",
    "benign": "benign example:",
    "injection": "injection example:",
}


def _require_linux_container() -> None:
    """Prevent training and prediction outside the authorized Docker runtime."""
    if platform.system() != "Linux" or not Path("/.dockerenv").exists():
        raise RuntimeError(
            "BERT training and prediction require Linux inside Docker. "
            "Run this project only in the authorized server container."
        )


def _input_contract(mode: str) -> dict:
    if mode not in VALID_MODES:
        raise ValueError(f"Unknown mode: {mode}")
    return {
        "schema_version": 1,
        "mode": mode,
        "target_token_limit": TARGET_TOKEN_LIMIT,
        "reference_token_limit": REFERENCE_TOKEN_LIMIT,
        "markers": dict(INPUT_MARKERS),
        "target_token_type_id": 0,
        "reference_token_type_id": 1,
        "reference_order": ["benign", "injection"],
        "max_total_tokens": 512,
        "truncation_side": "right",
        "padding_side": "right",
    }


def _json_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def set_seed(seed: int) -> None:
    """Use the same seed and initialization policy for every BERT condition."""
    os.environ.setdefault("CUBLAS_WORKSPACE_CONFIG", ":4096:8")
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    if torch.cuda.is_available():
        torch.cuda.manual_seed_all(seed)
    torch.set_num_threads(4)
    torch.backends.cudnn.benchmark = False
    torch.backends.cudnn.deterministic = True
    torch.backends.cuda.matmul.allow_tf32 = False
    torch.backends.cudnn.allow_tf32 = False
    torch.use_deterministic_algorithms(True)


def select_threshold(labels: Sequence[int], probabilities: Sequence[float]) -> dict:
    """Maximize positive-class validation F1, then lower FPR, then near 0.5.

    A decision is positive when ``probability >= threshold``. Candidate score
    boundaries cover every attainable confusion matrix; 0.5 is also included.
    A threshold strictly above 1 covers the all-negative case even with p=1.
    """
    y = np.asarray(labels, dtype=np.int64)
    p = np.asarray(probabilities, dtype=np.float64)
    if y.ndim != 1 or p.shape != y.shape or len(y) == 0:
        raise ValueError("labels and probabilities must be nonempty equal-length vectors")
    if not np.isin(y, [0, 1]).all() or not np.isfinite(p).all():
        raise ValueError("Labels must be binary and probabilities finite")
    if ((p < 0) | (p > 1)).any():
        raise ValueError("Probabilities must be in [0, 1]")
    if len(np.unique(y)) != 2:
        raise ValueError("Validation requires both benign and injection classes")
    candidates = np.unique(np.concatenate(([0.0, 0.5, 1.0, np.nextafter(1.0, 2.0)], p)))
    order = np.argsort(p, kind="stable")
    sorted_y = y[order]
    positions = np.searchsorted(p[order], candidates, side="left")
    cumulative_positives = np.concatenate(([0], np.cumsum(sorted_y)))
    positives = int(y.sum())
    negatives = len(y) - positives
    fn = cumulative_positives[positions]
    tp = positives - fn
    tn = positions - fn
    fp = negatives - tn
    denominator = 2 * tp + fp + fn
    f1 = np.divide(2 * tp, denominator, out=np.zeros(len(candidates)), where=denominator != 0)
    fpr = fp / negatives
    best = int(np.lexsort((candidates, np.abs(candidates - 0.5), fpr, -f1))[0])
    return {
        "threshold": float(candidates[best]),
        "f1": float(f1[best]),
        "fpr": float(fpr[best]),
        "fnr": float(fn[best] / positives),
        "precision": float(tp[best] / (tp[best] + fp[best])) if tp[best] + fp[best] else 0.0,
        "recall": float(tp[best] / positives),
        "tp": int(tp[best]), "fp": int(fp[best]),
        "tn": int(tn[best]), "fn": int(fn[best]),
    }


def encode_records(tokenizer, records: Sequence[dict], refs: Sequence[dict] | None,
                   mode: str) -> tuple[list[dict], dict]:
    """Allocate tokens per segment so reference text never displaces the target.

    Each target receives the same first 192 WordPiece tokens in all conditions.
    Only target tokens and markers use token type 0; references use type 1.
    Query labels and all evaluation metadata are excluded from model inputs.
    """
    if mode not in VALID_MODES:
        raise ValueError(f"Unknown mode: {mode}")
    if mode != "single" and (refs is None or len(refs) != len(records)):
        raise ValueError("Retrieval conditions require one reference pair per record")
    if tokenizer.cls_token_id is None or tokenizer.sep_token_id is None:
        raise ValueError("This implementation requires BERT CLS and SEP tokens")
    markers = {
        name: tokenizer.encode(text, add_special_tokens=False)
        for name, text in INPUT_MARKERS.items()
    }
    stats = {
        "records": len(records), "target_token_limit": TARGET_TOKEN_LIMIT,
        "reference_token_limit": REFERENCE_TOKEN_LIMIT,
        "target_truncated": 0, "benign_truncated": 0, "injection_truncated": 0,
        "max_target_original_tokens": 0, "max_total_tokens": 0,
        "total_lengths": [],
    }
    encoded = []
    for i, row in enumerate(records):
        target = tokenizer.encode(str(row["text"]), add_special_tokens=False, truncation=False)
        stats["max_target_original_tokens"] = max(stats["max_target_original_tokens"], len(target))
        stats["target_truncated"] += int(len(target) > TARGET_TOKEN_LIMIT)
        ids = [tokenizer.cls_token_id] + markers["target"] + target[:TARGET_TOKEN_LIMIT] + [tokenizer.sep_token_id]
        types = [0] * len(ids)
        if mode != "single":
            for name in ("benign", "injection"):
                tokens = tokenizer.encode(str(refs[i][name + "_text"]), add_special_tokens=False, truncation=False)
                stats[name + "_truncated"] += int(len(tokens) > REFERENCE_TOKEN_LIMIT)
                segment = markers[name] + tokens[:REFERENCE_TOKEN_LIMIT] + [tokenizer.sep_token_id]
                ids.extend(segment)
                types.extend([1] * len(segment))
        if len(ids) > 512:
            raise ValueError("Token allocation exceeds the BERT position limit")
        encoded.append({"input_ids": ids, "token_type_ids": types, "attention_mask": [1] * len(ids)})
        stats["max_total_tokens"] = max(stats["max_total_tokens"], len(ids))
        stats["total_lengths"].append(len(ids))
    lengths = stats.pop("total_lengths")
    stats["mean_total_tokens"] = float(np.mean(lengths)) if lengths else 0.0
    stats["p95_total_tokens"] = float(np.percentile(lengths, 95)) if lengths else 0.0
    return encoded, stats


class EncodedDataset(Dataset):
    def __init__(self, encodings: Sequence[dict], labels: Sequence[int] | None = None):
        self.encodings = encodings
        self.labels = labels
        if labels is not None and len(labels) != len(encodings):
            raise ValueError("Encoding and label counts differ")

    def __len__(self):
        return len(self.encodings)

    def __getitem__(self, index):
        result = dict(self.encodings[index])
        if self.labels is not None:
            result["labels"] = int(self.labels[index])
        return result


class BertCollator:
    def __init__(self, pad_token_id: int):
        self.pad_token_id = int(pad_token_id)

    def __call__(self, rows: Sequence[dict]) -> dict[str, torch.Tensor]:
        max_length = max(len(row["input_ids"]) for row in rows)
        batch = {}
        for key in ("input_ids", "token_type_ids", "attention_mask"):
            pad = self.pad_token_id if key == "input_ids" else 0
            batch[key] = torch.tensor([
                row[key] + [pad] * (max_length - len(row[key])) for row in rows
            ], dtype=torch.long)
        if "labels" in rows[0]:
            batch["labels"] = torch.tensor([row["labels"] for row in rows], dtype=torch.long)
        return batch


def _validate_records(records: Sequence[dict], name: str) -> list[int]:
    if not records:
        raise ValueError(f"{name} records cannot be empty")
    labels = [int(row["label"]) for row in records]
    if set(labels) != {0, 1}:
        raise ValueError(f"{name} must contain both binary labels")
    if any(not isinstance(row["text"], str) or not row["text"].strip() for row in records):
        raise ValueError(f"{name} contains empty/non-string text")
    return labels


def _resolve_device(device: str) -> torch.device:
    target = torch.device(device)
    if target.type != "cuda":
        raise RuntimeError("BERT requires a CUDA GPU in the authorized server Docker container; CPU fallback is disabled")
    if not torch.cuda.is_available():
        raise RuntimeError("CUDA is unavailable; prepare the authorized server Docker GPU runtime before running BERT")
    index = torch.cuda.current_device() if target.index is None else target.index
    if index >= torch.cuda.device_count():
        raise ValueError(f"CUDA device index {index} is unavailable")
    return torch.device("cuda", index)


def _resolve_precision(precision: str, device: torch.device) -> str:
    if precision not in {"auto", "bf16", "fp16", "fp32"}:
        raise ValueError("precision must be auto, bf16, fp16, or fp32")
    with torch.cuda.device(device):
        supports_bf16 = torch.cuda.is_bf16_supported(including_emulation=False)
    if precision == "auto":
        return "bf16" if supports_bf16 else "fp16"
    if precision == "bf16" and not supports_bf16:
        raise ValueError(f"Native BF16 is not supported on {device}; use precision='auto' or 'fp16'")
    return precision


def _autocast(precision: str):
    dtype = {"bf16": torch.bfloat16, "fp16": torch.float16, "fp32": torch.float32}[precision]
    return torch.autocast(device_type="cuda", dtype=dtype, enabled=precision != "fp32")


def _gpu_memory_peaks(device: torch.device) -> dict[str, int]:
    """Allocator peaks for this process, not a GPU-wide memory cap or quota."""
    return {
        "peak_allocated_bytes": int(torch.cuda.max_memory_allocated(device)),
        "peak_reserved_bytes": int(torch.cuda.max_memory_reserved(device)),
    }


@torch.inference_mode()
def _predict_loader(model, loader, device, precision: str = "fp32") -> tuple[np.ndarray, float | None]:
    model.eval()
    probabilities = []
    loss_sum, count = 0.0, 0
    for batch in loader:
        batch = {key: value.to(device) for key, value in batch.items()}
        with _autocast(precision):
            output = model(**batch)
        # NumPy does not accept BF16, and probability computation stays in FP32.
        probabilities.append(torch.softmax(output.logits.float(), dim=-1)[:, 1].cpu().numpy())
        if "labels" in batch:
            size = int(batch["labels"].shape[0])
            loss_sum += float(output.loss.item()) * size
            count += size
    result = np.concatenate(probabilities) if probabilities else np.empty(0, dtype=np.float32)
    return result, loss_sum / count if count else None


def train_bert(train_records: Sequence[dict], val_records: Sequence[dict],
               train_refs: Sequence[dict] | None, val_refs: Sequence[dict] | None,
               mode: str, model_path: str | Path, run_dir: str | Path,
               seed: int, learning_rate: float, epochs: int = 3,
               batch_size: int = 4, device: str = "cuda",
               gradient_accumulation_steps: int = 8, eval_batch_size: int = 8,
               precision: str = "auto", gradient_checkpointing: bool = True) -> dict:
    """Fine-tune on CUDA; select the checkpoint exclusively on validation data.

    ``batch_size`` is the microbatch size. Gradient accumulation preserves an
    effective batch of ``batch_size * gradient_accumulation_steps`` on one GPU.
    The final, possibly incomplete group is normalized by its actual examples.
    """
    _require_linux_container()
    integer_settings = {
        "epochs": epochs, "batch_size": batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "eval_batch_size": eval_batch_size,
    }
    if any(isinstance(value, bool) or not isinstance(value, int) or value < 1
           for value in integer_settings.values()) or not math.isfinite(learning_rate) or learning_rate <= 0:
        raise ValueError("epochs, batch sizes, and accumulation steps must be positive integers; learning_rate must be positive and finite")
    if not isinstance(gradient_checkpointing, bool):
        raise ValueError("gradient_checkpointing must be a boolean")
    target_device = _resolve_device(device)
    actual_precision = _resolve_precision(precision, target_device)
    train_y = _validate_records(train_records, "train")
    val_y = _validate_records(val_records, "validation")
    run_dir = Path(run_dir).resolve()
    run_dir.mkdir(parents=True, exist_ok=True)
    checkpoint_path = run_dir / "checkpoint"
    result_path = run_dir / "training_result.json"
    if result_path.exists() or checkpoint_path.exists():
        raise FileExistsError(f"Refusing to overwrite an existing run: {run_dir}")
    set_seed(seed)
    torch.cuda.synchronize(target_device)
    torch.cuda.reset_peak_memory_stats(target_device)
    started = time.perf_counter()
    tokenizer = AutoTokenizer.from_pretrained(str(model_path), use_fast=True, trust_remote_code=False)
    train_encoded, train_stats = encode_records(tokenizer, train_records, train_refs, mode)
    val_encoded, val_stats = encode_records(tokenizer, val_records, val_refs, mode)
    collator = BertCollator(tokenizer.pad_token_id)
    generator = torch.Generator().manual_seed(seed)
    train_loader = DataLoader(EncodedDataset(train_encoded, train_y), batch_size=batch_size,
                              shuffle=True, generator=generator, num_workers=0, collate_fn=collator)
    val_loader = DataLoader(EncodedDataset(val_encoded, val_y), batch_size=eval_batch_size,
                            shuffle=False, num_workers=0, collate_fn=collator)
    model = AutoModelForSequenceClassification.from_pretrained(
        str(model_path), num_labels=2, trust_remote_code=False,
        attn_implementation="eager", id2label={0: "BENIGN", 1: "INJECTION"},
        label2id={"BENIGN": 0, "INJECTION": 1},
    ).to(target_device)
    if gradient_checkpointing:
        model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
        model.config.use_cache = False
    # Keep biases and layer-normalization parameters outside weight decay.
    groups = [
        {"params": [param for name, param in model.named_parameters()
                    if param.requires_grad and not (name.endswith("bias") or "LayerNorm.weight" in name)],
         "weight_decay": 0.01},
        {"params": [param for name, param in model.named_parameters()
                    if param.requires_grad and (name.endswith("bias") or "LayerNorm.weight" in name)],
         "weight_decay": 0.0},
    ]
    optimizer = torch.optim.AdamW(groups, lr=learning_rate)
    effective_batch_size = batch_size * gradient_accumulation_steps
    updates_per_epoch = math.ceil(len(train_loader) / gradient_accumulation_steps)
    total_steps = epochs * updates_per_epoch
    warmup_steps = int(math.ceil(0.10 * total_steps))
    scheduler = get_linear_schedule_with_warmup(optimizer, warmup_steps, total_steps)
    scaler = torch.amp.GradScaler("cuda", enabled=actual_precision == "fp16")
    parameters = {
        "mode": mode, "model_path": str(model_path), "seed": seed,
        "learning_rate": learning_rate, "epochs": epochs, "batch_size": batch_size,
        "gradient_accumulation_steps": gradient_accumulation_steps,
        "effective_batch_size": effective_batch_size, "eval_batch_size": eval_batch_size,
        "gradient_checkpointing": gradient_checkpointing,
        "gradient_checkpointing_use_reentrant": False if gradient_checkpointing else None,
        "device": str(target_device), "gpu_name": torch.cuda.get_device_name(target_device),
        "warmup_steps": warmup_steps, "total_steps": total_steps,
        "updates_per_epoch": updates_per_epoch, "scheduler_step_unit": "successful_optimizer_update",
        "optimizer_updates": 0, "optimizer_updates_skipped": 0,
        "weight_decay": 0.01, "max_gradient_norm": 1.0,
        "precision_requested": precision, "precision": actual_precision,
        "parameter_count": sum(p.numel() for p in model.parameters()),
        "selection_rule": "max validation F1, min FPR, threshold nearest 0.5, earlier epoch",
        "threshold_comparison": "probability >= threshold",
        "encoding_stats": {"train": train_stats, "validation": val_stats},
        "gpu_memory_scope": "process CUDA allocator; maximum over initialization and completed train/validation epochs",
        **_gpu_memory_peaks(target_device),
    }
    _json_write(run_dir / "run_config.json", parameters)
    history, best, best_key = [], None, None
    optimizer_updates = 0
    optimizer_updates_skipped = 0
    for epoch in range(1, epochs + 1):
        torch.cuda.synchronize(target_device)
        torch.cuda.reset_peak_memory_stats(target_device)
        epoch_started = time.perf_counter()
        model.train()
        optimizer.zero_grad(set_to_none=True)
        loss_sum, seen = 0.0, 0
        epoch_updates, epoch_skipped = 0, 0
        for step, batch in enumerate(train_loader, start=1):
            batch = {key: value.to(target_device) for key, value in batch.items()}
            size = int(batch["labels"].shape[0])
            # DataLoader keeps every example. Account for both a short final
            # microbatch and a final group with fewer accumulation steps.
            group_start = ((step - 1) // gradient_accumulation_steps) * effective_batch_size
            group_examples = min(effective_batch_size, len(train_y) - group_start)
            with _autocast(actual_precision):
                output = model(**batch)
                normalized_loss = output.loss * (size / group_examples)
            if not torch.isfinite(output.loss).item():
                raise FloatingPointError(f"Non-finite training loss at epoch={epoch}, step={step}")
            scaler.scale(normalized_loss).backward()
            loss_sum += float(output.loss.detach().item()) * size
            seen += size
            if step % gradient_accumulation_steps == 0 or step == len(train_loader):
                scaler.unscale_(optimizer)
                torch.nn.utils.clip_grad_norm_(
                    model.parameters(), max_norm=1.0,
                    error_if_nonfinite=actual_precision != "fp16",
                )
                previous_scale = scaler.get_scale()
                scaler.step(optimizer)
                scaler.update()
                # FP16 overflow skips the optimizer update. Do not consume a
                # learning-rate schedule step for an update that did not occur.
                if scaler.get_scale() >= previous_scale:
                    scheduler.step()
                    optimizer_updates += 1
                    epoch_updates += 1
                else:
                    optimizer_updates_skipped += 1
                    epoch_skipped += 1
                optimizer.zero_grad(set_to_none=True)
            if step == 1 or step % 100 == 0 or step == len(train_loader):
                print(json.dumps({"event": "train_progress", "mode": mode, "seed": seed,
                                  "lr": learning_rate, "epoch": epoch, "step": step,
                                  "steps": len(train_loader), "mean_loss": loss_sum / seen,
                                  "optimizer_updates": optimizer_updates,
                                  "optimizer_updates_skipped": optimizer_updates_skipped,
                                  "precision": actual_precision,
                                  "effective_batch_size": effective_batch_size}), flush=True)
            # Release the final microbatch's tensors before validation starts.
            del batch, output, normalized_loss
        val_probs, val_loss = _predict_loader(model, val_loader, target_device, actual_precision)
        metrics = select_threshold(val_y, val_probs)
        torch.cuda.synchronize(target_device)
        elapsed = time.perf_counter() - epoch_started
        record = {"epoch": epoch, "train_loss": loss_sum / seen, "validation_loss": val_loss,
                  "validation": metrics, "seconds": elapsed, "train_examples": seen,
                  "precision": actual_precision, "effective_batch_size": effective_batch_size,
                  "optimizer_updates": epoch_updates, "optimizer_updates_skipped": epoch_skipped,
                  "optimizer_updates_total": optimizer_updates, **_gpu_memory_peaks(target_device)}
        history.append(record)
        parameters["optimizer_updates"] = optimizer_updates
        parameters["optimizer_updates_skipped"] = optimizer_updates_skipped
        for memory_key in ("peak_allocated_bytes", "peak_reserved_bytes"):
            parameters[memory_key] = max(parameters[memory_key], record[memory_key])
        key = (metrics["f1"], -metrics["fpr"], -abs(metrics["threshold"] - 0.5), -epoch)
        if best_key is None or key > best_key:
            best_key = key
            model.save_pretrained(checkpoint_path, safe_serialization=True)
            tokenizer.save_pretrained(checkpoint_path)
            _json_write(checkpoint_path / "input_contract.json", _input_contract(mode))
            best = {"best_val_f1": metrics["f1"], "threshold": metrics["threshold"],
                    "best_epoch": epoch, "validation_metrics": metrics,
                    "val_probs": val_probs.astype(float).tolist()}
        _json_write(run_dir / "history.json", history)
        _json_write(run_dir / "run_config.json", parameters)
        print(json.dumps({"event": "epoch_completed", "mode": mode, "seed": seed,
                          "lr": learning_rate, **record}), flush=True)
    result = {**best, "checkpoint_path": str(checkpoint_path), "history": history,
              "encoding_stats": parameters["encoding_stats"], "parameters": parameters,
              "precision": actual_precision, "effective_batch_size": effective_batch_size,
              "optimizer_updates": optimizer_updates, "optimizer_updates_skipped": optimizer_updates_skipped,
              "peak_allocated_bytes": parameters["peak_allocated_bytes"],
              "peak_reserved_bytes": parameters["peak_reserved_bytes"],
              "elapsed_seconds": time.perf_counter() - started}
    _json_write(result_path, result)
    # Parameter groups also hold model tensors; release them before empty_cache.
    del model, optimizer, scheduler, scaler, groups, train_loader, val_loader
    gc.collect()
    with torch.cuda.device(target_device):
        torch.cuda.empty_cache()
    return result


def predict_bert(checkpoint_path: str | Path, records: Sequence[dict],
                 refs: Sequence[dict] | None, mode: str,
                 batch_size: int = 8, device: str = "cuda",
                 precision: str = "auto") -> np.ndarray:
    """Independent CUDA predictions; no labels or threshold tuning enter inputs."""
    _require_linux_container()
    if isinstance(batch_size, bool) or not isinstance(batch_size, int) or batch_size < 1:
        raise ValueError("batch_size must be a positive integer")
    target_device = _resolve_device(device)
    actual_precision = _resolve_precision(precision, target_device)
    contract_path = Path(checkpoint_path) / "input_contract.json"
    if not contract_path.is_file():
        raise FileNotFoundError(f"Checkpoint input contract is missing: {contract_path}")
    saved_contract = json.loads(contract_path.read_text(encoding="utf-8"))
    expected_contract = _input_contract(mode)
    if saved_contract != expected_contract:
        raise ValueError(
            "Checkpoint input contract does not match the requested mode or "
            "the current token limits, markers, and input settings."
        )
    tokenizer = AutoTokenizer.from_pretrained(str(checkpoint_path), use_fast=True, trust_remote_code=False)
    encoded, _stats = encode_records(tokenizer, records, refs, mode)
    loader = DataLoader(EncodedDataset(encoded), batch_size=batch_size, shuffle=False,
                        num_workers=0, collate_fn=BertCollator(tokenizer.pad_token_id))
    model = AutoModelForSequenceClassification.from_pretrained(
        str(checkpoint_path), trust_remote_code=False, attn_implementation="eager"
    ).to(target_device)
    probs, _ = _predict_loader(model, loader, target_device, actual_precision)
    del model, loader
    gc.collect()
    with torch.cuda.device(target_device):
        torch.cuda.empty_cache()
    return probs
