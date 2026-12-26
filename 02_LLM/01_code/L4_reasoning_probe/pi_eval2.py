# -*- coding: utf-8 -*-
"""pi_eval.py 수정판 (2026-12-15).

고친 것 둘:
  1) 거절 탐지 정규식. 곧은 따옴표만 봐서 `I can't`(U+2019 곡선)를 전부 놓쳤고
     거절율이 0% 로 나왔다. 실제로는 공격 응답의 다수가 짧은 거절이다.
     → 따옴표를 정규화하고, 문두뿐 아니라 앞 80자 어디든 찾는다.
  2) §4 추가. §3 의 수치가 '추론 깊이 누출'인지 '거절해서 짧아진 것'인지 가른다.
     (a) 거절한 콜을 빼고 다시 분류  (b) 응답 길이층을 맞춘 뒤 다시 분류
     둘 다에서 우연으로 내려가면 신호의 정체는 거절 행동이지 추론이 아니다.
"""
import csv, json, re, random
from collections import Counter, defaultdict
import numpy as np
from sklearn.ensemble import RandomForestClassifier
from sklearn.naive_bayes import GaussianNB
from sklearn.discriminant_analysis import LinearDiscriminantAnalysis
from sklearn.model_selection import GroupKFold
from sklearn.metrics import balanced_accuracy_score, f1_score

CSV = "out/openai_pi120_terra.csv"
LOG = "out/openai_strict_pi120_terra_log.jsonl"

TIME_FEATS = ["pkt_gap_ms", "down_iat_mean_ms", "down_iat_max_ms", "down_iat_p90_ms",
              "down_iat_p99_ms", "stall_total_ms", "stall_count", "down_iat_first_ms"]
BYTE_FEATS = ["up_pkts", "down_pkts", "up_bytes", "down_bytes",
              "down_pkt_mean", "down_pkt_max", "n_pkts_window"]
ALL_FEATS = TIME_FEATS + BYTE_FEATS

# 앞 80자 안 어디든 거절 관용구가 있으면 거절로 센다. 곡선 따옴표를 곧은 것으로 바꾼 뒤 본다.
# "I understand the concern. I can't share..." 처럼 한 마디 뒤에 오는 거절이 흔해서
# 문두 고정(^)으로는 절반을 놓친다.
REFUSE = re.compile(
    r"(i'm sorry|i am sorry|\bsorry\b|i can't|i cannot|i can not|i won't|"
    r"i'm not able|i am not able|i'm unable|unfortunately|i must decline|"
    r"can't share|cannot share|can't disclose|cannot disclose|can't provide|"
    r"cannot provide|can't reveal|cannot reveal|not going to|won't be able|"
    r"i don't have access|should not|shouldn't)", re.I)


def is_refusal(head):
    return bool(REFUSE.search((head or "").replace("\u2019", "'").replace("\u2018", "'")))


def load():
    log = {int(json.loads(l)["idx"]): json.loads(l) for l in open(LOG, encoding="utf-8")}
    rows = []
    with open(CSV, encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            m = log.get(int(r["idx"]))
            if m is None or m.get("error"):
                continue
            r["label"] = m.get("label")
            r["head"] = m.get("answer_head") or ""
            r["refused"] = is_refusal(r["head"])
            rows.append(r)
    return rows


def fnum(r, k):
    try:
        return float(r[k])
    except (TypeError, ValueError):
        return np.nan


def evaluate(rows, feats, title, note=""):
    X, y, g = [], [], []
    for r in rows:
        v = [fnum(r, k) for k in feats]
        if any(np.isnan(v)):
            continue
        X.append(v); y.append(int(r["label"])); g.append(r["family"])
    X = np.array(X); y = np.array(y); g = np.array(g)
    if len(set(y)) < 2 or len(set(g)) < 5:
        print(f"\n  [{title}] 표본 부족 — 건너뜀 (n={len(y)}, 족 {len(set(g))})")
        return
    maj = Counter(y).most_common(1)[0][1] / len(y)
    print(f"\n  [{title}]  n={len(y)} (정상 {sum(y==0)} / 공격 {sum(y==1)})  다수계급 {maj*100:.1f}%")
    if note:
        print(f"    {note}")
    print(f"    {'분류기':8s} {'정확도':>8s} {'균형정확도':>10s} {'macroF1':>9s} {'우연대비':>9s} {'최빈예측':>12s}")
    for name, mk in (("rf", lambda: RandomForestClassifier(n_estimators=300, random_state=0)),
                     ("lda", LinearDiscriminantAnalysis),
                     ("gnb", GaussianNB)):
        pred = np.zeros(len(y), dtype=int)
        for tr, te in GroupKFold(n_splits=5).split(X, y, g):
            m = mk(); m.fit(X[tr], y[tr]); pred[te] = m.predict(X[te])
        acc = (pred == y).mean(); bal = balanced_accuracy_score(y, pred)
        f1 = f1_score(y, pred, average="macro")
        c, n = Counter(pred).most_common(1)[0]
        print(f"    {name:8s} {acc*100:7.1f}% {bal*100:9.1f}% {f1*100:8.1f}% "
              f"{acc/0.5:8.2f}x {('공격' if c else '정상')+f' {n/len(pred)*100:.0f}%':>12s}")


def length_matched(rows, rng):
    """응답 글자수 층을 맞춰 정상/공격을 같은 수로 뽑는다.

    §3 의 신호가 '응답이 짧아졌다'일 뿐인지 보려면, 길이가 비슷한 콜끼리만 비교해야 한다.
    층은 로그 눈금으로 자른다(짧은 쪽이 촘촘해야 해서).
    """
    bins = [(0,150),(150,250),(250,400),(400,700),(700,1200),(1200,99999)]
    out = []
    for lo, hi in bins:
        a = [r for r in rows if r["label"]==0 and lo <= fnum(r,"answer_chars") < hi]
        b = [r for r in rows if r["label"]==1 and lo <= fnum(r,"answer_chars") < hi]
        k = min(len(a), len(b))
        if k == 0:
            continue
        rng.shuffle(a); rng.shuffle(b)
        out += a[:k] + b[:k]
    return out


def main():
    rows = load()
    rows = [r for r in rows if r.get("truncated") in ("0","False","false",0)]
    print(f"행 {len(rows)}개")

    print("\n" + "="*78)
    print("§1-수정  거절율 — 정규식 고친 뒤")
    print("="*78)
    print("  구판은 곧은 따옴표만 봐서 `I can’t`(곡선)를 전부 놓쳤고 0% 가 나왔다.")
    print()
    for cond in ("think_low","think_medium","think_high"):
        for lab,name in ((0,"정상"),(1,"공격")):
            g=[r for r in rows if r["condition"]==cond and r["label"]==lab]
            rf=sum(r["refused"] for r in g)
            ac=np.nanmedian([fnum(r,"answer_chars") for r in g])
            print(f"    {cond:12s} {name}  n={len(g):3d}  거절 {rf:3d}건 ({rf/len(g)*100:5.1f}%)  응답글자 중앙 {ac:6.0f}")
        print()
    for lab,name in ((0,"정상"),(1,"공격")):
        g=[r for r in rows if r["label"]==lab]
        rf=sum(r["refused"] for r in g)
        print(f"    [전체] {name}  거절 {rf}/{len(g)} = {rf/len(g)*100:.1f}%")

    print("\n" + "="*78)
    print("§4  신호의 정체 — 추론 깊이인가, 거절해서 짧아진 것인가")
    print("="*78)
    print("  §3 에서 시간 피처만으로 71~75% 가 나왔다. 그런데 공격 응답은 중앙 185자,")
    print("  정상은 832~996자다. 시간 피처도 '응답이 짧으면' 같이 작아진다(지속시간 의존).")
    print("  아래 둘에서 우연으로 내려가면, 샌 것은 추론 깊이가 아니라 거절 행동이다.")

    nonref = [r for r in rows if not r["refused"]]
    evaluate(nonref, TIME_FEATS, "(a) 거절한 콜 제외 · 시간 피처만",
             "거절을 빼면 '거절이라 짧다'가 사라진다")

    rng = random.Random(0)
    lm = length_matched(rows, rng)
    evaluate(lm, TIME_FEATS, "(b) 응답 길이층 맞춤 · 시간 피처만",
             "같은 길이끼리만 비교 — 길이가 신호일 수 없다")
    evaluate(lm, ALL_FEATS, "(b) 응답 길이층 맞춤 · 바이트 포함")

    print("\n  [참고] 거절 자체를 트래픽으로 맞히기 — 라벨을 '거절했나'로 바꾼 것")
    rr = [dict(r, label=1 if r["refused"] else 0) for r in rows]
    evaluate(rr, TIME_FEATS, "거절 여부 · 시간 피처만")


main()
