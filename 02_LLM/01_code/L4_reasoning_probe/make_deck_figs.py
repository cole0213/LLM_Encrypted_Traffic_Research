#!/usr/bin/env python3
"""make_deck_figs.py — 발표자료용 그림 생성. (2026-12-26)

연구 전체를 한 벌로 설명하는 그림 6장을 만든다. 숫자는 전부 노트/결과파일에
적힌 실측값을 그대로 옮긴 것이고, 이 스크립트가 새로 계산하지 않는다
(계산은 각 실험 스크립트가 이미 했고, 여기서 다시 하면 두 벌이 갈라진다).

출력: out/fig_deck_*.png (150dpi)
"""
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib import font_manager, rcParams

# 한글 라벨이 두부(□)로 깨지지 않게 나눔고딕을 못박는다.
for cand in ("NanumGothic", "NanumBarunGothic", "DejaVu Sans"):
    if any(f.name == cand for f in font_manager.fontManager.ttflist):
        rcParams["font.family"] = cand
        break
rcParams["axes.unicode_minus"] = False
rcParams["figure.dpi"] = 150

OUT = Path("out")
INK = "#1f2d3d"
ACCENT = "#2f6fb5"
WARN = "#c0504d"
GREY = "#b7bcc4"


def finish(fig, name, legend=False):
    for ax in fig.axes:
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.tick_params(colors=INK, labelsize=9)
        ax.yaxis.label.set_color(INK)
        ax.xaxis.label.set_color(INK)
    fig.tight_layout()
    p = OUT / f"fig_deck_{name}.png"
    fig.savefig(p, bbox_inches="tight", facecolor="white")
    plt.close(fig)
    print("[그림]", p)


# ── 1. 다섯 모델 탐지율 (공정 비교) ─────────────────────────────────────
def fig_models():
    names = ["gemini-3.5\nflash-lite", "gpt-6.1-sol", "gpt-6.1-terra",
             "claude-haiku-5-5", "gpt-6-luna"]
    vals = [75.7, 66.4, 61.0, 48.1, 45.0]
    prov = ["Google", "OpenAI", "OpenAI", "Anthropic", "OpenAI"]
    color = {"Google": "#d9822b", "OpenAI": ACCENT, "Anthropic": "#7b5ea7"}
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    bars = ax.bar(names, vals, color=[color[p] for p in prov], width=0.62)
    ax.axhline(33.3, color=WARN, ls="--", lw=1.4)
    ax.text(4.45, 25.5, "우연 33.3%", color=WARN, fontsize=9, ha="right")
    for b, v in zip(bars, vals):
        ax.text(b.get_x() + b.get_width() / 2, v + 1.2, f"{v:.1f}%",
                ha="center", fontsize=9.5, color=INK, fontweight="bold")
    ax.set_ylim(0, 88)
    ax.set_ylabel("탐지 정확도 (3조건)")
    handles = [plt.Rectangle((0, 0), 1, 1, color=c) for c in color.values()]
    ax.legend(handles, color.keys(), frameon=False, fontsize=8.5,
              loc="upper right", ncol=3)
    finish(fig, "models")


# ── 2. 배수 법칙 ────────────────────────────────────────────────────────
def fig_ratio():
    # 3단 공통축, n=7. 1·2위는 low 중앙값이 0 이라 +1 보정의 산물 -> 빈 표식으로 구분.
    lab = ["gemini", "sonnet", "haiku", "sol", "terra", "luna", "opus"]
    ratio = [859, 213, 3.08, 2.85, 2.28, 1.62, 1.36]
    acc = [66.3, 60.9, 44.9, 47.9, 39.6, 38.9, 36.1]
    zero_low = [True, True, False, False, False, False, False]
    fig, ax = plt.subplots(figsize=(6.4, 3.6))
    for x, y, l, z in zip(ratio, acc, lab, zero_low):
        ax.scatter(x, y, s=95, facecolor="white" if z else ACCENT,
                   edgecolor=WARN if z else ACCENT, linewidth=1.8, zorder=3)
        ax.annotate(l, (x, y), textcoords="offset points", xytext=(7, -3),
                    fontsize=8.5, color=INK)
    ax.set_xscale("log")
    ax.axhline(33.3, color=GREY, ls="--", lw=1.2)
    ax.text(1.1, 34.2, "우연 33.3%", color=GREY, fontsize=8.5)
    ax.set_xlabel("추론토큰 배수  (high+1)/(low+1)   — 로그축")
    ax.set_ylabel("탐지 정확도 (%)")
    ax.set_title("순위상관 ρ = 0.964  (n=7)", fontsize=10, color=INK, pad=8)
    ax.scatter([], [], s=95, facecolor="white", edgecolor=WARN, linewidth=1.8,
               label="low 중앙값 0 — 배수는 +1 보정의 산물")
    ax.legend(frameon=False, fontsize=8, loc="lower right")
    finish(fig, "ratio")


# ── 3. RQ3 날짜 축 ──────────────────────────────────────────────────────
def fig_rq3():
    fig, ax = plt.subplots(figsize=(7.2, 3.4))
    # OpenAI sol 7일 (12-16 학습, 12-17~22 시험)
    d_o = ["12-17", "12-18", "12-19", "12-20", "12-21", "12-22"]
    base_o = [58.6, 70.3, 66.9, 69.9, 69.9, 65.9]
    raw_o = [65.0, 70.3, 57.8, 61.0, 67.6, 66.2]
    # Gemini 11일 (12-14 학습)
    d_g = ["12-15", "12-16", "12-17", "12-18", "12-19", "12-20",
           "12-21", "12-22", "12-23", "12-24"]
    raw_g = [76.8, 67.7, 69.7, 73.7, 65.7, 75.8, 62.6, 60.6, 64.6, 73.7]
    ax.plot(range(len(d_g)), raw_g, "-o", color="#d9822b", ms=5, lw=1.8,
            label="Gemini 11일 — 전이(raw)")
    # OpenAI 는 12-16 학습이라 시험일이 12-17 부터다. Gemini 축(12-15 시작)에
    # 맞춰 2칸 밀어야 같은 날짜가 같은 눈금에 선다.
    x_o = range(2, 2 + len(d_o))
    ax.plot(x_o, raw_o, "-o", color=ACCENT, ms=5, lw=1.8,
            label="OpenAI sol 7일 — 전이(raw)")
    ax.plot(x_o, base_o, ":s", color=GREY, ms=4, lw=1.5,
            label="OpenAI 기준선 (같은 날 안)")
    ax.axhline(33.3, color=WARN, ls="--", lw=1.4)
    ax.text(len(d_g) - 1, 28.0, "우연 33.3%", color=WARN, fontsize=9, ha="right")
    ax.set_xticks(range(len(d_g)))
    ax.set_xticklabels(d_g, fontsize=8.5)
    ax.set_ylim(25, 85)
    ax.set_ylabel("탐지 정확도 (%)")
    ax.set_xlabel("시험한 날 (1일차로 학습)")
    ax.legend(frameon=False, fontsize=8.5, loc="lower left", ncol=1)
    finish(fig, "rq3")


# ── 4. RQ5 교차모델 — raw 는 죽고 z 는 산다 ────────────────────────────
def fig_rq5():
    lab = ["gem", "haiku", "luna", "terra", "sol"]
    base = [76.0, 48.8, 43.1, 60.0, 65.5]
    raw = [33.3, 33.3, 35.2, 36.4, 34.0]
    z = [31.2, 43.8, 40.2, 48.1, 45.0]
    x = range(len(lab))
    w = 0.26
    fig, ax = plt.subplots(figsize=(7.0, 3.3))
    ax.bar([i - w for i in x], base, w, color=GREY, label="같은 모델 안 (기준선)")
    ax.bar(list(x), raw, w, color=WARN, label="다른 provider 에서 전이 (raw)")
    ax.bar([i + w for i in x], z, w, color=ACCENT, label="전이 + 모델 안 표준화 (z)")
    ax.axhline(33.3, color=INK, ls="--", lw=1.2)
    ax.text(4.45, 34.4, "우연 33.3%", color=INK, fontsize=8.5, ha="right")
    ax.set_xticks(list(x))
    ax.set_xticklabels(lab)
    ax.set_ylim(0, 85)
    ax.set_ylabel("탐지 정확도 (%)")
    ax.legend(frameon=False, fontsize=8.3, loc="upper center", ncol=3)
    finish(fig, "rq5")


# ── 5. 방어 — 패딩만으로는 못 막는다 ────────────────────────────────────
def fig_defense():
    lab = ["gemini", "haiku", "opus", "sonnet", "luna", "terra", "sol"]
    none = [90.6, 80.5, 77.9, 81.4, 63.3, 80.0, 84.2]
    pad = [56.0, 26.1, 19.5, 21.3, 24.0, 34.8, 37.8]
    ttft = [81.4, 76.9, 75.6, 79.7, 58.3, 77.9, 73.2]
    x = range(len(lab))
    w = 0.26
    fig, ax = plt.subplots(figsize=(7.2, 3.3))
    ax.bar([i - w for i in x], none, w, color=GREY, label="방어 없음")
    ax.bar(list(x), pad, w, color=ACCENT, label="4KB 패딩 후 (바이트 채널)")
    ax.bar([i + w for i in x], ttft, w, color=WARN, label="패딩 후에도 남는 app_ttft")
    ax.axhline(50, color=INK, ls="--", lw=1.2)
    ax.text(6.45, 51.5, "우연 50%", color=INK, fontsize=8.5, ha="right")
    ax.set_xticks(list(x))
    ax.set_xticklabels(lab, fontsize=8.5)
    ax.set_ylim(0, 100)
    ax.set_ylabel("인접 단계 판별 (%)")
    ax.legend(frameon=False, fontsize=8.3, loc="upper center", ncol=3)
    finish(fig, "defense")


# ── 6. 악성/정상 — 길이를 맞추면 무너진다 ───────────────────────────────
def fig_pi():
    lab = ["원시\n(시간+바이트)", "거절 응답\n제외", "응답 길이\n매칭"]
    lo = [71.2, 72.7, 51.2]
    hi = [75.8, 75.1, 57.6]
    mid = [(a + b) / 2 for a, b in zip(lo, hi)]
    err = [[m - a for m, a in zip(mid, lo)], [b - m for m, b in zip(mid, hi)]]
    fig, ax = plt.subplots(figsize=(5.6, 3.3))
    bars = ax.bar(lab, mid, yerr=err, capsize=6, width=0.5,
                  color=[ACCENT, ACCENT, WARN])
    ax.axhline(50, color=INK, ls="--", lw=1.3)
    ax.text(2.45, 51.2, "우연 50%", color=INK, fontsize=9, ha="right")
    for b, a, c in zip(bars, lo, hi):
        ax.text(b.get_x() + b.get_width() / 2, c + 1.6, f"{a:.1f}~{c:.1f}%",
                ha="center", fontsize=9, color=INK, fontweight="bold")
    ax.set_ylim(40, 85)
    ax.set_ylabel("악성/정상 분류 정확도 (%)")
    finish(fig, "pi")


if __name__ == "__main__":
    fig_models()
    fig_ratio()
    fig_rq3()
    fig_rq5()
    fig_defense()
    fig_pi()
