#!/usr/bin/env bash
# terra -> luna free_full 재캡처 (2026-12-06 키 무효화로 날아간 분).
#
# 무엇을: out/qfile_full3way_140.json 140문항을 free_full arm, 5조건으로 찍는다.
#   haiku/Gemini/sol 과 문항·arm 이 같아 다섯 모델 표가 완성된다.
# 왜 순차인가: tcpdump 가 같은 인터페이스를 잡는다. 동시에 돌리면 두 캡처의 패킷이
#   한 pcap 에 섞인다(2026-11-22 실제 사고).
#   openai_capture_strict.sh 는 python 을 **포그라운드로** 돌리고 끝나면 tcpdump 를
#   내리므로, 그냥 차례로 호출하면 된다. run_full3way_chain.sh 의 wait_clear(pgrep)는
#   좀비 감시 프로세스를 제 캡처로 오인해 15시간 멈춘 적이 있어 여기서는 쓰지 않는다.
# 입력: out/qfile_full3way_140.json, ~/.llm_keys
# 출력: out/openai_strict_f140_{terra,luna}_{log.jsonl,<ts>.pcap}
# 작성일: 2026-12-10
set -u
cd "$(dirname "$0")"
. ~/.llm_keys

say() { echo "[$(date +%H:%M:%S)] $*" | tee -a out/terra_luna_261210.log; }

say "1/2 terra 시작 (gpt-6.1-terra, price 1/5, 상한 9.0, 700콜)"
bash openai_capture_strict.sh f140_terra --model gpt-6.1-terra \
  --qset v2 --api responses --sleep 3 --block-shuffle \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high,xhigh,max --repeats 1 --arms free_full \
  --price-in 1 --price-out 5 --max-spend 9.0 > out/f140_terra_run.log 2>&1
say "1/2 terra 종료 (rc=$?)"

say "2/2 luna 시작 (gpt-6-luna, price 0.10/0.50, 상한 1.5, 700콜)"
bash openai_capture_strict.sh f140_luna --model gpt-6-luna \
  --qset v2 --api responses --sleep 3 --block-shuffle \
  --qfile out/qfile_full3way_140.json \
  --efforts low,medium,high,xhigh,max --repeats 1 --arms free_full \
  --price-in 0.10 --price-out 0.50 --max-spend 1.5 > out/f140_luna_run.log 2>&1
say "2/2 luna 종료 (rc=$?)"

for t in openai_strict_f140_terra openai_strict_f140_luna; do
  f=out/${t}_log.jsonl
  if [ -f "$f" ]; then say "  $t : $(wc -l < $f)줄"; else say "  $t : 없음"; fi
done
say "전부 끝"
touch out/terra_luna_261210.done
