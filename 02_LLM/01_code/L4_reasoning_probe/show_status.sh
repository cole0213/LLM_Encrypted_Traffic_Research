#!/bin/bash
# 실험 현황 한 화면 요약 — 보고서용 화면 캡처/시연에 쓴다. (2026-12-17)
#
# 읽기 전용이다. 캡처를 띄우거나 로그를 건드리지 않으므로 캡처가 도는 중에 돌려도 안전하다.
# 사용: bash show_status.sh          (1회 출력)
#       watch -c -n 5 bash show_status.sh   (5초마다 갱신)
set -u
cd /root/02_SGS/02_LLM/01_code/L4_reasoning_probe

B=$(tput bold 2>/dev/null || true); R=$(tput sgr0 2>/dev/null || true)

echo "${B}=== LLM 암호화 트래픽 Reasoning Effort 탐지 — 실험 현황 ===${R}"
echo "서버 163.152.223.17   $(date -u '+%Y-%m-%d %H:%M:%S UTC')   (KST $(TZ=Asia/Seoul date '+%H:%M'))"
echo

echo "${B}[진행 중인 캡처]${R}"
if pgrep -f "capture_run_strict.py" > /dev/null; then
  pgrep -af "capture_run_strict.py" | head -3 | cut -c1-110
  # 가장 최근에 쓰인 실행 로그의 끝을 보여준다 = 지금 몇 번째 콜인지.
  LAST=$(ls -t out/*_run.log 2>/dev/null | head -1)
  [ -n "${LAST:-}" ] && { echo; echo "  ${LAST}:"; tail -3 "$LAST" | sed 's/^/  /'; }
else
  echo "  대기 중 — 다음 실행 13:00 UTC (22:00 KST)"
fi
echo

echo "${B}[RQ3 날짜 축 — 일별 수집 현황]${R}"
python3 - <<'PY'
import json, glob, os, re, collections

def rows(pat, name):
    for p in sorted(glob.glob(pat)):
        if not os.path.getsize(p):
            continue
        ok = err = 0
        q = collections.defaultdict(set)
        for line in open(p, encoding="utf-8"):
            line = line.strip()
            if not line:
                continue
            try:
                d = json.loads(line)
            except Exception:
                continue
            if d.get("error"):
                err += 1
                continue
            ok += 1
            # Gemini 러너는 effort 를 안 남기고 condition 만 쓴다.
            c = re.sub(r"^think_", "", str(d.get("condition") or d.get("effort")))
            q[d["q_idx"]].add(c)
        full = sum(1 for v in q.values() if len(v) >= 3)
        day = os.path.basename(p).split("_")[-2]
        bar = "#" * round(ok / 420 * 28)
        print("  %-8s %s  %s %4d/420  오류 %3d  3조건완비 %3d"
              % (name, day, bar.ljust(28, "."), ok, err, full))

rows("out/openai_strict_rq3o_*_log.jsonl", "OpenAI")
rows("out/gem_strict_rq3_*_log.jsonl", "Gemini")
PY
echo

echo "${B}[자원]${R}"
printf "  디스크  %s\n" "$(df -h /root | tail -1 | awk '{print $3" / "$2"  사용 "$5"  여유 "$4}')"
printf "  캡처량  %s\n" "$(du -sh out 2>/dev/null | cut -f1) (pcap $(ls out/*.pcap 2>/dev/null | wc -l)개)"
printf "  누적비용 어제 1일차 \$3.940 / 상한 \$8.0\n"
