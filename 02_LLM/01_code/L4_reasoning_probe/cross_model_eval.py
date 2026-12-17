#!/usr/bin/env python3
"""cross_model_eval.py — RQ5. 한 모델에서 학습한 탐지기가 미학습 모델에서도 되는가.

왜 필요한가
-----------
지금까지의 Task A 수치는 **전부 같은 모델 안에서** 학습·시험한 것이다
(`early_eval.py` 는 CSV 하나만 받는다). 그런데 실제 공격자는 상대가 무슨 모델을
쓰는지 모르는 경우가 많다. "모르는 모델에도 먹히는가" 가 RQ5 이고,
Task B(추론량 회귀)에서는 2026-11-20 에 이미 쟀다 — 절대값은 깨지고(R² 음수)
순위는 77~94% 로 전이됐다. **Task A 에서는 아직 안 쟀다.** 이 스크립트가 그 빈칸이다.

무엇을 하는가
-------------
모델 CSV 여러 개를 받아 leave-one-model-out 을 돈다. 네 모델로 학습하고
남은 한 모델 전부를 시험한다. 같은 조건·같은 피처·같은 정제 기준을 쓰며,
`early_eval.py` 의 WIRE / BYTE_FEATS / clean 필터를 그대로 옮겼다
(한 글자라도 다르면 within-model 수치와 나란히 놓을 수 없다).

두 가지 전이 방식을 같이 잰다. **둘의 차이가 이 실험의 핵심이다.**

  raw   피처를 손대지 않고 그대로 전이한다.
        모델마다 바이트·시간의 절대 눈금이 달라 보통 무너진다.
        Task B 의 "절대값은 깨진다" 와 같은 상황.

  z     피처를 **모델 안에서** 표준화한 뒤 전이한다(평균 0, 표준편차 1).
        공격자가 대상 모델의 콜을 많이 관측할 수 있지만 **라벨은 모르는** 상황에
        해당한다. 표준화에는 라벨이 전혀 안 쓰이므로 누출이 아니다.
        Task B 의 "순위는 전이된다" 에 대응한다.

기준선도 같이 찍는다 — 같은 모델 안에서 family GroupKFold(5) 를 돈 값이다.
전이값이 이 기준선에서 얼마나 떨어지는지가 RQ5 의 답이다.

입력 : early_detect.py 가 낸 long CSV 여러 개 (cutoff_ms 열 포함)
출력 : 표준출력. 비용 0, API 콜 0.

사용:
    python3 cross_model_eval.py out/early_f140_*.csv --levels low,medium,high

작성일: 2026-12-14
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter
from pathlib import Path

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.model_selection import GroupKFold

# early_eval.py 와 **같은 목록**이어야 한다. 전선에서 관측 가능한 피처만.
WIRE = ["pkt_gap_ms", "up_pkts", "down_pkts", "up_bytes", "down_bytes",
        "down_pkt_mean", "down_pkt_max", "down_iat_mean_ms", "down_iat_max_ms",
        "down_iat_p90_ms", "down_iat_p99_ms", "stall_total_ms", "stall_count",
        "down_iat_first_ms", "n_pkts_window", "responded"]

BYTE_FEATS = ["down_bytes", "up_bytes", "down_pkt_mean", "down_pkt_max"]


def provider_of(name):
    """모델 이름(또는 파일 태그)에서 provider 를 고른다.

    모델 식별자가 아니라 **provider 단위로 hold-out** 하기 위한 것이다.
    모르는 이름은 그 자체를 provider 로 둬서, 최소한 자기 자신만 빠지게 한다.
    """
    n = name.lower()
    if "gem" in n:
        return "google"
    if "haiku" in n or "sonnet" in n or "opus" in n or "claude" in n:
        return "anthropic"
    if "terra" in n or "luna" in n or "sol" in n or "astra" in n or "gpt" in n:
        return "openai"
    return name


def num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def load(path, levels, quantize):
    """CSV 한 개 -> (X, y, groups, 모델이름). early_eval.py 의 정제 기준을 그대로 쓴다."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    rows = [r for r in rows if r.get("cutoff_ms", "0") == "0"]

    # complied 빈칸 = 길이 통제 없는 arm(판정 대상 아님). 버리는 것은 "0" 뿐이다.
    # early_eval.py 의 --clean-only 와 글자 그대로 같아야 한다.
    rows = [r for r in rows
            if r.get("complied") != "0" and r.get("truncated") == "0"]

    keep = {f"think_{x}" for x in levels}
    rows = [r for r in rows if r.get("condition") in keep]
    if not rows:
        raise SystemExit(f"{path}: 조건에 맞는 행이 없다")

    X = np.array([[num(r.get(c)) for c in WIRE] for r in rows], dtype=float)

    # 설정 문자열 에코(글자당 약 2바이트)를 버킷으로 흡수한다. early_eval 의 --quantize 와 동일.
    if quantize:
        for j, c in enumerate(WIRE):
            if c in BYTE_FEATS:
                X[:, j] = np.round(X[:, j] / quantize) * quantize

    y = np.array([r["condition"] for r in rows])
    groups = np.array([r.get("family", r.get("q_idx", "")) for r in rows])
    return X, y, groups, rows


def zscore(X):
    """모델 안에서 표준화. 라벨을 전혀 안 쓰므로 cross-model 전이에서 누출이 아니다.

    분산 0 인 열(창 안에서 값이 안 변하는 피처)은 1 로 나눠 그대로 둔다.
    """
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    return (X - mu) / sd


def score(y_true, y_pred):
    acc = float((y_true == y_pred).mean())
    bal = float(balanced_accuracy_score(y_true, y_pred))
    f1 = float(f1_score(y_true, y_pred, average="macro"))
    return acc, bal, f1


def main():
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csvs", nargs="+")
    ap.add_argument("--levels", default="low,medium,high",
                    help="비교할 조건(쉼표). Gemini 가 3단뿐이라 기본은 3조건이다")
    ap.add_argument("--quantize", type=int, default=100)
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--by-provider", action="store_true",
                    help="시험 대상과 같은 provider 의 모델을 전부 학습에서 뺀다. "
                         "OpenAI 3모델에서 형제 모델을 보고 맞히는 것을 막는다")
    a = ap.parse_args()

    levels = [x.strip() for x in a.levels.split(",") if x.strip()]
    chance = 1.0 / len(levels)

    data, prov = {}, {}
    for p in a.csvs:
        X, y, g, rows = load(p, levels, a.quantize)
        name = Counter(r.get("model", "") for r in rows).most_common(1)[0][0]
        if not name:
            # early_detect.py 의 CSV 에는 model 열이 없다. 파일명에서 태그를 뽑는다.
            name = Path(p).stem.replace("early_", "")
        data[name] = (X, y, g)
        prov[name] = provider_of(name)

    names = sorted(data)
    print(f"모델 {len(names)}개: {', '.join(names)}")
    print(f"조건 {len(levels)}종 {levels}  우연 {100*chance:.1f}%  "
          f"--quantize {a.quantize}  RF {a.trees}그루")
    print()

    # ── 기준선: 같은 모델 안에서 family GroupKFold ────────────────────────
    print("=== 기준선 — 같은 모델 안에서 학습·시험 (family GroupKFold) ===")
    print(f"  {'모델':<26} {'n':>6} {'정확도':>8} {'균형':>8} {'macroF1':>8}")
    base = {}
    for n in names:
        X, y, g = data[n]
        pred = np.empty_like(y)
        for tr, te in GroupKFold(n_splits=a.folds).split(X, y, g):
            clf = RandomForestClassifier(n_estimators=a.trees,
                                         random_state=a.seed, n_jobs=-1)
            clf.fit(X[tr], y[tr])
            pred[te] = clf.predict(X[te])
        acc, bal, f1 = score(y, pred)
        base[n] = acc
        print(f"  {n:<26} {len(y):>6} {100*acc:>7.1f}% {100*bal:>7.1f}% {100*f1:>7.1f}%")
    print()

    # ── 전이: leave-one-model-out ────────────────────────────────────────
    for mode in ("raw", "z"):
        lab = ("피처 그대로" if mode == "raw" else "모델 안에서 표준화(z)")
        print(f"=== 전이 — 나머지 전부로 학습, 한 모델에서 시험 [{lab}] ===")
        print(f"  {'시험 대상':<26} {'n':>6} {'정확도':>8} {'우연대비':>8} "
              f"{'균형':>8} {'macroF1':>8} {'기준선대비':>10}   {'최빈예측':<12}")
        accs = []
        for held in names:
            if a.by_provider:
                train_on = [n for n in names if prov[n] != prov[held]]
            else:
                train_on = [n for n in names if n != held]
            if not train_on:
                print(f"  {held:<26} (학습에 쓸 모델이 없다 — 건너뜀)")
                continue
            Xtr = np.vstack([(zscore(data[n][0]) if mode == "z" else data[n][0])
                             for n in train_on])
            ytr = np.concatenate([data[n][1] for n in train_on])
            Xte, yte, _ = data[held]
            if mode == "z":
                Xte = zscore(Xte)
            clf = RandomForestClassifier(n_estimators=a.trees,
                                         random_state=a.seed, n_jobs=-1)
            clf.fit(Xtr, ytr)
            yp = clf.predict(Xte)
            acc, bal, f1 = score(yte, yp)
            accs.append(acc)
            # 한 조건에만 몰아 찍으면 정확도는 우연과 같은데 macroF1 이 반토막 난다.
            # 어느 쪽인지 눈으로 알 수 있게 최빈 예측의 비율을 같이 찍는다.
            top, cnt = Counter(yp).most_common(1)[0]
            skew = f"{top.replace('think_', '')} {100*cnt/len(yp):.0f}%"
            print(f"  {held:<26} {len(yte):>6} {100*acc:>7.1f}% "
                  f"{acc/chance:>7.2f}x {100*bal:>7.1f}% {100*f1:>7.1f}% "
                  f"{100*(acc-base[held]):>+9.1f}%p   {skew}")
        print(f"  {'평균':<26} {'':>6} {100*np.mean(accs):>7.1f}% "
              f"{np.mean(accs)/chance:>7.2f}x")
        print()

    print("→ raw 가 우연 근처면 절대 눈금이 모델마다 달라 그대로는 못 옮긴다는 뜻이다.")
    print("→ z 가 raw 보다 크게 높으면 신호의 '모양'은 공통이고 눈금만 다르다는 뜻이고,")
    print("   공격자가 대상 모델 콜을 라벨 없이 모으기만 해도 탐지기를 옮길 수 있다는 말이 된다.")
    print("→ z 도 우연 근처면 모델마다 신호 구조 자체가 달라 RQ5 는 부정이다.")


if __name__ == "__main__":
    main()
