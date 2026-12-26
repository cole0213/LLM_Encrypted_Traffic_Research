#!/usr/bin/env bash
# run_full3way_chain.sh — free_full arm 으로 다섯 모델을 공정 비교하기 위한 순차 캡처.
#
# 무엇을: haiku 가 끝난 뒤 terra -> luna -> Gemini 를 차례로 찍는다.
#   문항은 전부 out/qfile_full3way_140.json (= openai_strict_f250_sol_rest 의 140문항).
#   sol 은 이미 찍혀 있어(answer_head 보유) 여기서 빼고, 나머지 넷만 채운다.
# 왜 순차인가: tcpdump 가 같은 인터페이스를 잡으므로 동시에 돌리면 두 캡처의 패킷이
#   한 pcap 에 섞인다. 2026-11-22 에 실제로 당했다(f250_sol/terra 가 같은 트래픽).
#   그래서 앞 캡처의 python 이 완전히 끝난 것을 확인하고 다음을 띄운다.
# 입력: out/qfile_full3way_140.json, ~/.llm_keys
# 출력: out/{anthropic,openai,gem}_strict_f140_*_{log.jsonl,<ts>.pcap}
# 작성일: 2026-12-05
set -u
cd "$(dirname "$0")"
. ~/.llm_keys

wait_clear() {
  # 앞 캡처가 끝날 때까지 기다린다. tcpdump 까지 내려간 뒤 여유를 둔다.
  while pgrep -f "capture_run_strict.py" > /dev/null; do sleep 60; done
  sleep 20
}

say() { echo "=== [$(date +%H:%M:%S)] $*"; }

say "1/4 haiku 대기"
wait_clear

say "2/4 terra 시작 (price 1/5, 상한 9)"
bash openai_capture_strict.sh f140_terra --model gpt-6.1-terra \
  --qset v2 --api responses --sleep 3 --block-shuffle \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high,xhigh,max --repeats 1 --arms free_full \
  --price-in 1 --price-out 5 --max-spend 9.0 > out/f140_terra_run.log 2>&1
wait_clear

say "3/4 luna 시작 (price 0.10/0.50, 상한 1.5)"
bash openai_capture_strict.sh f140_luna --model gpt-6-luna \
  --qset v2 --api responses --sleep 3 --block-shuffle \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high,xhigh,max --repeats 1 --arms free_full \
  --price-in 0.10 --price-out 0.50 --max-spend 1.5 > out/f140_luna_run.log 2>&1
wait_clear

say "4/4 Gemini 시작 (무료, 3조건 420콜)"
bash capture_strict.sh f140_gem --qset v2 \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high --repeats 1 --arms free_full \
  --block-shuffle > out/f140_gem_run.log 2>&1

say "전부 끝"
for t in anthropic_strict_f140_haiku openai_strict_f140_terra openai_strict_f140_luna gem_strict_f140_gem; do
  f=out/${t}_log.jsonl
  [ -f "$f" ] && echo "  $t : $(wc -l < $f)줄" || echo "  $t : 없음"
done
