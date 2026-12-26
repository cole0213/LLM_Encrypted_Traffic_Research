# -*- coding: utf-8 -*-
"""일별 캡처 스크립트의 오류 집계를 고친다 (2026-12-16).

문제 둘:
  1) OpenAI 판: `ERR=$(grep -c ... || echo 0)`. grep -c 는 0건일 때 "0" 을 찍고
     종료코드 1 로 끝난다. 그래서 `|| echo 0` 이 한 번 더 돌아 ERR 이 "0\n0" 이 되고,
     뒤의 `[ "$ERR" -gt 21 ]` 가 "integer expression expected" 로 빠진다.
     = 5% 경고가 한 번도 동작하지 않는다.
  2) Gemini 판: 오류를 아예 안 센다. 12-15 에 88건, 12-16 에 129건이 깎였는데
     일별 로그에는 "420줄" 만 남아서 한참 뒤에야 알았다.
입력/출력: 두 쉘 스크립트 제자리 수정(.bak_err 보관).
"""
from pathlib import Path
import shutil

base = Path("/root/02_SGS/02_LLM/01_code/L4_reasoning_probe")

def patch(name, pairs):
    p = base / name
    s = p.read_text(encoding="utf-8")
    for old, new in pairs:
        n = s.count(old)
        if n != 1:
            raise SystemExit(f"{name}: 패턴 {n}번 매칭(1이어야 함)\n--- {old[:90]!r}")
        s = s.replace(old, new)
    shutil.copy(p, str(p) + ".bak_err")
    p.write_text(s, encoding="utf-8", newline="\n")
    print(f"[완료] {name}")

patch("run_rq3_openai_daily.sh", [(
'''ERR=$(grep -c '"error": "' "out/openai_strict_${TAG}_log.jsonl" 2>/dev/null || echo 0)''',
'''# grep -c 는 0건일 때 "0" 을 찍고 종료코드 1 로 끝난다. `|| echo 0` 을 붙이면
# 0 이 두 줄로 쌓여 아래 정수 비교가 통째로 깨진다. 빈 값만 0 으로 메운다.
ERR=$(grep -c '"error": "' "out/openai_strict_${TAG}_log.jsonl" 2>/dev/null)
ERR=${ERR:-0}''')])

patch("run_rq3_daily.sh", [(
'''say "$TAG 종료 rc=$RC, ${N}줄"''',
'''# 오류를 세어 함께 남긴다. 무료 한도(429)가 조용히 콜을 깎으면 줄 수만 봐서는
# 알 수 없고, '모든 날에 3조건이 다 있는 문항' 교집합이 녹은 뒤에야 들통난다.
ERR=$(grep -c '"error": "' "out/gem_strict_${TAG}_log.jsonl" 2>/dev/null)
ERR=${ERR:-0}
say "$TAG 종료 rc=$RC, ${N}줄, 오류 ${ERR}건"
if [ "$ERR" -gt 21 ]; then
  say "  !! 경고: 오류 ${ERR}건(5% 초과) — 무료 한도 소진 가능성. 문항수를 줄일 것"
fi''')])
