# -*- coding: utf-8 -*-
"""free_open arm 을 groq_capture_run_strict.py 에도 추가 (2026-12-14).

왜 여기도: openai_capture_run_strict.py 는 FREE_ARMS/build_arm/parse_arms 를
Gemini 모듈이 아니라 groq 모듈에서 import 한다. 사본이 둘이라 한쪽만 고치면
`--arms free_open` 이 정수 변환으로 떨어진다(ValueError).
"""
from pathlib import Path
import shutil

p = Path("/root/02_SGS/02_LLM/01_code/L4_reasoning_probe/groq_capture_run_strict.py")
s = p.read_text(encoding="utf-8")
old = r'''    "free_full":  "\n\n정답을 고르고, 풀이 과정을 단계별로 자세히 설명하라.",
}'''
new = r'''    "free_full":  "\n\n정답을 고르고, 풀이 과정을 단계별로 자세히 설명하라.",
    # 2026-12-14 추가. 지시문을 아예 붙이지 않는 arm (악성/정상 프롬프트 실험용).
    # 위 둘은 "정답을 고르고"라서 객관식 전제고, 자유 서술형 문항엔 말이 안 된다.
    # 주의: 빈 문자열은 falsy 다. 호출부는 `INSTR if instr is None else instr` 로 받아야 한다.
    "free_open":  "",
}'''
assert s.count(old) == 1, "FREE_ARMS 블록을 못 찾았다"
shutil.copy(p, str(p) + ".bak_pi")
p.write_text(s.replace(old, new), encoding="utf-8", newline="\n")
print("[완료] groq_capture_run_strict.py: free_open 추가")
