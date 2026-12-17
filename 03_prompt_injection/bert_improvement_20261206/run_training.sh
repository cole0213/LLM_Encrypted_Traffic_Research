#!/usr/bin/env bash
set -Eeuo pipefail
test -f /.dockerenv
work=/workspace/improvement
test -f "$work/results_v2/preflight.json"
test ! -e "$work/training_exit_code"
exec > >(tee -a "$work/training.log") 2>&1
monitor_pid=''
finish() {
  code=$?
  trap - EXIT
  if [ -n "$monitor_pid" ]; then kill "$monitor_pid" 2>/dev/null || true; fi
  printf '%s\n' "$code" > "$work/training_exit_code"
  printf 'IMPROVEMENT_EXIT_CODE=%s\n' "$code"
  exit "$code"
}
trap finish EXIT
python - <<'PY'
from pathlib import Path
import xml.etree.ElementTree as ET
import torch, transformers
root=ET.parse('/workspace/improvement/final_tests.xml').getroot()
suites=[root] if root.tag == 'testsuite' else list(root.iter('testsuite'))
assert suites and sum(int(s.get('tests',0)) for s in suites) >= 83
assert all(int(s.get('failures',0)) == 0 and int(s.get('errors',0)) == 0 for s in suites)
assert torch.__version__ == '2.6.0+cu118'
assert transformers.__version__ == '4.48.3'
assert torch.cuda.is_available() and torch.cuda.device_count() == 1
print('RUNTIME_AND_TESTS_VERIFIED',torch.cuda.get_device_name(0),flush=True)
PY
busy=$(nvidia-smi --query-compute-apps=pid --format=csv,noheader)
if [ -n "$busy" ]; then printf 'GPU_BUSY_REFUSING_TRAINING=%s\n' "$busy"; exit 30; fi
nvidia-smi --query-gpu=timestamp,index,name,memory.used,memory.total,utilization.gpu,temperature.gpu --format=csv -l 10 > "$work/gpu.csv" &
monitor_pid=$!
printf 'IMPROVEMENT_TRAINING_BEGIN %s\n' "$(date -Is)"
cd "$work/src"
python -u improvement_experiment.py --baseline-root /workspace/project --plan "$work/plan_v2.json" --output "$work/results_v2"
test -f "$work/results_v2/completion.json"
printf 'IMPROVEMENT_TRAINING_COMPLETE %s\n' "$(date -Is)"
