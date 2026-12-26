#!/usr/bin/env bash
# Remote-only, saved-file packaging. No project/model imports or experiment runs.
set -Eeuo pipefail
if [ "$(uname -s)" != Linux ] || [ ! -f /.dockerenv ]; then
  printf '%s\n' 'Run this packager only inside the authorized remote Linux Docker container.' >&2
  exit 2
fi
python - <<'PY'
from pathlib import Path, PurePosixPath
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import os
import platform
import re
import stat
import tarfile
import tempfile
import xml.etree.ElementTree as ET

if platform.system() != "Linux" or not Path("/.dockerenv").is_file():
    raise RuntimeError("Remote Linux Docker is required")
ROOT = Path("/workspace/improvement").resolve(strict=True)
BASE = Path("/workspace/project").resolve(strict=True)
RESULTS = ROOT / "results_v2"
ANALYSIS = ROOT / "analysis_v2"
CONDITIONS = {
    "baseline__bert_single", "baseline__bert_paired",
    "bert_single_repeat_control", "bert_single_context_aug", "bert_paired_query",
}
SEEDS, DATASETS = (42, 43, 44), ("official_test", "boundary_all")
POINTS = {"fixed_0_5", "validation_fpr_0_05"}
MAX_FILE_BYTES = 64 * 1024 * 1024
MAX_TOTAL_BYTES = 512 * 1024 * 1024
COMPACT_LOG_LIMIT = 8 * 1024 * 1024
entries, missing_optional = {}, []

def require(condition, message):
    if not condition:
        raise RuntimeError(message)

def clean_relative(name):
    require(isinstance(name, str) and name and "\\" not in name and ":" not in name,
            f"Invalid archive path: {name!r}")
    p = PurePosixPath(name)
    require(not p.is_absolute() and p.as_posix() == name
            and all(part not in ("", ".", "..") for part in p.parts),
            f"Unsafe archive path: {name!r}")
    return p

def regular_file(path, allowed_root):
    path, allowed_root = Path(path), Path(allowed_root)
    relative = path.relative_to(allowed_root)
    current = allowed_root
    require(not current.is_symlink(), f"Symlink root is not allowed: {current}")
    for part in relative.parts:
        current = current / part
        require(not current.is_symlink(), f"Symlink input is not allowed: {current}")
    resolved = path.resolve(strict=True)
    require(resolved.is_relative_to(allowed_root) and stat.S_ISREG(resolved.stat().st_mode),
            f"Input is not a regular file inside its allowed root: {path}")
    require(resolved.stat().st_size <= MAX_FILE_BYTES, f"Unexpectedly large input: {path}")
    return resolved

def sha(path):
    h = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()

def read_json(path, allowed_root=ROOT):
    return json.loads(regular_file(path, allowed_root).read_text(encoding="utf-8-sig"))

def canonical_hash(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode("utf-8")
    return hashlib.sha256(data).hexdigest()

def add(path, archive_name, origin="improvement", category="evidence", expected_sha=None):
    clean_relative(archive_name)
    forbidden = {"checkpoints", "checkpoint", "models", "cache", "raw", "__pycache__", ".git"}
    require(not (set(PurePosixPath(archive_name).parts) & forbidden),
            f"Excluded directory in archive entry: {archive_name}")
    require(not archive_name.endswith((".safetensors", ".bin", ".pt", ".pth", ".joblib", ".pkl", ".zip"))
            and PurePosixPath(archive_name).name != "prepared.json",
            f"Excluded weight/cache/raw-data file: {archive_name}")
    allowed_root = ROOT if origin == "improvement" else BASE
    source = regular_file(path, allowed_root)
    fingerprint = sha(source)
    if expected_sha is not None:
        require(fingerprint == expected_sha, f"Recorded hash mismatch: {archive_name}")
    item = {
        "path": archive_name, "origin": origin,
        "source_relative_path": source.relative_to(allowed_root).as_posix(),
        "category": category, "bytes": source.stat().st_size, "sha256": fingerprint,
    }
    if archive_name in entries:
        require(entries[archive_name]["metadata"] == item, f"Conflicting archive entry: {archive_name}")
    entries[archive_name] = {"source": source, "metadata": item}
    return item

def add_optional(relative, category="evidence"):
    clean_relative(relative)
    path = ROOT / relative
    if path.exists():
        return add(path, relative, category=category)
    missing_optional.append(relative)
    return None

def passed_tests(relative):
    path = regular_file(ROOT / relative, ROOT)
    top = ET.parse(path).getroot()
    suites = [top] if top.tag == "testsuite" else list(top.iter("testsuite"))
    counts = {key: sum(int(s.get(key, 0)) for s in suites)
              for key in ("tests", "failures", "errors", "skipped")}
    require(counts["tests"] > 0 and counts["failures"] == counts["errors"] == 0,
            f"Tests are absent or failed: {relative}")
    add(path, relative, category="test_results")
    return counts

require(regular_file(ROOT / "training_exit_code", ROOT).read_text().strip() == "0",
        "Training wrapper has not completed successfully")
require(type(read_json(RESULTS / "exit_code")) is int and read_json(RESULTS / "exit_code") == 0,
        "Experiment success sentinel is absent or nonzero")
completion = read_json(RESULTS / "completion.json")
require(completion.get("exit_code") == 0 and completion.get("new_model_count") == 9
        and completion.get("baseline_model_count") == 6, "Expected successful 9-new/6-baseline completion")
require(set(completion.get("conditions", [])) == CONDITIONS
        and set(completion.get("operating_points", [])) == POINTS,
        "Unexpected completed conditions or operating points")
protocol, selections = read_json(RESULTS / "protocol.json"), read_json(RESULTS / "selections.json")
for document, key, time_key in (
    (protocol, "protocol_sha256", "created_utc"),
    (selections, "selections_sha256", "frozen_utc"),
):
    require(canonical_hash({k: v for k, v in document.items() if k not in (key, time_key)}) == document[key],
            f"Canonical hash mismatch: {key}")
require(protocol["protocol_sha256"] == selections["protocol_sha256"] == completion["protocol_sha256"],
        "Protocol links disagree")
require(selections["selections_sha256"] == completion["selections_sha256"]
        and selections.get("all_training_and_tuning_completed") is True
        and selections.get("new_model_count") == 9, "Selection links disagree")
require(Path(protocol["execution"]["baseline_root"]).resolve() == BASE,
        "Unexpected baseline source directory")
require(canonical_hash(read_json(ROOT / "plan_v2.json")) == protocol["plan_sha256"]
        == canonical_hash(protocol["plan"]), "Frozen plan differs from plan_v2.json")
preflight = read_json(RESULTS / "preflight.json")
require(preflight.get("status") == "passed"
        and preflight.get("protocol_sha256") == protocol["protocol_sha256"],
        "Preflight record does not match the completed protocol")

analysis_done = read_json(ANALYSIS / "completion.json")
require(analysis_done.get("status") == "complete" and analysis_done.get("exit_code") == 0
        and analysis_done.get("saved_score_only") is True
        and analysis_done.get("input_files_unchanged") is True,
        "Saved-score analysis has not completed successfully")
analysis = read_json(ANALYSIS / "compactanalysis.json")
checks = read_json(ANALYSIS / "checks.json")
require(checks.get("status") == "passed" and checks.get("failures") == [],
        "Independent result checks did not pass")
require(analysis["input_protocol_sha256"] == protocol["protocol_sha256"]
        and analysis["input_selections_sha256"] == selections["selections_sha256"]
        and analysis["input_completion_utc"] == completion["completed_utc"],
        "Analysis references another experiment")
add(ANALYSIS / "compactanalysis.json", "analysis_v2/compactanalysis.json", category="independent_analysis",
    expected_sha=analysis_done["compactanalysis_sha256"])
add(ANALYSIS / "checks.json", "analysis_v2/checks.json", category="independent_analysis",
    expected_sha=analysis_done["checks_sha256"])
add(ANALYSIS / "completion.json", "analysis_v2/completion.json", category="independent_analysis")
for absolute, expected in checks.get("input_files_sha256", {}).items():
    path = Path(absolute)
    require(path.is_absolute() and path.is_relative_to(RESULTS),
            "Analysis audit references an unexpected input tree")
    require(sha(regular_file(path, ROOT)) == expected, "Analysis input changed after checks")

top_result_files = {
    "protocol.json", "selections.json", "all_metrics.json", "summary.json",
    "matched_baseline_comparisons.json", "matched_control_comparisons.json", "operating_point_changes.json",
}
augmentation_files = {
    "augmentation/manifest.json", "augmentation/template_samples.json",
    "augmentation/context_aug_added.jsonl", "augmentation/repeat_control_added.jsonl",
}
prediction_files = {
    f"predictions/{condition}/seed{seed}/{dataset}{suffix}"
    for condition in CONDITIONS for seed in SEEDS for dataset in DATASETS
    for suffix in (".jsonl", "_metrics.json")
}
expected_artifacts = top_result_files | augmentation_files | prediction_files
require(set(completion.get("artifact_sha256", {})) == expected_artifacts,
        "Completion artifact set differs from the frozen v2 schema")
for relative, expected in sorted(completion["artifact_sha256"].items()):
    clean_relative(relative)
    category = "prediction_rows" if relative.endswith(".jsonl") and relative.startswith("predictions/") else (
        "derived_training_rows" if relative.endswith("_added.jsonl") else "experiment_results")
    add(RESULTS / relative, "results_v2/" + relative, category=category, expected_sha=expected)
for name in ("completion.json", "exit_code", "preflight.json"):
    add(RESULTS / name, "results_v2/" + name, category="experiment_results")

# Selected new-run histories and validation probabilities; never include checkpoints.
for condition, runs in selections["conditions"].items():
    require(sorted(run["seed"] for run in runs) == list(SEEDS), f"Missing matched seeds: {condition}")
    for run in runs:
        if run["kind"] == "new":
            directory = Path(run["run_dir"])
            require(directory.is_absolute() and directory.is_relative_to(RESULTS / "runs"),
                    "Selected run is outside the improvement results")
            for name in ("run_config.json", "history.json", "training_result.json"):
                path = directory / name
                add(path, path.relative_to(ROOT).as_posix(), category="selected_training_history")
        else:
            original_condition = run["baseline_condition"]
            require(original_condition in ("bert_single", "bert_paired"), "Unexpected baseline comparison")
            for dataset in DATASETS:
                metric_path = RESULTS / "predictions" / condition / f"seed{run['seed']}" / f"{dataset}_metrics.json"
                source = read_json(metric_path)["saved_baseline_source"]
                path = Path(source["path"])
                expected_path = BASE / "results_bert_base/predictions" / original_condition / f"seed{run['seed']}" / f"{dataset}.jsonl"
                require(path == expected_path, "Unexpected original baseline prediction path")
                add(path, f"baseline_reference/predictions/{original_condition}/seed{run['seed']}/{dataset}.jsonl",
                    origin="baseline_project", category="original_baseline_prediction_rows", expected_sha=source["sha256"])

# Original validation scores allow tracing baseline calibration without downloading raw datasets.
original_selections = read_json(BASE / "results_bert_base/selections.json", BASE)
for condition in ("bert_single", "bert_paired"):
    for original_run in original_selections["conditions"][condition]:
        corresponding = next(r for r in selections["conditions"]["baseline__" + condition]
                             if r["seed"] == original_run["seed"])
        path = Path(original_run["run_dir"]) / "training_result.json"
        add(path, f"baseline_reference/validation/{condition}/seed{original_run['seed']}/training_result.json",
            origin="baseline_project", category="original_baseline_validation_scores",
            expected_sha=corresponding["validation_result_sha256"])
baseline_metadata = {
    "results_bert_base/protocol.json": "protocol_file_sha256",
    "results_bert_base/selections.json": "selections_file_sha256",
    "results_bert_base/model_manifest.json": "model_manifest_file_sha256",
    "data/manifest.json": "data_manifest_file_sha256",
}
for relative, key in baseline_metadata.items():
    destination = "data_manifest.json" if relative == "data/manifest.json" else Path(relative).name
    add(BASE / relative, "baseline_reference/" + destination, origin="baseline_project",
        category="baseline_provenance", expected_sha=protocol["baseline"][key])
add(BASE / "results_bert_base/completion.json", "baseline_reference/completion.json",
    origin="baseline_project", category="baseline_provenance")
# The launch-time baseline runtime record was outside the project tree.
# Root copies its verified bytes into the improvement workspace before packaging.
runtime_entry = add(ROOT / "baseline_runtime.json", "baseline/runtime.json",
                    category="inherited_baseline_runtime",
                    expected_sha="f67d8cd68667f13c3e4330e278e40deaa8b7e8425ad92ebc2641b6bac20e1b6f")
runtime_entry["provenance_note"] = "Exact copy of /workspace/runtime.json inherited from the baseline container; not a newly measured improvement runtime."

# Frozen execution sources are checked against the protocol; analysis is checked separately.
for name, expected in protocol["source_sha256"].items():
    require("/" not in name and clean_relative(name).name == name, "Invalid frozen source filename")
    add(ROOT / "src" / name, "src/" + name, category="frozen_source", expected_sha=expected)
add(ROOT / "src/analyze_improvements.py", "src/analyze_improvements.py", category="analysis_source",
    expected_sha=analysis["analysis_source_sha256"])
for path in sorted((ROOT / "src/tests").glob("test_*.py")):
    add(path, path.relative_to(ROOT).as_posix(), category="test_source")
for relative, category in (
    ("src/AGENTS.md", "execution_policy"), ("test_analysis_helpers.py", "test_source"),
    ("plan_v2.json", "frozen_plan"), ("run_training.sh", "execution_wrapper"),
    ("package_improvement_evidence.sh", "packaging_source"),
    ("training_exit_code", "execution_status"), ("training.log", "execution_log"),
    ("gpu.csv", "sampled_gpu_usage"),
):
    add(ROOT / relative, relative, category=category)
test_counts = {"final_tests.xml": passed_tests("final_tests.xml"),
               "analysis_tests.xml": passed_tests("analysis_tests.xml")}
for relative in (
    "analysis.log", "analysis_exit_code", "preflight.log", "final_tests.log",
    "analysis_tests.log", "source_hashes.json", "transfer_manifest.json",
):
    add_optional(relative, category="supporting_log_or_hash_record")
for diagnostic_dir in ("diagnostics", "diagnostics_v1"):
    if (ROOT / diagnostic_dir / "completion.json").exists():
        done = read_json(ROOT / diagnostic_dir / "completion.json")
        require(done.get("status") == "complete" and done.get("baseline_inputs_unchanged") is True,
                "Optional baseline diagnostics are incomplete")
        for name, expected_key in (("diagnostics.json", "diagnostics_sha256"),
                                   ("thresholds_frozen.json", "thresholds_frozen_sha256")):
            add(ROOT / diagnostic_dir / name, f"{diagnostic_dir}/{name}",
                category="earlier_saved_score_diagnostics", expected_sha=done[expected_key])
        for name in ("input_manifest.json", "completion.json"):
            add(ROOT / diagnostic_dir / name, f"{diagnostic_dir}/{name}", category="earlier_saved_score_diagnostics")
for path in sorted((RESULTS / "retrieval").glob("*/*_audit.json")):
    add(path, path.relative_to(ROOT).as_posix(), category="retrieval_audit_summary")

require(sum(item["metadata"]["bytes"] for item in entries.values()) <= MAX_TOTAL_BYTES,
        "Evidence exceeds the compact experiment scope; review file sizes")

def exclusion_reason(item):
    name, metadata = item["metadata"]["path"], item["metadata"]
    if name.endswith(".jsonl") and "/predictions/" in name:
        return "Prediction rows omitted from compact; use full archive for prediction-based metric audit."
    if name.endswith("_added.jsonl"):
        return "Derived augmentation rows omitted from compact; use full archive for complete artifact verification."
    if metadata["category"] in ("execution_log", "sampled_gpu_usage", "supporting_log_or_hash_record") and metadata["bytes"] > COMPACT_LOG_LIMIT:
        return "Log exceeds the 8 MiB compact log limit; preserved in full archive."
    return None

common = {
    "schema_version": 1, "packaged_utc": datetime.now(timezone.utc).isoformat(),
    "training_completed_utc": completion["completed_utc"],
    "analysis_completed_utc": analysis_done["completed_utc"],
    "protocol_sha256": protocol["protocol_sha256"], "selections_sha256": selections["selections_sha256"],
    "plan_sha256": protocol["plan_sha256"], "new_model_count": 9, "baseline_model_count": 6,
    "matched_seeds": list(SEEDS), "test_results": test_counts,
    "independent_analysis_passed_checks": checks["passed"],
    "archive_path_convention": "Safe relative member paths. Improvement files retain their workspace-relative layout; original baseline files are copied under baseline_reference/.",
    "baseline_prediction_distinction": "baseline_reference/predictions contains exact original baseline files. results_v2/predictions/baseline__* contains improvement-run copies with both frozen operating-point decisions.",
    "excluded_from_both": ["model weights", "all checkpoint directories", "original raw datasets and prepared.json", "model/tokenizer caches", "retrieval index binaries", "source archives"],
    "scope_limit": "Full supports saved-prediction/artifact auditing; it does not include weights or raw prepared datasets for rerunning training.",
    "optional_files_not_present": missing_optional,
}

outputs = {
    "full": ROOT / "improvement_evidence_v2.tar.gz",
    "compact": ROOT / "improvement_evidence_v2_compact.tar.gz",
}
index_path = ROOT / "improvement_evidence_v2_archives.json"
for path in [*outputs.values(), *(Path(str(p) + ".sha256") for p in outputs.values()), index_path]:
    require(not path.exists(), f"Refusing to overwrite a previous evidence package: {path.name}")

def generated_member(tar, name, content):
    clean_relative(name)
    info = tarfile.TarInfo(name)
    info.size, info.mode, info.mtime = len(content), 0o644, 0
    tar.addfile(info, io.BytesIO(content))

temporary, output_records = [], {}
try:
    for kind, destination in outputs.items():
        chosen = {n: item for n, item in sorted(entries.items())
                  if kind == "full" or exclusion_reason(item) is None}
        omitted = [{**item["metadata"], "reason": exclusion_reason(item)}
                   for n, item in sorted(entries.items()) if n not in chosen]
        missing_completion = sorted("results_v2/" + n for n in expected_artifacts
                                    if "results_v2/" + n not in chosen)
        manifest = {
            **common, "bundle_kind": kind, "file_count": len(chosen),
            "source_file_bytes": sum(item["metadata"]["bytes"] for item in chosen.values()),
            "full_completion_artifact_verification_possible": not missing_completion,
            "completion_artifacts_missing": missing_completion,
            "omitted_from_this_bundle": omitted,
            "files": [item["metadata"] for item in chosen.values()],
            "generated_files": ["evidence_manifest.json", "SHA256SUMS"],
            "compact_notice": "Compact omits score rows and generated training rows. Use the full archive to rerun the unmodified complete artifact/metric audit." if kind == "compact" else None,
        }
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")
        sums = "".join(f"{item['metadata']['sha256']}  {name}\n" for name, item in chosen.items())
        sums += hashlib.sha256(manifest_bytes).hexdigest() + "  evidence_manifest.json\n"
        fd, temp_name = tempfile.mkstemp(prefix=".improvement-evidence-", suffix=".tar.gz.tmp", dir=ROOT)
        os.close(fd)
        temp_path = Path(temp_name)
        temporary.append(temp_path)
        with temp_path.open("wb") as raw:
            with gzip.GzipFile(filename="", mode="wb", compresslevel=6, fileobj=raw, mtime=0) as zipped:
                with tarfile.open(fileobj=zipped, mode="w", format=tarfile.PAX_FORMAT) as tar:
                    for name, item in chosen.items():
                        source = item["source"]
                        require(source.stat().st_size == item["metadata"]["bytes"] and sha(source) == item["metadata"]["sha256"],
                                f"Input changed before packaging: {name}")
                        info = tarfile.TarInfo(name)
                        info.size, info.mode, info.mtime = item["metadata"]["bytes"], 0o644, 0
                        with source.open("rb") as stream:
                            tar.addfile(info, stream)
                    generated_member(tar, "evidence_manifest.json", manifest_bytes)
                    generated_member(tar, "SHA256SUMS", sums.encode("utf-8"))
        expected_member_hashes = {name: item["metadata"]["sha256"] for name, item in chosen.items()}
        expected_member_hashes["evidence_manifest.json"] = hashlib.sha256(manifest_bytes).hexdigest()
        expected_member_hashes["SHA256SUMS"] = hashlib.sha256(sums.encode("utf-8")).hexdigest()
        with tarfile.open(temp_path, "r:gz") as tar:
            members = tar.getmembers()
            require(len(members) == len(expected_member_hashes)
                    and {m.name for m in members} == set(expected_member_hashes), "Archive member list differs")
            for member in members:
                clean_relative(member.name)
                require(member.isfile(), "Archive contains a non-regular member")
                stream = tar.extractfile(member)
                require(stream is not None, "Cannot read archive member")
                h = hashlib.sha256()
                for chunk in iter(lambda: stream.read(1024 * 1024), b""):
                    h.update(chunk)
                require(h.hexdigest() == expected_member_hashes[member.name], f"Archive member hash mismatch: {member.name}")
        output_records[kind] = {
            "filename": destination.name, "bytes": temp_path.stat().st_size, "sha256": sha(temp_path),
            "source_files": len(chosen), "archive_members": len(expected_member_hashes),
            "omitted_files": len(omitted), "missing_completion_artifacts": len(missing_completion),
            "temporary_path": temp_path,
        }
    for name, item in entries.items():
        require(sha(item["source"]) == item["metadata"]["sha256"], f"Input changed while archiving: {name}")
    # Hard-link publication is atomic and refuses to replace any existing archive.
    for kind, destination in outputs.items():
        os.link(output_records[kind]["temporary_path"], destination)
        with Path(str(destination) + ".sha256").open("x", encoding="utf-8") as stream:
            stream.write(output_records[kind]["sha256"] + "  " + destination.name + "\n")
    index = {
        "schema_version": 1, "status": "complete", "original_inputs_unchanged": True,
        "protocol_sha256": protocol["protocol_sha256"], "selections_sha256": selections["selections_sha256"],
        "archives": {kind: {k: v for k, v in item.items() if k != "temporary_path"}
                     for kind, item in output_records.items()},
        "download_recommendation": "Download compact for review; preserve full on the server for complete saved-score auditing.",
    }
    with index_path.open("x", encoding="utf-8") as stream:
        json.dump(index, stream, ensure_ascii=False, indent=2, allow_nan=False)
        stream.write("\n")
    print(json.dumps(index, ensure_ascii=False, indent=2), flush=True)
finally:
    for path in temporary:
        require(path.parent == ROOT and path.name.startswith(".improvement-evidence-"),
                "Temporary path escaped the intended directory")
        path.unlink(missing_ok=True)
PY
