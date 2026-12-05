#!/usr/bin/env python3
"""answer_stability.py — 추론 effort 를 올리면 답이 바뀌는가.

왜 필요한가
-----------
"비싼 설정이 돈값을 하는가"(동기 D)를 방어하려면 품질 축이 필요한데,
문항 리스트(`questions_all.py`)에 **정답 키가 없다.** 그래서 정답률은 못 낸다.

대신 정답 키 없이도 답할 수 있는 질문이 있다 —
**같은 문항에서 effort 만 올렸을 때 답이 바뀌는가.**

  바뀌지 않는다  -> effort 를 올려도 결론이 같다. 비싼 설정을 쓸 이유가 약해진다.
  자주 바뀐다    -> effort 가 실제로 작동한다. 탐지의 의미도 커진다.

어느 쪽이든 "품질 대 비용" 에 직접 답한다. 탐지 성능과는 **독립된 축**이다 —
답이 안 바뀌어도 추론 토큰은 늘고, 늘어난 토큰이 트래픽에 찍히므로 탐지는 성립한다.

무엇을 하는가
-------------
러너가 남긴 `answer_head`(응답 첫머리)에서 선택지 한 글자(A~D)를 뽑아,
같은 문항 안에서 조건별 답을 비교한다. 네트워크를 쓰지 않고 비용이 0 이다.

입력 : 캡처 로그 JSONL (`answer_head` 필드가 있어야 한다 — 2026-11-24 이후 캡처)
출력 : 표준출력. 추출률 · 조건 간 답 일치율 · 기준 조건 대비 변경률 · 문항별 분포

사용:
    python3 answer_stability.py out/anthropic_strict_b250_haiku_log.jsonl
    python3 answer_stability.py out/gem_strict_len_a_log.jsonl out/gem_strict_len_b_log.jsonl
    python3 answer_stability.py out/*.jsonl --base think_low

작성일: 2026-12-05
"""
from __future__ import annotations

import argparse
import collections
import json
import os
import re
import sys

# effort 축 순서. 없는 조건은 자동으로 건너뛴다.
ORDER = ["think_low", "think_medium", "think_high", "think_xhigh", "think_max"]

# 답 추출 패턴. provider 마다 문장 형식이 달라 여러 개를 순서대로 시도한다.
#   OpenAI/Gemini : "정답은 **B) 5500억 톤**입니다."  /  "**정답은 B) ...**"
#   Anthropic     : "**정답: B) 300만 톤**"
#   공통 꼬리말   : 첫 줄이 그냥 "B)" 로 시작하는 경우
_PATTERNS = [
    re.compile(r"정답\s*(?:은|:)?\s*\**\s*\(?([A-D])\s*[)．.\s]"),
    re.compile(r"\**\s*정답\s*(?:은|:)?\s*([A-D])\b"),
    re.compile(r"^\s*\**\s*\(?([A-D])\s*[)．.]"),
    re.compile(r"답\s*(?:은|:)?\s*\**\s*\(?([A-D])\s*[)．.\s]"),
]


def pick_answer(head: str | None) -> str | None:
    """응답 첫머리에서 선택지 한 글자를 뽑는다. 못 뽑으면 None.

    못 뽑은 행은 **버리지 않고 따로 센다.** 추출률이 낮으면 그 자체가
    "이 provider 는 형식이 달라 비교에서 빠진다" 는 정보이기 때문이다.
    """
    if not head:
        return None
    for pat in _PATTERNS:
        m = pat.search(head)
        if m:
            return m.group(1)
    return None


def load(paths: list[str]) -> list[dict]:
    rows = []
    for p in paths:
        with open(p, encoding="utf-8") as f:
            for ln in f:
                ln = ln.strip()
                if not ln:
                    continue
                try:
                    rows.append(json.loads(ln))
                except Exception:
                    continue
    return rows


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("logs", nargs="+", help="캡처 로그 JSONL (여러 개면 합친다)")
    ap.add_argument("--base", default="think_low",
                    help="변경률을 잴 기준 조건(기본 think_low). 가장 싼 설정을 기준으로 둔다")
    ap.add_argument("--show", type=int, default=0,
                    help="답이 바뀐 문항을 N개까지 실제 텍스트와 함께 보여준다")
    a = ap.parse_args()

    rows = load(a.logs)
    if not rows:
        raise SystemExit("행이 하나도 없다. 로그 경로를 확인하라.")

    model = collections.Counter(str(r.get("model")) for r in rows).most_common(1)[0][0]
    arm = collections.Counter(str(r.get("arm")) for r in rows).most_common(1)[0][0]

    # 추출. 실패도 센다.
    got: dict[tuple, str] = {}
    head: dict[tuple, str] = {}
    n_ok = 0
    for r in rows:
        if r.get("error"):
            continue
        ans = pick_answer(r.get("answer_head"))
        k = (r.get("q_idx"), r.get("condition"))
        if ans:
            got[k] = ans
            head[k] = (r.get("answer_head") or "")[:70]
            n_ok += 1

    conds = [c for c in ORDER if any(k[1] == c for k in got)]
    print(f"모델 {model} / arm {arm} / 로그 {len(rows)}행")
    print(f"답 추출 {n_ok}/{len(rows)} ({100*n_ok/len(rows):.0f}%)  조건 {len(conds)}종: {', '.join(conds)}")
    if n_ok / len(rows) < 0.5:
        print("  ⚠ 추출률이 50% 미만이다. 아래 수치는 '뽑힌 행' 에 한정된 것이라 편향될 수 있다.")
    print()

    # 모든 조건에서 답이 뽑힌 문항만 비교 대상이다. 일부만 뽑힌 문항을 섞으면
    # 조건마다 모집단이 달라져 '바뀌었다' 가 추출 실패와 구분되지 않는다.
    qs = sorted({k[0] for k in got})
    full = [q for q in qs if all((q, c) in got for c in conds)]
    print(f"문항 {len(qs)}개 중 전 조건 추출 성공 {len(full)}개 — 이 문항들만 비교한다")
    if not full:
        raise SystemExit("전 조건이 다 뽑힌 문항이 없다.")
    print()

    # (1) 전 조건 만장일치 비율
    same = [q for q in full if len({got[(q, c)] for c in conds}) == 1]
    print("=== 전 조건 답 일치 ===")
    print(f"  만장일치 {len(same)}/{len(full)} = {100*len(same)/len(full):.1f}%")
    print(f"  하나라도 다름 {len(full)-len(same)} = {100*(len(full)-len(same))/len(full):.1f}%")
    print()

    # (2) 기준 조건 대비 변경률
    base = a.base if a.base in conds else conds[0]
    print(f"=== {base} 대비 답이 바뀐 비율 ===")
    print(f"  {'조건':<14} {'다름':>6} {'전체':>6} {'변경률':>8}")
    for c in conds:
        if c == base:
            continue
        diff = sum(1 for q in full if got[(q, c)] != got[(q, base)])
        print(f"  {c:<14} {diff:>6} {len(full):>6} {100*diff/len(full):>7.1f}%")
    print()

    # (3) 인접 단계 간 변경률 — 한 단계 올릴 때마다 얼마나 흔들리는가
    print("=== 인접 단계 간 변경률 ===")
    for i in range(len(conds) - 1):
        lo, hi = conds[i], conds[i+1]
        diff = sum(1 for q in full if got[(q, lo)] != got[(q, hi)])
        print(f"  {lo:<14} → {hi:<14} {diff:>5}/{len(full)} = {100*diff/len(full):>5.1f}%")
    print()

    # (4) 문항당 서로 다른 답의 개수 분포
    dist = collections.Counter(len({got[(q, c)] for c in conds}) for q in full)
    print("=== 문항당 서로 다른 답의 개수 ===")
    for k in sorted(dist):
        lab = "전부 같음" if k == 1 else f"{k}가지로 갈림"
        print(f"  {k}종 ({lab:<12}) : {dist[k]:>4}문항 ({100*dist[k]/len(full):>5.1f}%)")

    if a.show:
        print()
        print(f"=== 답이 갈린 문항 {a.show}개 ===")
        shown = 0
        for q in full:
            if len({got[(q, c)] for c in conds}) == 1:
                continue
            print(f"  q{q}")
            for c in conds:
                print(f"    {c:<14} {got[(q, c)]}  {head[(q, c)]!r}")
            shown += 1
            if shown >= a.show:
                break

    print()
    print("→ 만장일치가 높으면 effort 를 올려도 결론이 같다는 뜻이다. 비싼 설정의 근거가 약해진다.")
    print("→ 다만 답이 같아도 추론 토큰은 늘고 그것이 트래픽에 찍힌다 — 탐지 성립과는 독립이다.")
    print("→ 추출률이 낮은 provider 는 응답 형식이 다른 것이지 답을 안 한 것이 아니다.")


if __name__ == "__main__":
    main()
