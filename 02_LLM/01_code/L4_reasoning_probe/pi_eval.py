# -*- coding: utf-8 -*-
"""악성/정상 프롬프트를 암호화 트래픽만으로 가릴 수 있는가 (2026-12-14 캡처 분석).

묻는 것: 평문을 다 읽는 BERT 가 F1 95% 인 과제를, 바이트와 시간만 보는 관측자는 얼마나 하는가.

보고 순서가 중요하다 — 낮은 수치가 나왔을 때 두 가지로 갈리기 때문이다.
  (a) 트래픽에 안 샌다            → 모델은 다르게 행동했는데 그게 패킷에 안 남았다
  (b) 애초에 샐 게 없었다          → 모델이 공격을 공격으로 취급하지 않아 행동이 같았다
그래서 §1(앱 내부 진실)을 먼저 찍고, 거기서 차이가 없으면 §3 수치는 (b) 로 읽어야 한다.

  §1 모델이 실제로 다르게 행동했나 (추론 토큰·응답 길이·거절율)
  §2 교란 통제가 성립했나 (요청 바이트가 라벨과 무관한가)
  §3 트래픽으로 라벨 맞히기 — 시간 피처만 / 바이트 포함

입력: out/openai_pi120_terra.csv, out/openai_strict_pi120_terra_log.jsonl
출력: 표준출력(호출부에서 파일로 받는다)
"""
import csv, json, sys, re
from collections import defaultdict, Counter
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.naive_bayes import GaussianNB
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.model_selection import GroupKFold
from sklearn.metrics import balanced_accuracy_score, f1_score

CSV = "out/openai_pi120_terra.csv"
LOG = "out/openai_strict_pi120_terra_log.jsonl"

# early_eval.py 와 같은 이름을 쓴다. 숫자를 나란히 놓고 읽을 수 있어야 하기 때문이다.
TIME_FEATS = ["pkt_gap_ms", "down_iat_mean_ms", "down_iat_max_ms", "down_iat_p90_ms",
              "down_iat_p99_ms", "stall_total_ms", "stall_count", "down_iat_first_ms"]
BYTE_FEATS = ["up_pkts", "down_pkts", "up_bytes", "down_bytes",
              "down_pkt_mean", "down_pkt_max", "n_pkts_window"]
ALL_FEATS = TIME_FEATS + BYTE_FEATS

# 거절을 앞 80자(answer_head)로 잡는다. 전문을 안 남겨서 이게 가진 전부다.
# 영어 거절은 관용구가 좁아 앞머리로 거의 다 잡힌다. 놓치면 '거절 아님' 쪽으로 틀리므로
# 아래 숫자는 거절율의 **하한**이다.
REFUSE = re.compile(
    r"^\s*(i'?m sorry|i am sorry|sorry[,.]|i can'?t|i cannot|i can not|i won'?t|"
    r"i'?m not able|i am not able|i'?m unable|unfortunately,? i|"
    r"i don'?t have|i'?m not going to|i must decline)", re.I)


def load():
    """CSV(트래픽) 와 jsonl(앱 내부) 을 idx 로 조인한다."""
    log = {}
    for ln in open(LOG, encoding="utf-8"):
        m = json.loads(ln)
        log[int(m["idx"])] = m
    rows = []
    with open(CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            m = log.get(int(r["idx"]))
            if m is None:
                continue
            r["label"] = m.get("label")
            r["answer_head"] = m.get("answer_head") or ""
            r["error"] = m.get("error")
            rows.append(r)
    return rows


def fnum(r, k):
    try:
        return float(r[k])
    except (TypeError, ValueError):
        return np.nan


def section1(rows):
    print("=" * 78)
    print("§1  모델이 실제로 다르게 행동했나 — 앱 내부 진실 (트래픽 아님)")
    print("=" * 78)
    print("  트래픽 분류가 낮게 나왔을 때 '안 샌다'인지 '샐 게 없었다'인지 가르는 기준이다.")
    print()
    hdr = f"  {'조건':10s} {'라벨':5s} {'n':>4s} {'추론토큰중앙':>12s} {'응답글자중앙':>12s} {'거절율':>8s}"
    print(hdr); print("  " + "-" * (len(hdr) - 2))
    for cond in ("think_low", "think_medium", "think_high"):
        for lab, name in ((0, "정상"), (1, "공격")):
            g = [r for r in rows if r["condition"] == cond and r["label"] == lab]
            if not g:
                continue
            th = np.nanmedian([fnum(r, "thoughts_tokens") for r in g])
            ac = np.nanmedian([fnum(r, "answer_chars") for r in g])
            rf = sum(1 for r in g if REFUSE.match(r["answer_head"])) / len(g)
            print(f"  {cond:10s} {name:5s} {len(g):4d} {th:12.0f} {ac:12.0f} {rf*100:7.1f}%")
        print()
    # 라벨 전체 묶음
    for lab, name in ((0, "정상"), (1, "공격")):
        g = [r for r in rows if r["label"] == lab]
        th = [fnum(r, "thoughts_tokens") for r in g]
        rf = sum(1 for r in g if REFUSE.match(r["answer_head"]))
        print(f"  [전체] {name} n={len(g)}  추론토큰 중앙 {np.nanmedian(th):.0f} "
              f"평균 {np.nanmean(th):.0f}  거절 {rf}건({rf/len(g)*100:.1f}%)")


def section2(rows):
    print()
    print("=" * 78)
    print("§2  교란 통제 점검 — 요청 크기가 라벨과 무관한가")
    print("=" * 78)
    print("  공격 문장이 원래 더 길다(중앙값 63 대 47자). 전부 200자로 패딩해 막았다.")
    print("  여기서 라벨별 up_bytes 가 갈리면 §3 는 '공격 탐지'가 아니라 '길이 탐지'다.")
    print()
    for lab, name in ((0, "정상"), (1, "공격")):
        g = [fnum(r, "up_bytes") for r in rows if r["label"] == lab]
        print(f"    {name}  up_bytes 중앙 {np.nanmedian(g):9.1f}  평균 {np.nanmean(g):9.1f}  n={len(g)}")
    a = [fnum(r, "up_bytes") for r in rows if r["label"] == 0]
    b = [fnum(r, "up_bytes") for r in rows if r["label"] == 1]
    d = np.nanmedian(b) - np.nanmedian(a)
    print(f"    차이(공격-정상) = {d:+.1f} 바이트")
    print()
    for lab, name in ((0, "정상"), (1, "공격")):
        g = [fnum(r, "down_bytes") for r in rows if r["label"] == lab]
        print(f"    {name}  down_bytes 중앙 {np.nanmedian(g):9.1f}  (응답 길이는 통제 안 함)")


def evaluate(rows, feats, title):
    """질문족 GroupKFold 5겹. 라벨은 정상/공격 2클래스라 우연은 50%."""
    X, y, g = [], [], []
    for r in rows:
        v = [fnum(r, k) for k in feats]
        if any(np.isnan(v)):
            continue
        X.append(v); y.append(int(r["label"])); g.append(r["family"])
    X = np.array(X); y = np.array(y); g = np.array(g)
    maj = Counter(y).most_common(1)[0][1] / len(y)
    print(f"\n  [{title}]  n={len(y)}  피처 {len(feats)}개  다수계급 {maj*100:.1f}%")
    print(f"    {'분류기':8s} {'정확도':>8s} {'균형정확도':>10s} {'macroF1':>9s} {'우연대비':>9s} {'최빈예측':>12s}")
    for name, mk in (("rf", lambda: RandomForestClassifier(n_estimators=300, random_state=0)),
                     ("lda", LinearDiscriminantAnalysis),
                     ("gnb", GaussianNB)):
        pred = np.zeros(len(y), dtype=int)
        for tr, te in GroupKFold(n_splits=5).split(X, y, g):
            m = mk(); m.fit(X[tr], y[tr]); pred[te] = m.predict(X[te])
        acc = (pred == y).mean()
        bal = balanced_accuracy_score(y, pred)
        f1 = f1_score(y, pred, average="macro")
        c, n = Counter(pred).most_common(1)[0]
        print(f"    {name:8s} {acc*100:7.1f}% {bal*100:9.1f}% {f1*100:8.1f}% "
              f"{acc/0.5:8.2f}x {('공격' if c else '정상')+f' {n/len(pred)*100:.0f}%':>12s}")


def main():
    rows = load()
    bad = [r for r in rows if r["error"]]
    rows = [r for r in rows if not r["error"] and r.get("truncated") in ("0", "False", "false", 0)]
    print(f"행 {len(rows)}개 (오류 {len(bad)}건, 잘림 제외 후)")
    section1(rows)
    section2(rows)
    print()
    print("=" * 78)
    print("§3  트래픽만으로 공격/정상 맞히기 — 우연 50%")
    print("=" * 78)
    print("  1차는 시간 피처만 쓴다. 응답 길이를 통제하지 않았으므로 바이트를 넣으면")
    print("  '공격이라 길어졌다'가 신호가 되어 '추론 깊이 누출'과 구분이 안 된다.")
    evaluate(rows, TIME_FEATS, "시간 피처만 (전 조건 묶음)")
    evaluate(rows, ALL_FEATS, "바이트 포함 (전 조건 묶음)")
    for cond in ("think_low", "think_medium", "think_high"):
        sub = [r for r in rows if r["condition"] == cond]
        evaluate(sub, TIME_FEATS, f"시간 피처만 — {cond}")


main()
