#!/bin/bash
# RQ3 OpenAI 7일치 pcap 일괄 파싱 (2026-12-21)
#
# 날짜 축 분석(1일차 학습 -> 나머지 날 시험)을 돌리려면 날짜별 CSV 가 필요하다.
# pcap 과 로그는 TAG 로 짝지어진다: gem_strict_<TAG>_<ts>.pcap <-> gem_strict_<TAG>_log.jsonl
#
# 출력: out/openai_rq3o_<날짜>.csv, 진행로그 out/parse_rq3_openai.log
set -u
cd /root/02_SGS/02_LLM/01_code/L4_reasoning_probe
LOG=out/parse_rq3_openai.log
: > "$LOG"

for P in out/openai_strict_rq3o_*.pcap; do
  B=$(basename "$P" .pcap)
  # openai_strict_rq3o_20261214_20261214_055432 -> 태그는 앞 4토큰
  TAG=$(echo "$B" | cut -d_ -f3-4)          # rq3o_20261216
  DAY=$(echo "$TAG" | cut -d_ -f2)
  JL="out/openai_strict_${TAG}_log.jsonl"
  OUT="out/openai_rq3o_${DAY}.csv"
  if [ ! -s "$JL" ]; then
    echo "[건너뜀] $DAY — 로그 없음 $JL" >> "$LOG"; continue
  fi
  echo "[시작] $DAY  pcap=$(basename "$P")  로그=$(basename "$JL")" >> "$LOG"
  python3 parse_pcap.py "$P" "$JL" --local-ip 163.152.223.17 --out "$OUT" >> "$LOG" 2>&1
  RC=$?
  N=$( [ -f "$OUT" ] && wc -l < "$OUT" || echo 0 )
  echo "[종료] $DAY rc=$RC  ${N}줄 -> $OUT" >> "$LOG"
done
echo "[전체완료] $(date -u "+%F %T UTC")" >> "$LOG"
