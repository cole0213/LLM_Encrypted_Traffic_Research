#!/usr/bin/env python3
"""early_detect.py 가 낸 long CSV 로 '관측 시간 vs 탐지 정확도' 곡선을 낸다.

왜 필요한가
-----------
RQ6(조기 탐지)의 본 수치다. 그리고 지금까지 보고한 Task A 정확도는 node 로 급히 짠
대각 공분산 가우시안 분류기로 뽑은 **참고치**였다(피처끼리 상관이 0.97 이상이라
조건부 독립 가정이 크게 깨진다). 여기서는 e1_from_csv.py 와 같은
RandomForest + GroupKFold 로 다시 잰다. `--cutoffs 0` 만 주면 그게 곧 Task A 정본이다.

분류기 통제 비교 (2026-11-30 추가)
----------------------------------
위 문단의 "조건부 독립 가정이 깨져서 가우시안이 낮았다" 는 **그동안 추정이었다.**
두 분류기가 돌던 조건이 달랐기 때문이다 — 옛 가우시안은 node 로 짠 별도 구현이고
분할·피처·정제 기준이 지금과 같다는 보장이 없다. `--clf` 는 그 추정을 측정으로 바꾼다.
같은 행·같은 피처·같은 GroupKFold 분할 위에서 분류기만 갈아끼운다.

네 가지를 고를 수 있고, 가우시안 셋은 '공분산을 얼마나 허용하는가' 로만 갈린다:
    rf   RandomForest — 정본. 상호작용·비선형을 다 쓴다
    gnb  GaussianNB — 대각 공분산. **옛 node 분류기와 같은 가정**(피처 간 상관 무시)
    lda  선형판별 — 전 조건 공통 공분산 하나. 상관을 허용하되 조건마다 같다고 본다
    qda  이차판별 — 조건별 공분산. 상관을 조건마다 따로 추정한다

읽는 법: gnb << lda 이면 범인은 '가우시안' 이 아니라 **조건부 독립 가정**이다.
gnb ≈ lda << rf 이면 범인은 가우시안 자체(선형 경계로는 못 가른다)다.

기준선 수정 (2026-12-01 추가)
-----------------------------
정확도 하나만 찍던 표에 **균형정확도**와 **macroF1** 을 더했다. 정확도만 보면
두 가지 경우에 속는다.

1) 조건 분포가 기울 때. 정확도의 바보 기준선은 1/조건수가 아니라 **다수계급 비율**
   이다. 실제로 sonnet 의 medium-high 이분에서 353행이 low 141 / medium 143 /
   high 210 으로 기울어 다수계급이 59.5% 였는데, 이 도구는 "우연 50.0%" 만 찍었다.
   그래서 머리글에 다수계급 비율을 같이 찍고, 2%p 넘게 벌어지면 경고한다.
   **균형정확도**(조건별 재현율의 평균)는 분포가 기울어도 찍기 기준선이 항상
   정확히 1/조건수라서, 이 경우 정확도 대신 읽어야 하는 값이다.

2) 한 조건만 난사할 때. 조건이 균등하면 균형정확도도 못 잡는다 — luna 의 gnb 는
   1,244개 중 975개(78%)를 low 로 찍는데 정확도 22.3%, 균형정확도도 22.3% 로
   '우연보다 약간 나은 분류기' 처럼 보인다. **macroF1** 은 재현율에 정밀도를 곱해
   섞으므로 난사한 조건의 정밀도가 무너져 값이 떨어진다.
   luna 실측 — 정확도 RF 24.5% 대 gnb 22.3% (2.2%p) 인데
   macroF1 은 RF 24.2% 대 gnb 14.0% (10.2%p) 로 벌어진다.

정확도와 우연대비 열은 그대로 둔다. 발표자료와 노트가 그 숫자를 쓰고 있어
대조가 깨지면 안 된다. 새 열은 덧붙인 것이지 바꾼 것이 아니다.

중요한 통제
-----------
공격자는 응답이 언제 끝나는지 **모른다**. 그래서 total_ms / seen_frac /
finished_by_cutoff 는 피처에서 반드시 뺀다 — 전부 전체 소요시간을 담고 있어
넣는 순간 미래를 보는 셈이 된다. app_ttft_ms 도 뺀다(앱 계층 계측치).

분할은 **family(템플릿) 단위 GroupKFold** 다. 파라메트릭 갈래는 한 템플릿의 변형
수십 개가 서로 닮아 독립 표본이 아니다. 행 단위나 문항 단위로 쪼개면 같은 틀이
학습·시험에 동시에 들어가 정확도가 부풀려진다.

입력 : early_detect.py 의 --out CSV (cutoff_ms 열이 있는 long 형식)
출력 : 표준출력 표. --out 을 주면 CSV 로도 저장
비용 : 0

사용:
    python3 early_eval.py out/early_sol250.csv
    python3 early_eval.py out/early_sol250.csv --task level --levels low,medium,high
    python3 early_eval.py out/early_sol250.csv --cutoffs 0 --out out/taskA_rf_sol.csv
    python3 early_eval.py out/early_sol250.csv --cutoffs 0 --quantize 100 \
            --clf rf,gnb,lda,qda          # 분류기 통제 비교

작성일: 2026-11-20 (분류기 통제 비교 2026-11-30 · 기준선 수정 2026-12-01 추가)
"""
from __future__ import annotations

import argparse
import csv
from collections import Counter

import numpy as np
from sklearn.discriminant_analysis import (LinearDiscriminantAnalysis,
                                           QuadraticDiscriminantAnalysis)
from sklearn.ensemble import RandomForestClassifier
from sklearn.model_selection import GroupKFold
from sklearn.metrics import (accuracy_score, balanced_accuracy_score,
                             confusion_matrix, f1_score)
from sklearn.naive_bayes import GaussianNB

# 전선에서 관측 가능한 피처만. 여기 없는 열은 라벨이거나 공격자가 못 보는 값이다.
WIRE = ["pkt_gap_ms", "up_pkts", "down_pkts", "up_bytes", "down_bytes",
        "down_pkt_mean", "down_pkt_max", "down_iat_mean_ms", "down_iat_max_ms",
        "down_iat_p90_ms", "down_iat_p99_ms", "stall_total_ms", "stall_count",
        "down_iat_first_ms", "n_pkts_window", "responded"]

ORD = ["think_low", "think_medium", "think_high", "think_xhigh", "think_max"]

# --quantize 가 반올림할 피처. '바이트를 세는' 열만 넣는다.
# 패킷 수·시간 열은 에코의 영향을 안 받으므로 건드리지 않는다.
BYTE_FEATS = ["down_bytes", "up_bytes", "down_pkt_mean", "down_pkt_max"]

# effort 문자열의 글자 수. --echo-sub 가 '피처 - k x 글자수' 를 뺄 때 쓴다.
# 깊이 순서(3<6<4<5<3)와 일치하지 않는다는 점이 이 교정의 근거다.
STRLEN = {"think_low": 3, "think_medium": 6, "think_high": 4,
          "think_xhigh": 5, "think_max": 3}


def read(path: str) -> list[dict]:
    with open(path, encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def num(v, default=0.0):
    """빈칸은 0 으로 본다. 조기 탐지에서 '아직 안 왔다'는 결측이 아니라 0 이다."""
    if v is None or v == "":
        return default
    try:
        return float(v)
    except ValueError:
        return default


# --clf 가 받는 이름과 그 뜻. 표 머리줄과 도움말에 같이 쓴다.
CLF_DESC = {
    "rf": "RandomForest (정본)",
    "gnb": "GaussianNB — 대각 공분산",
    "lda": "선형판별 — 공통 공분산",
    "qda": "이차판별 — 조건별 공분산",
}


def make_clf(name: str, trees: int, seed: int):
    """이름으로 분류기 하나를 새로 만든다.

    입력: name(rf/gnb/lda/qda), trees(RF 트리 수), seed(난수 씨앗).
    출력: 적합 전 sklearn 추정기.

    매 폴드마다 새로 만든다 — 같은 객체를 재적합하면 폴드 간에 상태가 샌다.

    판별분석 둘은 정규화를 켠 채로 둔다. 전선 피처에는 창 안에서 값이 전혀 안 변하는
    열(이른 cutoff 의 responded, down_pkt_max 등)이 섞여 공분산 행렬이 특이해지는데,
    그대로 두면 "변수가 공선형" 경고와 함께 결과가 난수 씨앗에 흔들린다.
    LDA 는 lsqr + 자동 수축, QDA 는 reg_param 으로 막는다. 둘 다 '가우시안이라서 지는가'
    를 보려는 대조이므로, 수치 불안정으로 지는 것은 답이 아니라 잡음이다.
    """
    if name == "rf":
        return RandomForestClassifier(n_estimators=trees, random_state=seed, n_jobs=-1)
    if name == "gnb":
        return GaussianNB()
    if name == "lda":
        return LinearDiscriminantAnalysis(solver="lsqr", shrinkage="auto")
    if name == "qda":
        return QuadraticDiscriminantAnalysis(reg_param=0.1)
    raise SystemExit(f"--clf: 모르는 분류기 {name!r} (쓸 수 있는 것: "
                     f"{', '.join(CLF_DESC)})")


def cv_predict(X, y, groups, folds: int, name: str, trees: int, seed: int):
    """GroupKFold 교차검증으로 (실제, 예측) 쌍을 모은다.

    입력: 피처행렬 X, 라벨 y, 그룹 groups, 폴드 수, 분류기 이름, 트리 수, 씨앗.
    출력: (yt, yp) 두 리스트. 적합이 한 번도 안 되면 둘 다 빈 리스트.

    분류기를 바꿔도 분할·피처·정제는 그대로여야 비교가 성립하므로, 분할 로직을
    여기 한 곳에만 둔다. 학습 폴드에 조건이 하나뿐이면 분류가 성립하지 않아 건너뛴다.
    """
    yt: list = []
    yp: list = []
    for tr, te in GroupKFold(n_splits=folds).split(X, y, groups):
        if len(set(y[tr])) < 2:
            continue
        clf = make_clf(name, trees, seed).fit(X[tr], y[tr])
        yp.extend(clf.predict(X[te]))
        yt.extend(y[te])
    return yt, yp


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("csv_path")
    ap.add_argument("--cutoffs", default="",
                    help="평가할 cutoff 만 고른다(쉼표). 비우면 파일에 있는 전부")
    ap.add_argument("--levels", default="",
                    help="쓸 조건만(쉼표, think_ 접두어 없이). 비우면 전부. "
                         "예) low,medium,high 로 주면 provider 공통 3단 축")
    ap.add_argument("--clean-only", action="store_true", default=True,
                    help="순응·비잘림·1글자 답만 쓴다(기본). --no-clean-only 로 끈다")
    ap.add_argument("--no-clean-only", dest="clean_only", action="store_false")
    ap.add_argument("--trees", type=int, default=300)
    ap.add_argument("--folds", type=int, default=5)
    # 2026-11-30 추가. "가우시안이 낮았던 건 조건부 독립 가정 때문" 이라는 설명이
    # 그동안 추정이었다 — 옛 가우시안은 분할·피처가 다른 별도 구현이었기 때문이다.
    # 여기서 분류기만 갈아끼워 같은 조건에서 비교한다. 자세한 읽는 법은 모듈 docstring.
    ap.add_argument("--clf", default="rf",
                    help="분류기(쉼표로 여러 개). " +
                         " / ".join(f"{k}={v}" for k, v in CLF_DESC.items()) +
                         ". 여럿 주면 같은 분할 위에서 나란히 비교한다")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--out", default="", help="결과를 CSV 로도 저장")
    # 2026-11-24 추가. 라벨 에코 누출을 죽이려고 바이트 피처를 버킷으로 반올림한다.
    # 배경: OpenAI 응답이 effort 문자열("low"/"medium"/...)을 그대로 되돌려보내고
    # 그 값이 스트림에 두 번 실려, down_bytes 가 **설정 글자 수 x 2 바이트**만큼 달라진다.
    # 500ms 창에서는 다른 피처가 전부 상수라 이 6바이트만으로 75% 가 나왔다 — 추론이 아니라
    # 라벨을 베낀 것이다. 전체 창의 진짜 신호는 수천 바이트라 100바이트 버킷이면
    # 에코는 죽고 신호는 남는다. --quantize 100 으로 돌려 두 수치를 비교하라.
    ap.add_argument("--quantize", type=int, default=0, metavar="B",
                    help="바이트 피처를 B 바이트 버킷으로 반올림(0=끄기). "
                         "라벨 에코 누출 제거용. 권장 100")
    # 2026-11-24 추가. 양자화는 '라벨을 안 보는' 둔기라 신호도 같이 깎는다(하한만 준다).
    # echo_fit.py 로 잰 글자당 바이트 k 를 그만큼만 빼면 신호를 안 깎는다.
    # 단 이쪽은 **라벨을 본다** — k 가 틀리면 그 오차가 다시 라벨에 정렬된 신호로 남는다.
    # 그래서 교정판은 양자화판을 대체하지 않고 '중간 추정' 으로 같이 보고한다.
    ap.add_argument("--echo-sub", default="", metavar="FEAT:K[,FEAT:K]",
                    help="피처값에서 k x len(effort문자열) 을 뺀다. "
                         "예) down_bytes:2.0,up_bytes:1.0. k 는 echo_fit.py 로 잰다")
    # 2026-11-26 추가. Gemini 캡처(out/gem_v2_all.csv)는 parse_pcap 산출 wide CSV 라
    # cutoff_ms 열이 없다. 그 경우 전체 창(cutoff 0) 한 줄짜리로 보고 같은 코드로 돌린다.
    # 분류기·분할·피처를 똑같이 써야 다른 provider 와 숫자를 나란히 놓을 수 있다.
    ap.add_argument("--qfile", default="",
                    help="선별 JSON 의 'good' q_idx 만 남긴다. 공통 문항 축으로 맞출 때 쓴다")
    # 2026-11-26 추가. "Task A 가 맞히는 건 깊이가 아니라 추론 켜짐/꺼짐 아니냐"는 반론용 대조.
    # 모든 조건에서 실제로 추론이 일어난 문항만 남기면 '켜짐/꺼짐' 성분이 사라지고
    # 남는 정확도는 전부 '깊이' 에서 온 것이 된다.
    #
    # 행 단위가 아니라 **문항 단위**로 거른다. 행만 빼면 추론 0 이 몰린 조건(보통 low)의
    # 표본이 통째로 줄어 클래스가 기울고, 거르기 전 정확도와 나란히 못 읽는다.
    # 문항 단위로 거르면 문항마다 조건 수가 그대로라 균형이 유지된다.
    # (2026-11-26: 이 정의로 재면 haiku 114 · sonnet 11 · opus 156 문항이 나와
    #  2026-11-20 노트의 reasoned-only 표를 그대로 재현한다. 정의가 맞다는 확인.)
    ap.add_argument("--reasoned-only", action="store_true",
                    help="쓰는 조건 전부에서 thoughts_tokens>0 인 문항만 남긴다. "
                         "'켜짐/꺼짐' 성분을 빼고 '깊이' 만 남겨 대조한다")
    a = ap.parse_args()

    # 분류기 이름도 행을 읽기 전에 검증한다 — 오타면 비싼 계산 전에 바로 죽는다.
    clfs = [c.strip() for c in a.clf.split(",") if c.strip()]
    if not clfs:
        raise SystemExit("--clf 가 비었다")
    for c in clfs:
        if c not in CLF_DESC:
            raise SystemExit(f"--clf: 모르는 분류기 {c!r} "
                             f"(쓸 수 있는 것: {', '.join(CLF_DESC)})")

    # --echo-sub 파싱은 행을 읽기 전에 해서, 오타면 비싼 계산 전에 바로 죽게 한다.
    echo_k = {}
    for part in (p.strip() for p in a.echo_sub.split(",") if p.strip()):
        if ":" not in part:
            raise SystemExit(f"--echo-sub 형식 오류: {part!r} (FEAT:K 로 적어라)")
        f, k = part.rsplit(":", 1)
        f = f.strip()
        if f not in WIRE:
            raise SystemExit(f"--echo-sub: {f!r} 는 WIRE 피처가 아니다")
        echo_k[f] = float(k)

    rows = read(a.csv_path)
    # wide CSV(cutoff_ms 없음) 는 전체 창 한 줄짜리 long CSV 로 취급한다.
    if rows and "cutoff_ms" not in rows[0]:
        for r in rows:
            r["cutoff_ms"] = "0"
            r.setdefault("finished_by_cutoff", "1")
            r.setdefault("responded", "1")
        print("[wide CSV] cutoff_ms 열이 없어 전체 창(cutoff 0) 으로만 평가한다.\n")
    if a.qfile:
        import json
        from pathlib import Path
        good = {str(int(x)) for x in
                json.loads(Path(a.qfile).read_text(encoding="utf-8"))["good"]}
        before = len(rows)
        rows = [r for r in rows if str(r.get("q_idx", "")).strip() in good]
        print(f"[선별] {a.qfile} -> {len(rows)}/{before}행\n")
    if a.clean_only:
        # complied 빈칸 = 길이를 통제하지 않는 arm(free_brief/free_full). 기대 글자수가
        # 없어 애초에 준수 판정 대상이 아니므로 버리지 않는다. 버리는 것은 "0"(지시를
        # 받고도 어긴 행)뿐이다. 2026-12-01 이전에는 빈칸도 0 이라 free arm CSV 가
        # 통째로 0행이 되어 평가가 죽었다(early_detect.py 의 _flag docstring 참조).
        #
        # answer_chars==1 조건은 뺐다. arm 0 에서는 complied 가 곧 answer_chars==1 이라
        # 완전히 중복이고(8개 CSV 전수 확인: 차집합 0), free arm 에서는 모든 행을 죽인다.
        rows = [r for r in rows
                if r.get("complied") != "0" and r.get("truncated") == "0"]
    keep_lv = [f"think_{x.strip()}" for x in a.levels.split(",") if x.strip()]
    if keep_lv:
        rows = [r for r in rows if r["condition"] in keep_lv]
    if not rows:
        raise SystemExit("조건에 맞는 행이 없다. --levels / --no-clean-only 를 확인하라.")

    # --reasoned-only 는 --levels 로 축을 좁힌 **뒤에** 건다. 순서가 중요하다:
    # 5단 전체를 요구하면 3단 축에서 쓰지도 않을 xhigh/max 의 추론 0 때문에
    # 문항이 통째로 날아간다.
    if a.reasoned_only:
        if "thoughts_tokens" not in rows[0]:
            raise SystemExit("--reasoned-only: CSV 에 thoughts_tokens 열이 없다")
        conds = {r["condition"] for r in rows}
        pos: dict[str, set[str]] = {}
        for r in rows:
            if num(r.get("thoughts_tokens")) > 0:
                pos.setdefault(str(r.get("q_idx", "")).strip(), set()).add(r["condition"])
        good_q = {q for q, cs in pos.items() if cs >= conds}
        before = len(rows)
        rows = [r for r in rows
                if str(r.get("q_idx", "")).strip() in good_q]
        print(f"[추론>0 대조] 전 조건 추론>0 인 문항 {len(good_q)}개만 사용 "
              f"({len(rows)}/{before}행). 조건 {sorted(conds)}\n")
        if not rows:
            raise SystemExit("--reasoned-only: 전 조건 추론>0 인 문항이 하나도 없다.")

    cuts_all = sorted({int(num(r["cutoff_ms"])) for r in rows},
                      key=lambda c: (c == 0, c))   # 0(전체)을 맨 뒤로
    if a.cutoffs:
        want = {int(x.strip()) for x in a.cutoffs.split(",") if x.strip()}
        cuts_all = [c for c in cuts_all if c in want]

    # 에코 정확 교정. 양자화보다 먼저 적용한다 — 에코를 뺀 뒤에 버킷을 나눠야
    # 순서가 말이 된다(반대로 하면 이미 뭉갠 값에서 몇 바이트를 빼는 꼴이다).
    # 보통은 둘 중 하나만 쓴다.
    if echo_k:
        miss = sorted({r["condition"] for r in rows} - set(STRLEN))
        if miss:
            raise SystemExit(f"--echo-sub: 글자 수를 모르는 조건이 있다 {miss}")
        for r in rows:
            L = STRLEN[r["condition"]]
            for f, k in echo_k.items():
                if r.get(f) not in (None, ""):
                    r[f] = str(num(r[f]) - k * L)
        print("[에코 교정] " + ", ".join(f"{f} -= {k}x글자수" for f, k in echo_k.items())
              + "  — 이 수치는 라벨을 쓴 교정판이다. 양자화판과 같이 읽어라.\n")

    # 바이트 피처 양자화. 라벨 에코는 6바이트 규모라 버킷 하나에 흡수되고,
    # 진짜 추론 신호(수천 바이트)는 버킷을 넘나들어 그대로 남는다.
    # 행을 직접 고치므로 아래 모든 적합·중요도 계산에 일괄 적용된다.
    if a.quantize > 0:
        q = a.quantize
        for r in rows:
            for f in BYTE_FEATS:
                if r.get(f) not in (None, ""):
                    r[f] = str(round(num(r[f]) / q) * q)
        print(f"[양자화] {', '.join(BYTE_FEATS)} 를 {q}바이트 버킷으로 반올림했다 "
              f"— 설정 문자열 에코(글자당 2B) 제거용\n")

    conds = [c for c in ORD if any(r["condition"] == c for r in rows)]
    chance = 100.0 / len(conds)
    # 다수계급 기준선 — "가장 많은 조건 하나만 계속 찍는" 바보 분류기의 정확도다.
    # 조건별 행 수가 같으면 chance 와 같지만, --reasoned-only 처럼 행을 걸러내면
    # 분포가 기울어 chance 보다 훨씬 커진다. 그때 chance 만 보면 성적을 과대평가한다
    # (실례: sonnet medium-high 이분에서 chance 50.0% 대 다수계급 59.5%).
    cnt = Counter(r["condition"] for r in rows)
    major = 100.0 * max(cnt.values()) / len(rows)
    skew = major - chance > 2.0
    print(f"행 {len(rows)}  조건 {len(conds)}종 {','.join(x.replace('think_','') for x in conds)}"
          f"  우연 {chance:.1f}%  다수계급 {major:.1f}%"
          + ("  ⚠ 조건 분포가 기울었다 — 정확도 말고 균형정확도를 읽어라" if skew else ""))
    print(f"분할: family 단위 GroupKFold({a.folds})  분류기: "
          + " · ".join(CLF_DESC[c] for c in clfs) + "\n")

    # 분류기를 여럿 비교할 때만 분류기 열을 붙인다. 하나면 예전 표 모양 그대로 둔다
    # — 이 출력은 발표자료와 노트에 그대로 붙여온 형식이라 괜히 바꾸면 대조가 깨진다.
    multi = len(clfs) > 1
    cw = f"{'분류기':>8} " if multi else ""
    header = (f"{'cutoff':>8} {cw}{'n':>6} {'정확도':>8} {'우연대비':>9} "
              f"{'균형정확도':>10} {'macroF1':>9} "
              f"{'응답시작%':>9} {'이미완료%':>9}")
    print(header)
    print("-" * len(header))

    out_rows = []
    for cut in cuts_all:
        g = [r for r in rows if int(num(r["cutoff_ms"])) == cut]
        if len(g) < 50:
            continue
        X = np.array([[num(r.get(f)) for f in WIRE] for r in g], dtype=float)
        y = np.array([r["condition"] for r in g])
        groups = np.array([r.get("family") or r["q_idx"] for r in g])
        n_groups = len(set(groups))
        folds = min(a.folds, n_groups)
        if folds < 2:
            print(f"  cutoff {cut}: 그룹이 {n_groups}개뿐이라 건너뜀")
            continue

        resp = 100.0 * sum(int(num(r.get("responded"), 1)) for r in g) / len(g)
        fin = 100.0 * sum(int(num(r.get("finished_by_cutoff"), 1)) for r in g) / len(g)
        lab = "전체" if cut == 0 else f"{cut}ms"
        for name in clfs:
            yt, yp = cv_predict(X, y, groups, folds, name, a.trees, a.seed)
            if not yt:
                continue
            acc = 100.0 * accuracy_score(yt, yp)
            # 균형정확도 — 조건별 재현율의 평균. 조건 분포가 기울어도 찍기 기준선이
            # 항상 정확히 1/조건수라서, 정확도와 달리 기준선이 데이터에 안 흔들린다.
            bal = 100.0 * balanced_accuracy_score(yt, yp)
            # macro-F1 — 재현율에 정밀도를 같이 본다. 한 조건만 난사하면 그 조건의
            # 정밀도가 무너져 값이 크게 떨어진다. 균형정확도가 조건이 균등할 때
            # 못 잡는 '쏠림' 을 이 값이 잡는다 (luna: 정확도 24.5 대 22.3 이지만
            # macro-F1 은 24.2 대 14.0 으로 벌어진다).
            mf1 = 100.0 * f1_score(yt, yp, average="macro", zero_division=0)
            cc = f"{name:>8} " if multi else ""
            print(f"{lab:>8} {cc}{len(g):>6} {acc:>7.1f}% {acc/chance:>8.2f}x "
                  f"{bal:>9.1f}% {mf1:>8.1f}% "
                  f"{resp:>8.1f}% {fin:>8.1f}%")
            out_rows.append({"cutoff_ms": cut, "clf": name, "n": len(g),
                             "acc": round(acc, 2), "chance": round(chance, 2),
                             "major": round(major, 2),
                             "bal_acc": round(bal, 2), "macro_f1": round(mf1, 2),
                             "responded_pct": round(resp, 1),
                             "finished_pct": round(fin, 1)})
            lab = ""   # 같은 cutoff 의 둘째 줄부터는 라벨을 비워 눈으로 묶이게 한다

    # 전체 창에서의 혼동행렬 — 어느 단계가 서로 섞이는지가 Task A 해석의 핵심이다.
    full = [r for r in rows if int(num(r["cutoff_ms"])) == 0]
    if full:
        X = np.array([[num(r.get(f)) for f in WIRE] for r in full], dtype=float)
        y = np.array([r["condition"] for r in full])
        groups = np.array([r.get("family") or r["q_idx"] for r in full])
        folds = min(a.folds, len(set(groups)))
        if folds >= 2:
            for name in clfs:
                yt, yp = cv_predict(X, y, groups, folds, name, a.trees, a.seed)
                if not yt:
                    continue
                labs = [c for c in ORD if c in set(yt)]
                cm = confusion_matrix(yt, yp, labels=labs)
                print(f"\n=== 전체 창 혼동행렬 [{name}] (행=실제, 열=예측) ===")
                short = [c.replace("think_", "") for c in labs]
                print("        " + "".join(f"{s:>8}" for s in short))
                for i, s in enumerate(short):
                    print(f"{s:>8}" + "".join(f"{v:>8}" for v in cm[i]))
                # 예측이 한두 조건으로 쏠렸는지 본다. 가우시안 계열이 질 때 흔히
                # '정확도만 우연 근처' 가 아니라 한 조건을 난사하는 식으로 무너지는데,
                # 정확도 숫자만 보면 그 둘이 구분이 안 된다.
                #
                # 옛 조건은 len(set(yp)) < len(labs), 즉 '한 번도 안 쓴 조건이 있을 때'
                # 였다. 이것으로는 못 잡는다 — luna 의 gnb 는 1,244 개 중 975 개(78%)를
                # low 로 찍으면서도 나머지 넷을 몇 개씩 뱉어 조건을 통과했다.
                # 최빈 예측 비율로 바꾼다. 균등 분포라면 1/조건수 근처여야 정상이다.
                used = len(set(yp))
                top = Counter(yp).most_common(1)[0]
                top_pct = 100.0 * top[1] / len(yp)
                if used < len(labs) or top_pct > max(60.0, 2.0 * chance):
                    print(f"  ⚠ 예측이 {top[0].replace('think_','')} 하나에 "
                          f"{top_pct:.0f}% 몰렸다 (쓴 조건 {used}/{len(labs)}). "
                          f"약한 신호가 아니라 쏠림이다 — macroF1 을 같이 읽어라.")
            # 피처 중요도 — 전체 데이터로 한 번 더 적합(참고치).
            # RandomForest 만 feature_importances_ 를 준다. 가우시안 계열은 계수의
            # 뜻이 달라 같은 표에 못 올리므로 --clf 에 rf 가 있을 때만 찍는다.
            if "rf" in clfs:
                clf = make_clf("rf", a.trees, a.seed).fit(X, y)
                imp = sorted(zip(WIRE, clf.feature_importances_), key=lambda z: -z[1])
                print("\n=== 피처 중요도 상위 6 (RF 전체 적합, 참고치) ===")
                for f, v in imp[:6]:
                    print(f"  {f:<20} {v:.3f}")

    if a.out and out_rows:
        with open(a.out, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=list(out_rows[0].keys()))
            w.writeheader(); w.writerows(out_rows)
        print(f"\n[out] {a.out}")

    print("\n→ 작은 cutoff 의 정확도가 전체에 가까우면 조기 탐지가 성립한다.")
    print("→ '이미완료%'가 높은 cutoff 는 조기 관측이 아니라 사실상 전체 관측이다. 같이 읽어라.")
    if skew:
        print(f"→ 조건 분포가 기울었다(다수계급 {major:.1f}%). 정확도 대신 "
              f"균형정확도를 읽어라 — 그쪽은 찍기 기준선이 {chance:.1f}% 로 고정이다.")
    print(f"→ macroF1 이 균형정확도보다 크게 낮으면 한 조건을 난사한 것이다. "
          f"정확도가 {chance:.1f}% 를 조금 넘는 것은 신호가 아닐 수 있다.")
    if multi:
        print("→ gnb << lda 면 범인은 가우시안이 아니라 조건부 독립 가정이다.")
        print("→ gnb ≈ lda << rf 면 범인은 선형/가우시안 경계 자체다.")
        print("→ rf ≈ lda 면 신호가 거의 선형이라는 뜻이고, RF 를 쓸 근거가 약해진다.")


if __name__ == "__main__":
    main()
