#!/usr/bin/env bash
# run_rq3_daily.sh — RQ3(날짜 일반화) 일별 반복 캡처. cron 이 하루 한 번 부른다.
#
# 무엇을: 같은 140문항·같은 3조건·같은 free_full arm 을 매일 한 번씩 찍는다.
#   태그에 날짜가 들어가 out/gem_strict_rq3_<YYYYMMDD>_log.jsonl 로 날마다 분리된다.
# 왜 Gemini 인가: (1) 무료라 7일을 돌려도 0원 (2) 탐지가 제일 잘 되는 모델이라
#   날짜 때문에 신호가 줄면 가장 민감하게 보인다 (3) 하루 500콜 한도에 420콜이 들어간다.
# 왜 같은 시각인가: 시각까지 흔들면 '날짜 효과' 와 '시간대 효과' 를 못 가른다.
#   시간대 축은 날짜 축이 끝난 뒤에 따로 잰다.
#
# 동시 캡처 금지: tcpdump 가 같은 인터페이스를 잡으므로 다른 캡처와 겹치면
#   두 캡처의 패킷이 한 pcap 에 섞인다(2026-11-22 에 실제로 $7.47 을 날렸다).
#   flock 으로 막는다. 2026-12-14 변경: 못 잡으면 종료가 아니라 **최대 4시간 기다린다**.
#   건너뛰면 7일 시리즈에 구멍이 나고 날짜 축 비교가 그만큼 약해진다. cron 이 쌓일 걱정은
#   아래 '같은 날 로그가 있으면 종료' 가드가 이미 막는다.
#
# 입력: out/qfile_full3way_140.json, ~/.llm_keys
# 출력: out/gem_strict_rq3_<날짜>_{log.jsonl,<ts>.pcap}, out/rq3_daily.log
# 작성일: 2026-12-14
set -u
cd /root/02_SGS/02_LLM/01_code/L4_reasoning_probe
. ~/.llm_keys

# 수집 마지막 날(UTC). 이 날짜까지 찍고 멈춘다. 2026-12-21 에 7일 고정에서 바꿨다.
END_DATE=20261224

DAY=$(date +%Y%m%d)
TAG="rq3_${DAY}"
LOGF=out/rq3_daily.log
say() { echo "[$(date "+%Y-%m-%d %H:%M:%S")] $*" >> "$LOGF"; }

exec 9>out/.capture.lock
if ! flock -w 14400 9; then
  say "$TAG 건너뜀 — 다른 캡처가 4시간 넘게 락을 잡고 있다"
  exit 0
fi

# 이미 오늘 찍었으면 다시 찍지 않는다. cron 이 중복 실행돼도 한도를 두 번 안 쓴다.
if [ -s "out/gem_strict_${TAG}_log.jsonl" ]; then
  say "$TAG 건너뜀 — 오늘 로그가 이미 있다"
  exit 0
fi

# 7일치가 이미 모였으면 더 안 찍는다. cron 을 지우는 걸 잊어도 무료 한도를 계속
# 갉아먹지 않게 한다. 더 받고 싶으면 out/rq3_7days.done 을 지우면 다시 돈다.
if [ -f out/rq3_7days.done ]; then
  say "$TAG 건너뜀 — 7일치가 이미 모였다(out/rq3_7days.done)"
  exit 0
fi

say "$TAG 시작 (140문항 x 3조건 = 420콜, 무료)"
bash capture_strict.sh "$TAG" --qset v2 \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high --repeats 1 --arms free_full \
  --block-shuffle > "out/${TAG}_run.log" 2>&1
RC=$?
N=0
[ -f "out/gem_strict_${TAG}_log.jsonl" ] && N=$(wc -l < "out/gem_strict_${TAG}_log.jsonl")
# 오류를 세어 함께 남긴다. 무료 한도(429)가 조용히 콜을 깎으면 줄 수만 봐서는
# 알 수 없고, '모든 날에 3조건이 다 있는 문항' 교집합이 녹은 뒤에야 들통난다.
ERR=$(grep -c '"error": "' "out/gem_strict_${TAG}_log.jsonl" 2>/dev/null)
ERR=${ERR:-0}
say "$TAG 종료 rc=$RC, ${N}줄, 오류 ${ERR}건"
if [ "$ERR" -gt 21 ]; then
  say "  !! 경고: 오류 ${ERR}건(5% 초과) — 무료 한도 소진 가능성. 문항수를 줄일 것"
fi

# 7일치가 모이면 알림용 표식을 남긴다(분석은 사람이 돌린다).
DAYS=$(ls out/gem_strict_rq3_*_log.jsonl 2>/dev/null | wc -l)
say "  누적 ${DAYS}일치"
if [ "$(date -u +%Y%m%d)" -ge "$END_DATE" ]; then
  touch out/rq3_7days.done
  say "  $END_DATE 도달 — 수집 종료(${DAYS}일치). out/rq3_7days.done 생성"
fi
