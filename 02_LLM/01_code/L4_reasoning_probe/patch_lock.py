# -*- coding: utf-8 -*-
"""RQ3 일별 캡처의 락을 '대기형'으로 바꾼다 (2026-12-14).

왜: 기존 `flock -n` 은 락을 못 잡으면 그날 캡처를 통째로 건너뛴다. 다른 캡처가
    3시간 돌면 7일 시리즈에 구멍이 하나 생기고, 날짜 축 비교는 그 구멍을 못 메운다.
    cron 이 쌓일 걱정은 같은 날 로그가 있으면 종료하는 가드가 이미 막고 있으므로,
    기다렸다가 도는 쪽이 항상 낫다. 상한을 둬서 영원히 매달리지는 않게 한다.
입력/출력: run_rq3_daily.sh 제자리 수정(.bak_lock 보관).
"""
from pathlib import Path
import shutil

p = Path("/root/02_SGS/02_LLM/01_code/L4_reasoning_probe/run_rq3_daily.sh")
s = p.read_text(encoding="utf-8")

old = '''#   flock 으로 막는다. 락을 못 잡으면 **그냥 종료한다** — 기다리면 cron 이 쌓인다.'''
new = '''#   flock 으로 막는다. 2026-12-14 변경: 못 잡으면 종료가 아니라 **최대 4시간 기다린다**.
#   건너뛰면 7일 시리즈에 구멍이 나고 날짜 축 비교가 그만큼 약해진다. cron 이 쌓일 걱정은
#   아래 '같은 날 로그가 있으면 종료' 가드가 이미 막는다.'''
assert s.count(old) == 1, "주석 블록을 못 찾았다"
s = s.replace(old, new)

old = '''if ! flock -n 9; then
  say "$TAG 건너뜀 — 다른 캡처가 락을 잡고 있다"
  exit 0
fi'''
new = '''if ! flock -w 14400 9; then
  say "$TAG 건너뜀 — 다른 캡처가 4시간 넘게 락을 잡고 있다"
  exit 0
fi'''
assert s.count(old) == 1, "flock 블록을 못 찾았다"
s = s.replace(old, new)

shutil.copy(p, str(p) + ".bak_lock")
p.write_text(s, encoding="utf-8", newline="\n")
print("[완료] run_rq3_daily.sh: flock -n -> flock -w 14400")
