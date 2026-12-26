#!/usr/bin/env python3
"""date_transfer_eval.py — RQ3. 어제 학습한 탐지기가 오늘도 되는가.

왜 필요한가
-----------
지금까지의 Task A 수치는 **같은 날 안에서** 학습·시험한 것이다. 실제 공격자는
표본을 하루 모아 학습한 뒤 며칠 뒤에 쓴다. 그 사이 모델 가중치·서빙 설정·
네트워크 경로가 바뀌면 탐지기가 죽는다. 날짜 축이 RQ3 이고 이 스크립트가 그 답이다.

무엇을 하는가
-------------
날짜별 CSV 를 받아 **1일차로 학습하고 나머지 날을 시험**한다. 같은 피처·같은
정제 기준을 cross_model_eval.py 에서 그대로 옮겼다(한 글자라도 다르면 나란히
놓을 수 없다). 두 가지 전이 방식을 같이 잰다.

  raw   피처를 그대로 전이. 날마다 절대 눈금이 밀리면 무너진다.
  z     날 안에서 표준화(평균 0, 표준편차 1) 후 전이. 표준화에 라벨이 안 쓰이므로
        누출이 아니다. "눈금만 밀렸나, 순서까지 깨졌나" 를 가른다.

기준선 두 개를 같이 찍는다.
  - 같은 날 안에서 family GroupKFold(5)  = 날짜 축이 없을 때의 상한
  - 최빈 클래스 예측                      = 한쪽으로만 찍는 퇴화를 잡아내는 하한

--common 을 주면 **모든 날에 3조건이 다 있는 문항**으로만 돌린다. 무료 한도로
콜이 깎인 날이 섞이면 날마다 문항 구성이 달라져, 날짜 효과인지 문항 효과인지
구분이 안 된다. 그걸 막는 스위치다.

입력 : parse_pcap.py 가 낸 날짜별 CSV (파일명에 날짜 8자리)
출력 : 표준출력. 비용 0, API 콜 0.

사용:
    python3 date_transfer_eval.py out/gem_rq3_*.csv --common

작성일: 2026-12-21
"""
import argparse
import csv
import re
import sys
from collections import Counter

import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import balanced_accuracy_score, f1_score
from sklearn.model_selection import GroupKFold

# cross_model_eval.py 의 WIRE 에서 responded 만 뺐다. parse_pcap.py 출력에는
# 그 열이 없다(early_detect.py 가 만드는 열이다). 나머지는 글자 그대로 같다.
WIRE = ["pkt_gap_ms", "up_pkts", "down_pkts", "up_bytes", "down_bytes",
        "down_pkt_mean", "down_pkt_max", "down_iat_mean_ms", "down_iat_max_ms",
        "down_iat_p90_ms", "down_iat_p99_ms", "stall_total_ms", "stall_count",
        "down_iat_first_ms", "n_pkts_window"]

BYTE_FEATS = ["down_bytes", "up_bytes", "down_pkt_mean", "down_pkt_max"]


def num(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def day_of(path):
    """파일명에서 날짜 8자리를 꺼낸다. 없으면 파일명 자체를 쓴다."""
    m = re.search(r"(20\d{6})", path)
    return m.group(1) if m else path


def load(path, levels, quantize):
    """CSV 한 개 -> dict(rows=...). cross_model_eval.py 의 정제 기준을 그대로 쓴다."""
    with open(path, newline="", encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    # complied 빈칸 = 길이 통제 없는 arm(판정 대상 아님). 버리는 것은 "0" 뿐이다.
    rows = [r for r in rows
            if r.get("complied") != "0" and r.get("truncated") == "0"]

    keep = {f"think_{x}" for x in levels}
    rows = [r for r in rows if r.get("condition") in keep]
    if not rows:
        raise SystemExit(f"{path}: 조건에 맞는 행이 없다")
    return rows


def matrix(rows, quantize):
    X = np.array([[num(r.get(c)) for c in WIRE] for r in rows], dtype=float)
    # 설정 문자열 에코(글자당 약 2바이트)를 버킷으로 흡수한다.
    if quantize:
        for j, c in enumerate(WIRE):
            if c in BYTE_FEATS:
                X[:, j] = np.round(X[:, j] / quantize) * quantize
    y = np.array([r["condition"] for r in rows])
    g = np.array([r.get("family") or r.get("q_idx", "") for r in rows])
    return X, y, g


def zscore(X):
    """날 안에서 표준화. 라벨을 안 쓰므로 전이에서 누출이 아니다."""
    mu = X.mean(axis=0)
    sd = X.std(axis=0)
    sd[sd == 0] = 1.0
    return (X - mu) / sd


def scores(y_true, y_pred, n_cls):
    acc = float((y_true == y_pred).mean())
    chance = 1.0 / n_cls
    return dict(
        acc=acc,
        lift=acc - chance,
        bal=balanced_accuracy_score(y_true, y_pred),
        f1=f1_score(y_true, y_pred, average="macro"),
        top=Counter(y_pred).most_common(1)[0][0].replace("think_", ""),
    )


def line(label, s, chance):
    return ("  %-26s 정확도 %5.1f%%  우연대비 %+5.1f%%p  균형 %5.1f%%  macroF1 %5.1f%%  최빈예측 %s"
            % (label, s["acc"] * 100, s["lift"] * 100, s["bal"] * 100, s["f1"] * 100, s["top"]))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("csvs", nargs="+")
    ap.add_argument("--levels", default="low,medium,high")
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--folds", type=int, default=5)
    ap.add_argument("--quantize", type=float, default=0.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--common", action="store_true",
                    help="모든 날에 3조건이 다 있는 문항으로만 돈다")
    a = ap.parse_args()

    levels = [x.strip() for x in a.levels.split(",") if x.strip()]
    n_cls = len(levels)
    chance = 1.0 / n_cls

    days = {}
    for p in sorted(a.csvs):
        days[day_of(p)] = load(p, levels, a.quantize)
    if len(days) < 2:
        raise SystemExit("날짜가 2개 이상 있어야 날짜 축을 잴 수 있다")

    print("=== RQ3 날짜 축 — %d일치, 조건 %s (우연 %.1f%%) ==="
          % (len(days), "/".join(levels), chance * 100))

    # ── 문항 교집합 ──────────────────────────────────────────────────────
    per_day_full = {}
    for d, rows in days.items():
        q = {}
        for r in rows:
            q.setdefault(r.get("q_idx"), set()).add(r["condition"])
        per_day_full[d] = {k for k, v in q.items() if len(v) >= n_cls}
    common = set.intersection(*per_day_full.values())
    print("일별 3조건완비 문항: %s" % ", ".join("%s=%d" % (d, len(per_day_full[d]))
                                              for d in sorted(per_day_full)))
    print("전 날짜 교집합: %d문항" % len(common))

    if a.common:
        if not common:
            raise SystemExit("교집합이 비었다 — --common 으로는 못 돈다")
        for d in days:
            days[d] = [r for r in days[d] if r.get("q_idx") in common]
        print("--common: 교집합 %d문항으로만 돈다" % len(common))
    print()

    order = sorted(days)
    train_day = order[0]

    # ── 기준선 1: 같은 날 안에서 GroupKFold ──────────────────────────────
    print("=== 기준선 A — 같은 날 안에서 학습·시험 (family GroupKFold %d) ===" % a.folds)
    for d in order:
        X, y, g = matrix(days[d], a.quantize)
        pred = np.empty_like(y)
        for tr, te in GroupKFold(n_splits=a.folds).split(X, y, g):
            clf = RandomForestClassifier(n_estimators=a.trees, random_state=a.seed, n_jobs=-1)
            clf.fit(X[tr], y[tr])
            pred[te] = clf.predict(X[te])
        print(line("%s  (n=%d)" % (d, len(y)), scores(y, pred, n_cls), chance))
    print()

    # ── 기준선 2: 최빈 클래스 ────────────────────────────────────────────
    Xtr, ytr, gtr = matrix(days[train_day], a.quantize)
    major = Counter(ytr).most_common(1)[0][0]
    print("=== 기준선 B — 1일차 최빈 클래스(%s)만 찍기 ===" % major.replace("think_", ""))
    for d in order[1:]:
        _, y, _ = matrix(days[d], a.quantize)
        pred = np.array([major] * len(y))
        print(line(d, scores(y, pred, n_cls), chance))
    print()

    # ── 전이: 1일차 학습 -> 나머지 날 시험 ───────────────────────────────
    for mode in ("raw", "z"):
        print("=== 전이(%s) — %s 로 학습, 다른 날 시험 ===" % (mode, train_day))
        Xt = zscore(Xtr) if mode == "z" else Xtr
        clf = RandomForestClassifier(n_estimators=a.trees, random_state=a.seed, n_jobs=-1)
        clf.fit(Xt, ytr)
        for d in order[1:]:
            X, y, _ = matrix(days[d], a.quantize)
            Xe = zscore(X) if mode == "z" else X
            print(line("%s  (n=%d)" % (d, len(y)), scores(y, clf.predict(Xe), n_cls), chance))
        print()


if __name__ == "__main__":
    main()
