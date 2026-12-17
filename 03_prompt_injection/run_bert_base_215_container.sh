set -Eeuo pipefail
mkdir -p /workspace/project
exec > >(tee -a /workspace/run.log) 2>&1
monitor_pid=""
finish() {
  code=$?
  trap - EXIT
  if [ -n "$monitor_pid" ]; then kill "$monitor_pid" 2>/dev/null || true; fi
  printf '%s\n' "$code" > /workspace/exit_code
  echo "RUN_EXIT_CODE=$code"
  exit "$code"
}
trap finish EXIT
echo "SOURCE_COMMIT=767cccb53081d7928e3b3b1f8b1aaad22047f24e"
python - <<'PY'
import hashlib, json, pathlib, shutil, tarfile, urllib.request
root = pathlib.Path("/workspace/project")
commit = "767cccb53081d7928e3b3b1f8b1aaad22047f24e"
archive = pathlib.Path("/workspace/source.tar.gz")
urllib.request.urlretrieve("https://codeload.github.com/cole0213/boundarylab-prompt-injection/tar.gz/" + commit, archive)
with tarfile.open(archive) as tf:
    for member in tf:
        parts = pathlib.PurePosixPath(member.name).parts[1:]
        if not parts:
            continue
        assert ".." not in parts
        dest = root.joinpath(*parts)
        if member.isdir():
            dest.mkdir(parents=True, exist_ok=True)
        elif member.isfile():
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tf.extractfile(member) as src, dest.open("wb") as dst:
                shutil.copyfileobj(src, dst)
        else:
            raise RuntimeError("Unexpected archive member: " + member.name)
metadata = {"branch": "experiment/bert-base-comparison", "commit": commit,
            "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}
(root / "source_provenance.json").write_text(json.dumps(metadata, indent=2) + "\n")
print(metadata, flush=True)
PY
cd /workspace/project
python -m pip uninstall -y torchvision torchaudio
python -m pip install --no-cache-dir --disable-pip-version-check -r requirements-experiment.txt
python - <<'PY'
import json, pathlib, platform
import torch, transformers
assert torch.__version__ == "2.6.0+cu118", torch.__version__
assert transformers.__version__ == "4.48.3", transformers.__version__
assert torch.cuda.is_available() and torch.cuda.device_count() == 1
info = {"python": platform.python_version(), "torch": torch.__version__,
        "transformers": transformers.__version__, "cuda": torch.version.cuda,
        "gpu": torch.cuda.get_device_name(0)}
print("RUNTIME_VERIFIED", info, flush=True)
pathlib.Path("/workspace/runtime.json").write_text(json.dumps(info, indent=2) + "\n")
PY
python -m pytest -q --junitxml=/workspace/validation.xml tests
busy=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)
if [ -n "$busy" ]; then echo "GPU became busy; refusing to begin training: $busy"; exit 30; fi
nvidia-smi --query-gpu=timestamp,index,name,memory.used,memory.total,utilization.gpu,temperature.gpu --format=csv -l 10 > /workspace/gpu.csv &
monitor_pid=$!
echo "TRAINING_BEGIN BERT_BASE batch=8 fp32 seeds=42,43,44 epochs=3"
python -u experiment.py --root /workspace/project --device cuda
python - <<'PY'
import json
from pathlib import Path
r = Path("/workspace/project/results_bert_base")
read = lambda name: json.loads((r / name).read_text())
c, p, s = (read(name) for name in ("completion.json", "protocol.json", "selections.json"))
conditions = {"bert_single", "bert_general", "bert_individual", "bert_paired"}
assert c["n_evaluated_models"] == 12 and set(c["conditions"]) == conditions
assert c["protocol_sha256"] == p["protocol_sha256"] == s["protocol_sha256"]
assert c["selections_sha256"] == s["selections_sha256"]
assert s["all_training_and_tuning_completed"] is True
assert p["model"] == {"repo_id": "google-bert/bert-base-uncased", "revision": "86b5e0934494bd15c9632b12f734a8a67f723594"}
for condition in conditions:
    runs = s["conditions"][condition]
    assert sorted(run["seed"] for run in runs) == [42, 43, 44]
    assert all(run["threshold"] == 0.5 for run in runs)
for filename in ("summary.json", "all_metrics.json", "prediction_changes.json", "paired_vs_individual_bootstrap.json"):
    assert (r / filename).is_file(), filename
print("COMPLETION_VERIFIED", json.dumps(c), flush=True)
PY