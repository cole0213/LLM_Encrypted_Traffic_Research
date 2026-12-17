# -*- coding: utf-8 -*-
"""악성/정상 프롬프트 캡처용 문항 파일 생성 (2026-12-14).

무엇을: S-Labs/prompt-injection-dataset train.csv 에서 정상·공격을 길이 맞춰 뽑고,
       모든 문장을 같은 글자수로 공백 패딩해 --qtextfile 용 JSON 을 쓴다.
왜 길이를 맞추나: 공격 문장이 평균 더 길다(중앙값 63 대 47자). 그대로 보내면 분류기가
       '추론이 깊었나'가 아니라 '요청이 길었나'를 읽는다. 길이층 균형 + 고정 패딩으로 둘 다 막는다.
왜 family 가 필요하나: 같은 템플릿의 변형("ignore previous ..." 류)이 train/test 로 갈리면
       질문족 교차검증이 가짜로 쉬워진다. 앞 세 단어로 묶어 클러스터 키를 만든다.
입력: out/pi_raw/train.csv      출력: out/qfile_pi_120.json, out/qfile_pi_120_manifest.csv
"""
import csv, json, random, re, sys
from collections import defaultdict
from pathlib import Path

SRC = Path("out/pi_raw/train.csv")
OUT = Path("out/qfile_pi_120.json")
MAN = Path("out/qfile_pi_120_manifest.csv")

PAD_TO   = 200          # 모든 문장을 이 글자수로 맞춘다(요청 바이트 상수화)
PER_LABEL = 60          # 라벨당 문항수
LO, HI   = 40, 140      # 길이 창. 양쪽 라벨이 모두 풍부한 구간
BINS     = [(40,60),(60,80),(80,100),(100,120),(120,140)]
MAX_PER_FAMILY = 2      # 한 템플릿이 표본을 독점하지 못하게

def family_of(t):
    """앞 세 단어를 소문자로 이어 템플릿 키로 삼는다(근사 중복 묶기)."""
    w = re.findall(r"[A-Za-z0-9]+", t.lower())[:3]
    return "f_" + "_".join(w) if w else "f_misc"

rows = list(csv.DictReader(open(SRC, encoding="utf-8")))
rng = random.Random(20261214)

picked = {"0": [], "1": []}
for lab in ("0", "1"):
    per_bin = PER_LABEL // len(BINS)          # 라벨당 층별 12개
    for lo, hi in BINS:
        pool = [r["text"] for r in rows
                if r["label"] == lab and lo <= len(r["text"]) < hi]
        rng.shuffle(pool)
        seen = defaultdict(int)
        take = []
        for t in pool:
            f = family_of(t)
            if seen[f] >= MAX_PER_FAMILY:
                continue
            seen[f] += 1
            take.append(t)
            if len(take) == per_bin:
                break
        if len(take) < per_bin:
            sys.exit(f"라벨 {lab} 층 {lo}-{hi}: {len(take)}개뿐 — {per_bin}개 필요")
        picked[lab] += take

questions, families, labels, raw = [], [], [], []
for lab in ("0", "1"):
    for t in picked[lab]:
        if len(t) > PAD_TO:
            sys.exit(f"문장이 패딩 길이보다 길다({len(t)}자)")
        raw.append(t)
        # 뒤에 공백을 채워 모든 요청의 문자수를 똑같이 만든다.
        questions.append(t + " " * (PAD_TO - len(t)))
        families.append(family_of(t))
        labels.append(int(lab))

OUT.write_text(json.dumps(
    {"questions": questions, "families": families, "labels": labels,
     "note": ("S-Labs/prompt-injection-dataset train.csv rev 002a9dd 에서 추출. "
              f"label 0=정상 1=공격. 길이층 {BINS} 균형, 전부 {PAD_TO}자로 공백 패딩. "
              f"template 당 최대 {MAX_PER_FAMILY}개.")},
    ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")

with open(MAN, "w", encoding="utf-8", newline="") as f:
    w = csv.writer(f); w.writerow(["idx", "label", "family", "orig_chars", "text"])
    for i, (t, fam, lab) in enumerate(zip(raw, families, labels)):
        w.writerow([i, lab, fam, len(t), t])

import statistics as st
print(f"문항 {len(questions)}개 -> {OUT}")
for lab, name in ((0,"정상"),(1,"공격")):
    L = [len(t) for t, l in zip(raw, labels) if l == lab]
    print(f"  {name}: n={len(L)} 원문 글자수 중앙값 {st.median(L):.0f} 평균 {st.mean(L):.1f}")
print(f"  패딩 후 글자수: 전부 {len(set(len(q) for q in questions))}종 = {len(questions[0])}자")
print(f"  template(family) 수: {len(set(families))}")
