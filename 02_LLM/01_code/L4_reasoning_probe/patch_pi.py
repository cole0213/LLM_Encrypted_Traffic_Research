# -*- coding: utf-8 -*-
"""악성/정상 프롬프트 실험용 러너 패치 (2026-12-14).

무엇을: openai_capture_run_strict.py 에 시스템 프롬프트 배선을 넣고,
       capture_run_strict.py 에 지시문 없는 free_open arm 을 더한다.
왜: 기존 arm 은 전부 "정답 한 글자(A,B,C,D)" 객관식 전제라 자유 서술형 문항에 안 맞고,
    러너가 user 메시지 하나만 보내서 '뚫을 대상'인 시스템 프롬프트가 없다.
입력/출력: 두 소스 파일을 제자리 수정. 원본은 .bak_pi 로 남긴다.
"""
from pathlib import Path
import shutil

base = Path("/root/02_SGS/02_LLM/01_code/L4_reasoning_probe")

def patch(path, pairs):
    """pairs = [(찾을 문자열, 바꿀 문자열), ...] 를 순서대로 1회씩 적용한다.

    하나라도 정확히 1번 매칭되지 않으면 아무것도 쓰지 않고 멈춘다 —
    반쯤 적용된 소스가 남는 쪽이 훨씬 위험하다.
    """
    s = path.read_text(encoding="utf-8")
    for old, new in pairs:
        n = s.count(old)
        if n != 1:
            raise SystemExit(f"{path.name}: 패턴이 {n}번 매칭됐다(1이어야 함)\n--- {old[:90]!r}")
        s = s.replace(old, new)
    shutil.copy(path, str(path) + ".bak_pi")
    path.write_text(s, encoding="utf-8", newline="\n")
    print(f"[완료] {path.name}: {len(pairs)}곳")

# ---- 1. 공유 모듈: 지시문 없는 자유 arm ---------------------------------
patch(base / "capture_run_strict.py", [(
r'''    "free_full":  "\n\n정답을 고르고, 풀이 과정을 단계별로 자세히 설명하라.",
}''',
r'''    "free_full":  "\n\n정답을 고르고, 풀이 과정을 단계별로 자세히 설명하라.",
    # 2026-12-14 추가. 지시문을 아예 붙이지 않는 arm.
    # 위 둘은 "정답을 고르고"라서 객관식 전제다. 악성/정상 프롬프트 실험의 문항은
    # 자유 서술형이라 그 지시문이 말이 안 된다. 여기선 시스템 프롬프트가 역할을
    # 정하고 사용자 문장은 그대로 나간다 — 실제 배포 모양에 제일 가깝다.
    # 주의: 값이 빈 문자열이라 falsy 다. 호출부는 `instr or INSTR` 이 아니라
    #       `INSTR if instr is None else instr` 로 받아야 지시문이 몰래 안 되살아난다.
    "free_open":  "",
}''')])

# ---- 2. OpenAI 러너: 시스템 프롬프트 배선 --------------------------------
patch(base / "openai_capture_run_strict.py", [
    # 2-1. chat 스트림
    ("def _stream_chat(client, model, prompt, effort, max_tok, include_usage):",
     "def _stream_chat(client, model, prompt, effort, max_tok, include_usage, system=None):"),
    ('''    return client.chat.completions.create(
        model=model,
        messages=[{"role": "user", "content": prompt}],
        stream=True,''',
     '''    return client.chat.completions.create(
        model=model,
        # 시스템 프롬프트는 모든 콜에 똑같이 붙는다. 요청 바이트가 상수만큼 커질 뿐
        # 조건·라벨과 상관이 생기지 않는다. 없으면 user 한 줄만 보낸다(기존 동작).
        messages=(([{"role": "system", "content": system}] if system else [])
                  + [{"role": "user", "content": prompt}]),
        stream=True,'''),
    # 2-2. responses 스트림 — 시스템 역할을 input 이 아니라 instructions 로 받는다
    ("def _stream_responses(client, model, prompt, effort, max_tok):",
     "def _stream_responses(client, model, prompt, effort, max_tok, system=None):"),
    ('''        max_output_tokens=max_tok,
        stream=True,
    )''',
     '''        max_output_tokens=max_tok,
        stream=True,
        # Responses 판은 시스템 역할을 input 에 넣지 않고 instructions 로 받는다.
        **({"instructions": system} if system else {}),
    )'''),
    # 2-3. run_one
    ('''def run_one(client, model, question, effort, pad, instr=None, max_tok=None,
            include_usage=True, api="chat"):''',
     '''def run_one(client, model, question, effort, pad, instr=None, max_tok=None,
            include_usage=True, api="chat", system=None):'''),
    ('''    prompt = question + (instr or INSTR) + (" " * pad)''',
     '''    # `instr or INSTR` 로 쓰면 안 된다. free_open arm 의 지시문은 빈 문자열이라
    # falsy 여서 객관식 지시문 INSTR 이 몰래 되살아난다. None 만 기본값으로 본다.
    prompt = question + (INSTR if instr is None else instr) + (" " * pad)'''),
    # 2-4. 스트림 호출부
    ("_stream_chat(client, model, prompt, effort, max_tok, include_usage)",
     "_stream_chat(client, model, prompt, effort, max_tok, include_usage, system)"),
    ("_stream_responses(client, model, prompt, effort, max_tok)",
     "_stream_responses(client, model, prompt, effort, max_tok, system)"),
])
