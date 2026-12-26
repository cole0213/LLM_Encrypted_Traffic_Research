"""Host-side orchestration only. All imports/tests/training run in existing Docker."""
from __future__ import annotations

import csv
import fcntl
import io
import json
import os
from pathlib import Path
import socket
import signal
import subprocess
import sys
import time
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

CONTAINER = "sgs-prompt-boundary-20261202"
BASE = Path(__file__).resolve().parent
EXPECTED_BASE = Path("/root/06_SGS/bert_base_20261203")
MIN_FREE_MIB = 8192
MAX_IDLE_UTIL = 10
EXPECTED_MODEL = "google-bert/bert-base-uncased"
SOURCE_FILES = (
    "AGENTS.md", "README.md", "requirements-experiment.txt",
    "experiment.py", "bert_runner.py", "data_pipeline.py", "retrieval.py",
)
TRAIN_COMMAND = (
    'echo $$ > "$1/active.pid"; '
    'exec python -u "$1/experiment.py" --root "$1" --device cuda '
    '--micro-batch-size 4 --eval-batch-size 8 --precision auto'
)
GPU_UUID = None
RUN = None
ROOT = None
CHILD = None


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run(args, timeout=60):
    result = subprocess.run(args, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode:
        raise RuntimeError(f"{args[0]} exited {result.returncode}: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def docker(*args, timeout=120):
    return run(["docker", "exec", CONTAINER, *args], timeout=timeout)


def status(stage, **details):
    payload = {
        "updated_utc": now(), "stage": stage, "controller_pid": os.getpid(),
        "attempt": RUN.name if RUN else None,
        "host_run_directory": str(RUN) if RUN else None,
        "container": CONTAINER, "container_root": ROOT,
        "gpu_uuid": GPU_UUID, **details,
    }
    for path in (RUN / "status.json", BASE / "latest.json"):
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        temp.replace(path)
    print(json.dumps(payload, ensure_ascii=False), flush=True)


def gpu_snapshot():
    raw = run([
        "nvidia-smi", "-i", GPU_UUID,
        "--query-gpu=uuid,name,memory.total,memory.used,memory.free,utilization.gpu",
        "--format=csv,noheader,nounits",
    ])
    rows = list(csv.reader(io.StringIO(raw)))
    if len(rows) != 1:
        raise RuntimeError("Expected exactly one selected GPU")
    values = [v.strip() for v in rows[0]]
    apps_raw = run([
        "nvidia-smi", "--query-compute-apps=gpu_uuid,pid,used_gpu_memory",
        "--format=csv,noheader,nounits",
    ])
    apps = []
    for row in csv.reader(io.StringIO(apps_raw)):
        if len(row) == 3 and row[0].strip() == GPU_UUID:
            apps.append({"pid": int(row[1].strip()), "used_memory_mib": row[2].strip()})
    return {
        "utc": now(), "uuid": values[0], "name": values[1],
        "total_mib": int(values[2]), "used_mib": int(values[3]),
        "free_mib": int(values[4]), "utilization_percent": int(values[5]),
        "compute_processes": apps,
    }


def record_gpu(snapshot):
    with (RUN / "gpu_samples.jsonl").open("a", encoding="utf-8") as stream:
        stream.write(json.dumps(snapshot) + "\n")


def require_idle_gpu():
    for sample_index in range(3):
        snapshot = gpu_snapshot()
        record_gpu(snapshot)
        if snapshot["compute_processes"]:
            raise RuntimeError("Selected GPU already has compute processes; no training was started")
        if snapshot["free_mib"] < MIN_FREE_MIB or snapshot["utilization_percent"] > MAX_IDLE_UTIL:
            raise RuntimeError(f"Selected GPU is not sufficiently idle: {snapshot}")
        if sample_index < 2:
            time.sleep(2)


def own_gpu_pids():
    output = run(["docker", "top", CONTAINER, "-eo", "pid,args"])
    pids = set()
    for line in output.splitlines()[1:]:
        fields = line.strip().split(None, 1)
        if len(fields) == 2 and ROOT in fields[1] and "experiment.py" in fields[1]:
            pids.add(int(fields[0]))
    return pids


def stop_own_training():
    # Confirm this unique root's actual container process, not just docker CLI.
    code = r"""
import os, pathlib, signal, sys
root = pathlib.Path(sys.argv[1])
p = root / "active.pid"
alive = False
if p.exists():
    pid = int(p.read_text().strip())
    cmd = pathlib.Path(f"/proc/{pid}/cmdline")
    if pid > 1 and cmd.exists():
        args = cmd.read_bytes().split(b"\0")
        alive = (str(root / "experiment.py").encode() in args
                 or (b"pytest" in args and str(root / "tests").encode() in args))
        if alive and sys.argv[2] != "check":
            try:
                os.kill(pid, getattr(signal, sys.argv[2]))
            except ProcessLookupError:
                alive = False
print(int(alive))
"""
    def target_alive(action="check"):
        return docker("python", "-c", code, ROOT, action).strip() == "1"

    if target_alive():
        target_alive("SIGTERM")
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and target_alive():
            time.sleep(1)
        if target_alive():
            target_alive("SIGKILL")
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline and target_alive():
                time.sleep(1)
            if target_alive():
                raise RuntimeError("The registered experiment PID did not exit")
    if CHILD is not None and CHILD.poll() is None:
        try:
            CHILD.wait(timeout=10)
        except subprocess.TimeoutExpired:
            # A just-starting Docker exec may write active.pid after the first
            # check. Recheck and stop the registered process before its CLI.
            if target_alive():
                target_alive("SIGTERM")
                deadline = time.monotonic() + 20
                while time.monotonic() < deadline and target_alive():
                    time.sleep(1)
                if target_alive():
                    target_alive("SIGKILL")
                    deadline = time.monotonic() + 10
                    while time.monotonic() < deadline and target_alive():
                        time.sleep(1)
                    if target_alive():
                        raise RuntimeError("Late-starting registered process did not exit")
            if CHILD.poll() is None:
                CHILD.terminate()
                CHILD.wait(timeout=10)
            if target_alive():
                raise RuntimeError("Container process remains after Docker CLI cleanup")

def export_artifacts():
    # Never export model checkpoints or caches in the polling loop.
    code = r"""
import pathlib, tarfile, sys
root = pathlib.Path(sys.argv[1])
with tarfile.open(root / "artifacts.tar.gz", "w:gz") as archive:
    for path in sorted((root / "results").rglob("*")):
        if path.is_file() and not path.is_symlink() and path.suffix in {".json", ".jsonl", ".png", ".svg"} and "checkpoint" not in path.relative_to(root).parts:
            archive.add(path, arcname=str(path.relative_to(root)), recursive=False)
"""
    docker("python", "-c", code, ROOT, timeout=300)
    run(["docker", "cp", f"{CONTAINER}:{ROOT}/artifacts.tar.gz", str(RUN / "artifacts.tar.gz")], timeout=300)


def execute():
    global GPU_UUID, CHILD
    inspection = json.loads(run(["docker", "inspect", CONTAINER]))[0]
    safe_inspection = {
        "name": inspection.get("Name"), "image": inspection.get("Config", {}).get("Image"),
        "state": inspection.get("State", {}).get("Status"),
        "privileged": inspection["HostConfig"].get("Privileged"),
        "device_requests": inspection["HostConfig"].get("DeviceRequests"),
        "memory_limit_bytes": inspection["HostConfig"].get("Memory"),
        "nano_cpus": inspection["HostConfig"].get("NanoCpus"),
        "mounts": inspection.get("Mounts"),
    }
    (RUN / "container_inspect.json").write_text(json.dumps(safe_inspection, indent=2), encoding="utf-8")
    if inspection["State"]["Status"] != "running":
        raise RuntimeError("The existing approved container must already be running")
    if inspection["HostConfig"].get("Privileged") or inspection.get("Mounts"):
        raise RuntimeError("Refusing a privileged container or any host/volume mount")
    devices = inspection["HostConfig"].get("DeviceRequests") or []
    host_gpu = run(["nvidia-smi", "-i", "0", "--query-gpu=uuid", "--format=csv,noheader"]).strip()
    if len(devices) != 1 or devices[0].get("DeviceIDs") not in (["0"], [host_gpu]):
        raise RuntimeError("Container GPU assignment differs from the approved single host GPU 0")
    visible = docker("nvidia-smi", "--query-gpu=uuid", "--format=csv,noheader").splitlines()
    if [v.strip() for v in visible] != [host_gpu]:
        raise RuntimeError("Container GPU UUID does not match the approved host GPU 0")
    GPU_UUID = host_gpu
    environment = docker("python", "-c",
        "import json,platform,pathlib,torch,transformers;"
        "assert platform.system()=='Linux' and pathlib.Path('/.dockerenv').exists();"
        "assert torch.cuda.is_available() and torch.cuda.device_count()==1;"
        "print(json.dumps({'torch':torch.__version__,'transformers':transformers.__version__,"
        "'gpu':torch.cuda.get_device_name(0),'gpu_count':torch.cuda.device_count()}))")
    (RUN / "environment.json").write_text(environment, encoding="utf-8")
    versions = json.loads(environment)
    if versions["torch"] != "2.6.0+cu118" or versions["transformers"] != "4.48.3":
        raise RuntimeError("Runtime versions differ from the prepared code; no packages were changed")
    free_kib = int(docker("df", "-Pk", "/workspace").splitlines()[-1].split()[3])
    if free_kib < 12 * 1024 * 1024:
        raise RuntimeError("At least 12 GiB free container storage is required")
    status("checking_gpu")
    require_idle_gpu()
    status("copying_project")
    docker("mkdir", "-p", ROOT + "/data")
    # Copy existing cached data, then restore this experiment's pinned manifest.
    docker("cp", "-a", "/workspace/project/data/.", ROOT + "/data/")
    for filename in SOURCE_FILES:
        run(["docker", "cp", str(BASE / filename), f"{CONTAINER}:{ROOT}/{filename}"])
    run(["docker", "cp", str(BASE / "tests"), f"{CONTAINER}:{ROOT}/tests"])
    run(["docker", "cp", str(BASE / "data" / "manifest.json"), f"{CONTAINER}:{ROOT}/data/manifest.json"])
    status("validating")
    validation_command = (
        'echo $$ > "$1/active.pid"; '
        'exec python -m pytest -q --junitxml "$1/validation.xml" "$1/tests"'
    )
    with (RUN / "validation.log").open("w", encoding="utf-8") as log:
        CHILD = subprocess.Popen(
            ["docker", "exec", "-w", ROOT, CONTAINER, "bash", "-c", validation_command, "bash", ROOT],
            stdout=log, stderr=subprocess.STDOUT)
        validation_code = CHILD.wait(timeout=600)
    if validation_code:
        raise RuntimeError(f"Remote Docker regression tests failed: exit {validation_code}")
    run(["docker", "cp", f"{CONTAINER}:{ROOT}/validation.xml", str(RUN / "validation.xml")])
    tests = ET.parse(RUN / "validation.xml").getroot().iter("testcase")
    gpu_cases = [test for test in tests if "test_gpu_training" in test.attrib.get("classname", "")]
    if len(gpu_cases) != 2 or any(list(test) for test in gpu_cases):
        raise RuntimeError("Both GPU integration tests must execute and pass without skips")
    # Tests are finished and have released their context. Check again before training.
    require_idle_gpu()
    status("training", effective_batch_size=32, micro_batch_size=4, evaluation_batch_size=8)
    conflicts = 0
    with (RUN / "experiment.log").open("w", encoding="utf-8") as log:
        CHILD = subprocess.Popen(
            ["docker", "exec", "-w", ROOT, CONTAINER, "bash", "-c", TRAIN_COMMAND, "bash", ROOT],
            stdout=log, stderr=subprocess.STDOUT)
        while CHILD.poll() is None:
            snapshot = gpu_snapshot()
            record_gpu(snapshot)
            ours = own_gpu_pids()
            foreign = [p for p in snapshot["compute_processes"] if p["pid"] not in ours]
            conflicts = conflicts + 1 if foreign else 0
            if conflicts >= 2:
                status("stopping_for_gpu_conflict", other_compute_processes=foreign)
                stop_own_training()
                raise RuntimeError("Another GPU workload appeared; only this experiment was stopped")
            time.sleep(10)
        code = CHILD.wait()
    (RUN / "training_exit_code.txt").write_text(str(code) + "\n", encoding="utf-8")
    export_artifacts()
    if code != 0:
        raise RuntimeError(f"BERT experiment exited {code}; inspect experiment.log")
    completion = json.loads(docker("cat", ROOT + "/results/completion.json"))
    protocol = json.loads(docker("cat", ROOT + "/results/protocol.json"))
    selections = json.loads(docker("cat", ROOT + "/results/selections.json"))
    if (completion.get("n_evaluated_models") != 10
            or protocol["model"]["repo_id"] != EXPECTED_MODEL
            or completion["protocol_sha256"] != selections["protocol_sha256"]
            or completion["protocol_sha256"] != protocol["protocol_sha256"]
            or completion["selections_sha256"] != selections["selections_sha256"]):
        raise RuntimeError("Completion/protocol validation failed")
    (RUN / "completion.json").write_text(json.dumps(completion, indent=2), encoding="utf-8")
    status("completed", training_exit_code=0, artifacts="artifacts.tar.gz")


def main():
    global RUN, ROOT
    if sys.platform != "linux" or socket.gethostname().split(".")[0] != "nmlab99" or BASE != EXPECTED_BASE:
        raise SystemExit("Controller must run only from /root/06_SGS/bert_base_20261203 on nmlab99")
    with (BASE / "controller.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("A BERT Base controller is already running; inspect latest.json")
        attempt = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S") + f"_{os.getpid()}"
        RUN = BASE / "runs" / attempt
        RUN.mkdir(parents=True, exist_ok=False)
        ROOT = "/workspace/bert_base_" + attempt
        def request_stop(signum, _frame):
            raise RuntimeError(f"Controller received signal {signum}")
        signal.signal(signal.SIGTERM, request_stop)
        signal.signal(signal.SIGINT, request_stop)
        status("starting")
        try:
            execute()
        except BaseException as error:
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            cleanup_error_text = None
            if CHILD is not None:
                try:
                    stop_own_training()
                except Exception as cleanup_error:
                    cleanup_error_text = str(cleanup_error)
                    print(f"Cleanup error: {cleanup_error}", flush=True)
            status("failed", error=str(error), cleanup_error=cleanup_error_text,
                   cleanup_confirmed=cleanup_error_text is None)
            (RUN / "controller_exit_code.txt").write_text("1\n", encoding="utf-8")
            raise
        else:
            (RUN / "controller_exit_code.txt").write_text("0\n", encoding="utf-8")


if __name__ == "__main__":
    main()
