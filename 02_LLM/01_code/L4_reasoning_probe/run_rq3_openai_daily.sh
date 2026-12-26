#!/bin/bash
# RQ3 날짜 축 — OpenAI(gpt-6.1-sol) 일별 캡처 (2026-12-16)
#
# 묻는 것: 어제 데이터로 학습한 탐지기가 오늘도 되는가. 같은 설정을 매일 한 번씩 찍어
#   1일차 학습 -> 2~7일차 시험으로 잰다. 시간대 축은 날짜 축이 끝난 뒤 따로 잰다.
#
# 왜 Gemini 에서 옮겼나 (2026-12-16):
#   무료 한도 때문이다. 12-15 에 206번째 콜부터 429 RESOURCE_EXHAUSTED 가 나서
#   420콜 중 88개를 잃었고, '모든 날에 3조건이 다 있는 문항'이 140 -> 99 로 줄었다.
#   날이 갈수록 그 교집합이 더 녹으면 날짜 축 질문 자체에 답을 못 한다.
#   OpenAI 는 일일 한도가 없어 420콜을 매일 온전히 찍을 수 있다.
#   ※ Gemini 쪽 cron 은 그대로 둔다 — 공짜라 버릴 이유가 없고, 두 provider 의
#     날짜 축을 나란히 보면 결과가 모델 특유의 것인지 가릴 수 있다.
#
# 왜 sol 인가: 모델 안 3조건 탐지율이 OpenAI 중 제일 높다(65.5%, terra 60.0%, luna 43.1%).
#   전이를 재려면 1일차에 잴 신호가 있어야 한다. 약한 모델로 재면 잡음을 재게 된다.
#
# 동시 캡처 금지: tcpdump 가 같은 인터페이스를 잡으므로 Gemini 캡처와 같은 락을 쓴다.
#   Gemini 가 09:00 UTC 에 떠서 최대 3시간 걸리므로 이 작업은 13:00 UTC 로 띄운다.
#   그래도 겹치면 락을 최대 4시간 기다린다(건너뛰면 그날이 빈다).
#
# 입력: out/qfile_full3way_140.json, ~/.llm_keys
# 출력: out/openai_strict_rq3o_<날짜>_{log.jsonl,<ts>.pcap}, out/rq3_openai_daily.log
set -u
cd /root/02_SGS/02_LLM/01_code/L4_reasoning_probe

# 수집 마지막 날(UTC). 이 날짜까지 찍고 멈춘다. 2026-12-21 에 7일 고정에서 바꿨다.
END_DATE=20261224

TAG="rq3o_$(date -u +%Y%m%d)"
LOGF=out/rq3_openai_daily.log
DONE=out/rq3_openai_7days.done
say() { echo "[$(date -u '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOGF"; }

# 7일을 다 채우면 더 찍지 않는다. cron 지우는 걸 잊어도 돈이 계속 나가지 않게 하는 안전장치다.
if [ -f "$DONE" ]; then
  say "$TAG 건너뜀 — 7일치가 이미 찼다"; exit 0
fi

# cron 이 중복 실행돼도 같은 날을 두 번 찍지 않는다.
if [ -s "out/openai_strict_${TAG}_log.jsonl" ]; then
  say "$TAG 건너뜀 — 오늘 로그가 이미 있다"; exit 0
fi

exec 9>out/.capture.lock
if ! flock -w 14400 9; then
  say "$TAG 건너뜀 — 다른 캡처가 4시간 넘게 락을 잡고 있다"; exit 0
fi

set -a; . ~/.llm_keys; set +a

say "$TAG 시작 (140문항 x 3조건 = 420콜, gpt-6.1-sol)"
bash openai_capture_strict.sh "$TAG" \
  --model gpt-6.1-sol --api responses \
  --qset v2 --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high --repeats 1 --arms free_full \
  --block-shuffle --sleep 3 \
  --price-in 2 --price-out 10 --max-spend 8.0 \
  > "out/${TAG}_run.log" 2>&1
RC=$?

N=$(wc -l < "out/openai_strict_${TAG}_log.jsonl" 2>/dev/null || echo 0)
# grep -c 는 0건일 때 "0" 을 찍고 종료코드 1 로 끝난다. `|| echo 0` 을 붙이면
# 0 이 두 줄로 쌓여 아래 정수 비교가 통째로 깨진다. 빈 값만 0 으로 메운다.
ERR=$(grep -c '"error": "' "out/openai_strict_${TAG}_log.jsonl" 2>/dev/null)
ERR=${ERR:-0}
say "$TAG 종료 rc=$RC, ${N}줄, 오류 ${ERR}건"
# 오류가 5% 를 넘으면 눈에 띄게 남긴다. 조용히 깎이면 나중에 교집합이 녹은 걸 뒤늦게 안다.
if [ "$ERR" -gt 21 ]; then
  say "  !! 경고: 오류 ${ERR}건 — 원인을 확인할 것"
fi

DAYS=$(ls out/openai_strict_rq3o_*_log.jsonl 2>/dev/null | wc -l)
say "  누적 ${DAYS}일치"
if [ "$(date -u +%Y%m%d)" -ge "$END_DATE" ]; then
  touch "$DONE"
  say "  $END_DATE 도달 — 수집 종료(${DAYS}일치). 이후 실행은 건너뛴다. 분석을 돌릴 것"
fi
