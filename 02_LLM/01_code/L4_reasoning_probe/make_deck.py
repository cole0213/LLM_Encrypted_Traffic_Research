#!/usr/bin/env python3
"""make_deck.py — 연구 전체 발표자료(.pptx) 생성. (2026-12-26)

이 연구의 모든 결과를 한 벌로 묶는다. 각 장에는 (1) 결론 한 줄, (2) 근거 수치,
(3) 자료가 무엇인지(무엇을 재서 어떻게 읽는지) 설명을 함께 넣는다. 발표자 노트에는
슬라이드에 안 들어간 단서·반론·한계를 적는다.

숫자는 전부 _notes 연구설계 노트와 out/*.txt 결과파일에 적힌 실측값이다.
이 스크립트는 계산하지 않는다 — 계산은 각 실험 스크립트가 했고, 여기서 다시 하면
두 벌이 갈라진다.

출력: out/심규상_261226_암호화트래픽_연구총정리.pptx
"""
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN
from pptx.util import Inches, Pt

OUT = Path("out")
FONT = "맑은 고딕"

INK = RGBColor(0x1F, 0x2D, 0x3D)
ACCENT = RGBColor(0x2F, 0x6F, 0xB5)
WARN = RGBColor(0xC0, 0x50, 0x4D)
GREY = RGBColor(0x75, 0x7D, 0x87)
LIGHT = RGBColor(0xED, 0xF1, 0xF6)

W, H = Inches(13.333), Inches(7.5)


def new_deck():
    prs = Presentation()
    prs.slide_width, prs.slide_height = W, H
    return prs


def blank(prs):
    return prs.slides.add_slide(prs.slide_layouts[6])


def textbox(slide, x, y, w, h):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    return tf


def R(p, text):
    """문단에 run 을 붙이고 글자를 넣는다. python-pptx 의 add_run() 은 인자를 안 받는다."""
    r = p.add_run()
    r.text = text
    return r


def style(run, size=16, bold=False, color=INK):
    run.font.name = FONT
    run.font.size = Pt(size)
    run.font.bold = bold
    run.font.color.rgb = color


def header(slide, title, kicker=None):
    """제목 줄 + 상단 색 띠. 모든 본문 장이 같은 자리를 쓴다."""
    bar = slide.shapes.add_shape(1, Inches(0), Inches(0), W, Inches(0.09))
    bar.fill.solid()
    bar.fill.fore_color.rgb = ACCENT
    bar.line.fill.background()
    tf = textbox(slide, 0.6, 0.32, 12.2, 1.0)
    p = tf.paragraphs[0]
    style(R(p, title), 28, True, INK)
    if kicker:
        p2 = tf.add_paragraph()
        style(R(p2, kicker), 13.5, False, GREY)


def _norm(it):
    """불릿 항목을 (레벨, 글, 강조) 로 정규화한다.

    작성하면서 (레벨, 글, 강조) 와 (글, 레벨, 강조) 두 표기가 섞였다.
    첫 원소가 정수면 앞 표기, 아니면 뒤 표기로 읽는다. 길이가 모자라면 기본값을 채운다.
    """
    if isinstance(it, str):
        return 0, it, False
    it = tuple(it)
    if it and isinstance(it[0], int):
        lvl = it[0]
        text = it[1] if len(it) > 1 else ""
        strong = it[2] if len(it) > 2 else False
    else:
        text = it[0] if it else ""
        lvl = it[1] if len(it) > 1 else 0
        strong = it[2] if len(it) > 2 else False
    return lvl, text, strong


def bullets(slide, items, x=0.72, y=1.5, w=12.0, h=5.3, size=15, gap=7):
    """items: (레벨, 텍스트, 강조여부) 또는 문자열."""
    tf = textbox(slide, x, y, w, h)
    first = True
    for it in items:
        lvl, text, strong = _norm(it)
        p = tf.paragraphs[0] if first else tf.add_paragraph()
        first = False
        p.level = lvl
        p.space_after = Pt(gap)
        mark = "" if lvl == 0 else ("– " if lvl == 1 else "· ")
        style(R(p, mark + text),
              size - lvl * 1.5, strong, WARN if strong else INK)
    return tf


def note(slide, text):
    slide.notes_slide.notes_text_frame.text = text


def callout(slide, text, x=0.72, y=6.45, w=11.9, h=0.8, color=LIGHT):
    """장마다 맨 아래 한 줄. '이 자료를 어떻게 읽나'를 적는다."""
    box = slide.shapes.add_shape(1, Inches(x), Inches(y), Inches(w), Inches(h))
    box.fill.solid()
    box.fill.fore_color.rgb = color
    box.line.color.rgb = ACCENT
    box.line.width = Pt(0.75)
    tf = box.text_frame
    tf.word_wrap = True
    tf.margin_left, tf.margin_top = Inches(0.18), Inches(0.08)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.LEFT
    style(R(p, text), 13, False, INK)


def table(slide, rows, x, y, w, col_w=None, size=12.5, head=True):
    nr, nc = len(rows), len(rows[0])
    shp = slide.shapes.add_table(nr, nc, Inches(x), Inches(y),
                                 Inches(w), Inches(0.4 * nr))
    tbl = shp.table
    if col_w:
        for i, cw in enumerate(col_w):
            tbl.columns[i].width = Inches(cw)
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            cell = tbl.cell(r, c)
            cell.text = ""
            p = cell.text_frame.paragraphs[0]
            p.alignment = PP_ALIGN.CENTER if c else PP_ALIGN.LEFT
            style(R(p, str(val)), size, bold=(head and r == 0))
    return tbl


def picture(slide, name, x, y, w):
    slide.shapes.add_picture(str(OUT / f"fig_deck_{name}.png"),
                             Inches(x), Inches(y), width=Inches(w))


# ══════════════════════════════════════════════════════════════════════
def build():
    prs = new_deck()

    # ── 1. 표지 ────────────────────────────────────────────────────────
    s = blank(prs)
    band = s.shapes.add_shape(1, Inches(0), Inches(2.3), W, Inches(2.2))
    band.fill.solid()
    band.fill.fore_color.rgb = LIGHT
    band.line.fill.background()
    tf = textbox(s, 0.9, 2.5, 11.6, 1.8)
    p = tf.paragraphs[0]
    style(R(p, "암호화 트래픽에서 LLM 추론 깊이를 읽어낼 수 있는가"), 34, True, INK)
    p2 = tf.add_paragraph()
    style(R(p2, "Reasoning Effort Detection over Encrypted LLM API Traffic"), 17, False, ACCENT)
    tf3 = textbox(s, 0.9, 4.8, 11.6, 1.4)
    for line, sz in (("심규상 · 고려대학교", 16),
                     ("3 provider · 7 모델 · 누적 약 1만 5천 콜 · 2026-09 ~ 2026-12", 14),
                     ("2026-12-26", 13)):
        p = tf3.add_paragraph() if tf3.paragraphs[0].runs else tf3.paragraphs[0]
        style(R(p, line), sz, False, GREY if sz < 16 else INK)
    note(s, "표지. 이 연구는 TLS 로 암호화된 LLM API 트래픽만 보고 "
            "'모델이 이 질문에 얼마나 깊이 생각했는가'를 맞힐 수 있는지를 잰다. "
            "내용 복호화는 전혀 하지 않는다.")

    # ── 2. 한 장 요약 ──────────────────────────────────────────────────
    s = blank(prs)
    header(s, "한 장 요약", "결론 다섯 개")
    bullets(s, [
        ("1. 샌다.", ),
        (1, "암호문만 보고 low/medium/high 를 최대 75.7% 로 맞힌다 (우연 33.3%).", False),
        ("2. 모델마다 새는 정도가 다르고, 그 차이를 예측하는 단일 지표가 있다.", ),
        (1, "추론토큰 배수 (high+1)/(low+1) 와 탐지율의 순위상관 ρ = 0.964 (n=7).", False),
        ("3. 날짜가 바뀌어도 안 죽는다. ← 이번에 새로 확인", ),
        (1, "1일차로 학습해 10일 뒤 시험해도 손실 1~2%p. 두 provider 에서 독립 재현.", False),
        ("4. 모델이 바뀌면 죽는다. 단 '눈금'만 맞추면 일부 되살아난다.", ),
        (1, "다른 provider 전이는 raw 34.4% (우연 수준) → 표준화 후 41.7%.", False),
        ("5. 패딩만으로는 못 막는다.", ),
        (1, "바이트를 4KB 로 묶어도 타이밍으로 73~81% 가 그대로 남는다.", False),
    ], size=16, gap=5)
    callout(s, "읽는 법 — 이 발표의 모든 정확도는 '우연 대비'와 함께 본다. "
               "3조건 문제의 우연은 33.3%, 2조건은 50% 다. 숫자만 비교하면 안 된다.")
    note(s, "다섯 줄이 각각 RQ1·RQ4 / RQ2 / RQ3 / RQ5 / 방어에 대응한다. "
            "3번이 이번 라운드에서 새로 채워진 칸이다.")

    # ── 3. 문제 정의 ───────────────────────────────────────────────────
    s = blank(prs)
    header(s, "무엇을 맞히려는가", "reasoning effort = 모델에게 '얼마나 생각할지' 지시하는 설정값")
    bullets(s, [
        "요즘 LLM API 는 호출할 때 추론 깊이를 고를 수 있다.",
        (1, "OpenAI reasoning_effort · Anthropic thinking budget · Gemini thinking_level", False),
        (1, "이 연구는 low / medium / high 세 단계를 공통 축으로 쓴다.", False),
        "",
        "이 설정값은 사용자에게 보이지만, 네트워크를 보는 제3자에게는 안 보여야 한다.",
        (1, "TLS 안에 있으므로 요청 본문도 응답 본문도 읽을 수 없다.", False),
        (1, "관측자가 볼 수 있는 것은 패킷의 크기 · 방향 · 시각뿐이다.", False),
        "",
        ("질문: 그 셋만으로 설정값을 복원할 수 있는가?", 0, True),
    ], size=16)
    callout(s, "자료 설명 — 이후 모든 실험은 '같은 질문을 세 가지 설정으로 보내고, "
               "응답 트래픽만 보고 어느 설정이었는지 맞히기' 라는 한 가지 형태다.")
    note(s, "reasoning effort 는 돈이 걸린 값이기도 하다. Gemini 3.5 Flash-Lite 기준 "
            "high 가 low 의 7배(콜당 0.07c → 0.52c). 다만 비용은 동기의 배경이지 기여가 아니다.")

    # ── 4. 위협 모델 ───────────────────────────────────────────────────
    s = blank(prs)
    header(s, "위협 모델 — 관측자는 누구인가", "핵심: 관측자는 API 사용자가 아니다")
    table(s, [
        ["", "볼 수 있는 것", "볼 수 없는 것"],
        ["API 사용자", "질문·답·usage(추론 토큰 수)", "—"],
        ["제3자 관측자 (이 연구)", "패킷 크기·방향·시각", "질문·답·설정값·usage"],
    ], x=0.9, y=1.75, w=11.5, col_w=[3.0, 4.5, 4.0], size=14)
    bullets(s, [
        "왜 이게 보안 문제인가",
        (1, "추론 깊이는 질문의 난도·민감도와 상관한다.", False),
        (1, "내용을 못 읽어도 '이 사용자가 어려운/민감한 것을 물었다' 가 샌다.", False),
        "",
        "실험 설계가 전부 이 위협 모델에 맞춰져 있다",
        (1, "요청 바이트를 조건 간 동일하게 통제 (상류 누출 차단)", False),
        (1, "설정 문자열이 패킷 크기로 새는 '에코' 를 양자화로 제거", False),
        (1, "TLS 복호화 없음 — 크기·방향·시각만 사용", False),
    ], y=3.25, size=15)
    callout(s, "자료 설명 — 표의 3행이 이 연구의 공격자다. 이 줄에 없는 정보를 "
               "쓴 결과는 전부 '누출' 로 간주해 폐기했다. 실제로 세 번 폐기했다.")
    note(s, "동기 (A) 제3자 부채널이 논문의 척추다. (B) 사용자가 설정과 실제를 대조 못 하는 "
            "구간, (D) 비용은 맥락으로만 쓴다. 비용을 앞세우면 FinOps 블로그가 된다.")

    # ── 5. 실험 구성 ───────────────────────────────────────────────────
    s = blank(prs)
    header(s, "실험 구성", "3 provider · 7 모델 · 누적 약 1만 5천 콜")
    table(s, [
        ["맞춘 것", "값", "왜"],
        ["문항", "공통 140문항 (순서까지 동일)", "문항 난도 차이를 제거"],
        ["조건", "think_low / medium / high", "Gemini 가 3단계뿐 → 전부 3단으로"],
        ["응답 길이", "free_full (통제 없음)", "길이 통제는 핸디캡이었다 (후술)"],
        ["분할", "family 단위 GroupKFold(5)", "같은 문항 변형이 학습·시험에 겹치지 않게"],
        ["분류기", "RandomForest 300그루", "lda·gnb 로 바꿔도 순위 불변"],
        ["양자화", "--quantize 100", "설정 문자열 에코를 버킷으로 흡수"],
    ], x=0.8, y=1.65, w=11.8, col_w=[2.3, 4.6, 4.9], size=13)
    bullets(s, [
        ("2026-12-05 에 내놓은 첫 비교표는 모델·arm·조건수·문항수·추출률 다섯 가지가 "
         "한꺼번에 달라서 폐기했다.", 0, True),
        "무엇 때문에 숫자가 갈렸는지 가릴 수 없으면 비교가 아니다. 위 표는 그 다섯을 전부 맞춘 것이다.",
    ], y=5.0, size=14)
    callout(s, "자료 설명 — 피처 15개는 전부 전선에서 관측 가능한 것만 쓴다. "
               "패킷 간격(pkt_gap_ms, down_iat_*), 정체(stall_*), 크기(up/down_bytes, pkt_mean/max), 개수.")
    note(s, "GroupKFold 를 family 로 묶는 이유: 같은 문항의 변형이 학습셋과 시험셋에 "
            "나뉘어 들어가면 정확도가 부풀려진다.")

    # ── 6. RQ1·RQ4 결과 ────────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ1·RQ4 — 샌다. 그런데 모델마다 크게 다르다",
           "같은 140문항 · 같은 조건 · 같은 분류기로 다섯 모델을 나란히")
    picture(s, "models", 2.45, 1.38, 8.4)
    bullets(s, [
        ("provider 로 뭉쳐지지 않는다.", 0, True),
        (1, "OpenAI 세 모델이 66.4 / 61.0 / 45.0 으로 21%p 넘게 흩어져 "
            "Anthropic·Google 을 사이에 끼고 걸쳐 있다.", False),
    ], y=5.3, size=13.5)
    callout(s, "자료 설명 — 막대는 3조건 분류 정확도, 빨간 점선이 우연(33.3%). "
               "'얼마나 새느냐' 는 provider 가 아니라 모델이 정한다. "
               "다만 '어디로 새느냐'(경로) 는 provider 가 정한다 — 다른 질문이다.")
    note(s, "분류기를 lda 로 갈아끼워도 순위가 안 바뀐다(Gemini 76.0, sol 64.8, terra 61.7, "
            "haiku 44.0, luna 46.2). 다섯 중 넷에서 rf ≈ lda 거나 lda 가 높다 — 신호가 "
            "거의 선형이라는 뜻이고, 방어 쪽에 나쁜 소식이다.")

    # ── 7. 배수 법칙 ───────────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ2 — 왜 모델마다 다른가: 추론토큰 배수가 예측한다",
           "이 연구에서 가장 단단한 관계")
    picture(s, "ratio", 0.9, 1.4, 7.0)
    bullets(s, [
        "무엇을 그린 건가",
        (1, "가로 = 그 모델이 low 와 high 에서 실제로 쓴 추론토큰의 배수", False),
        (1, "세로 = 암호문만 보고 맞힌 정확도", False),
        "",
        "많이 생각하는 차이가 클수록 많이 샌다. 당연해 보이지만 측정은 처음이다.",
        "",
        ("독립 재확인", 0, True),
        (1, "5단 축 n=6 에서 ρ=0.943, 3단 축 n=7 에서 ρ=0.964", False),
        (1, "축과 모델 집합을 바꿨는데 오히려 또렷해졌다", False),
    ], x=8.1, y=1.6, w=4.6, size=13.5)
    callout(s, "반드시 같이 읽을 것 — 1·2위(gemini·sonnet)는 low 중앙값이 0 이라 "
               "배수가 +1 보정의 산물이다. 빈 동그라미로 표시했다. 둘 사이 순서는 "
               "사실상 high 중앙값(858 대 212)이 정한 것이고, 그게 맞은 건 우연일 수 있다.")
    note(s, "실무적 함의: 새 모델이 얼마나 샐지는 트래픽을 찍어보기 전에 usage 의 "
            "추론토큰 배수만 보고도 어림할 수 있다.")

    # ── 8. 기전 ────────────────────────────────────────────────────────
    s = blank(prs)
    header(s, "기전 — 무엇이 새는가", "암호화된 '사고 서명' 이 길이로 샌다")
    bullets(s, [
        "세 제조사 모두에서 같은 구조를 확인했다.",
        (1, "모델이 추론을 하면 그 내용에 대한 암호화된 서명 블록이 응답에 실린다.", False),
        (1, "내용은 못 읽지만 그 블록의 '길이' 가 추론량에 비례한다.", False),
        (1, "OpenAI 는 그 서명을 한 번이 아니라 2~3번 중복 전송한다.", False),
        "",
        ("그래서 down_bytes 가 7/7 모델에서 최적 단일 피처다.", 0, True),
        "",
        "다만 바이트만이 아니다 — 타이밍으로도 샌다.",
        (1, "추론 중에는 응답이 안 나온다 → 첫 응답까지의 간격(pkt_gap)이 벌어진다.", False),
        (1, "'침묵으로 수렴' 이 아니라 '간격으로 이동' 한다. 2026-10-06 실측.", False),
    ], size=15.5)
    callout(s, "자료 설명 — 이 두 경로(바이트·타이밍)가 독립이라는 점이 뒤의 방어 결론으로 이어진다. "
               "하나만 막으면 다른 하나가 그대로 남는다.")
    note(s, "2026-11-20 에 'OpenAI 는 서명을 안 보낸다' 고 적었다가 정정했다. "
            "보낸다, 그것도 2~3번. 제목이 틀렸던 사례로 노트에 남겼다.")

    # ── 9. RQ6 조기 탐지 ───────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ6 — 얼마나 일찍 알 수 있나", "응답이 끝나기 전에 판단할 수 있는가")
    table(s, [
        ["관측 창", "Gemini", "sol", "terra", "haiku", "luna"],
        ["200ms", "33.1%", "33.8%", "34.0%", "33.5%", "32.8%"],
        ["500ms", "59.8%", "37.1%", "36.0%", "29.4%", "40.2%"],
        ["1,000ms", "64.8%", "33.8%", "37.4%", "34.2%", "42.3%"],
        ["5,000ms", "73.1%", "46.9%", "51.9%", "48.1%", "44.0%"],
        ["전체", "75.7%", "66.4%", "61.0%", "48.1%", "45.0%"],
    ], x=1.5, y=1.6, w=10.3, col_w=[2.3, 1.6, 1.6, 1.6, 1.6, 1.6], size=13.5)
    bullets(s, [
        ("Gemini 는 1초면 전체 성능의 86%(64.8/75.7) 가 나온다.", 0, True),
        (1, "그 시점에 응답이 끝난 세션은 0%, 시작된 세션조차 32% 뿐이다.", False),
        (1, "즉 '아직 아무것도 안 왔다' 자체가 신호다.", False),
        "나머지 넷은 1초에서 33~42% 로 우연 근처다. 5초를 넘겨야 오른다.",
        ("여기서는 Google 하나 대 나머지 넷으로 갈린다 — 결과값이 아니라 스트리밍 방식 문제다.", 0, True),
    ], y=4.6, size=14)
    callout(s, "자료 설명 — 빈 관측 창을 '결측' 이 아니라 '0 + 플래그' 로 기록하는 설계가 "
               "여기서 값을 한다. 결측으로 버렸다면 Gemini 의 1초 신호를 통째로 놓쳤다.")
    note(s, "이 표는 한 번 뒤집힌 적이 있다. '조기 탐지가 전체 창보다 정확하다' 는 "
            "결과가 나왔는데, 설정 문자열이 패킷 크기로 새는 에코였다. 양자화 후 사라졌다.")

    # ── 10. RQ5 ────────────────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ5 — 모델이 바뀌면 되는가", "모르는 모델에도 먹히는 탐지기인가")
    picture(s, "rq5", 2.45, 1.38, 8.4)
    bullets(s, [
        ("raw 전이는 우연 수준(34.4%)으로 무너진다 — 절대 눈금이 모델마다 다르다.", 0, True),
        ("모델 안에서 표준화하면 41.7% 로 일부 되살아난다. 표준화에 라벨은 안 쓴다.", 0, False),
        (1, "공격자가 대상 모델 콜을 '라벨 없이 모으기만 해도' 탐지기를 옮길 수 있다는 뜻.", False),
    ], y=5.3, size=13.5)
    callout(s, "자료 설명 — 같은 provider 모델을 전부 학습에서 뺀 leave-one-provider-out 이다. "
               "형제 모델을 남겨두면 provider 지문을 보고 맞히므로 공정하지 않다.")
    note(s, "Gemini 만 z 에서도 안 산다(31.2%). 혼자 떨어진 신호 구조를 가졌다는 뜻으로 "
            "읽히는데, 모델이 하나뿐이라 확정 못 한다.")

    # ── 11. RQ3 (신규) ─────────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ3 — 날짜가 바뀌어도 되는가  ★ 이번에 새로 채운 칸",
           "1일차로 학습한 탐지기를 며칠 뒤에 그대로 쓴다")
    picture(s, "rq3", 2.9, 1.32, 7.5)
    table(s, [
        ["시리즈", "기준선(같은 날)", "전이 raw", "전이 z", "손실"],
        ["OpenAI sol 7일", "66.9%", "64.7%", "66.0%", "-2.3%p"],
        ["Gemini 7일", "71.7%", "70.7%", "70.4%", "-1.0%p"],
        ["Gemini 11일", "70.5%", "69.1%", "68.6%", "-1.4%p"],
    ], x=3.4, y=4.9, w=6.6, col_w=[1.9, 1.5, 1.1, 1.0, 1.1], size=11.5)
    callout(s, y=6.62, h=0.72, text="자료 설명 — 매일 같은 시각에 같은 140문항을 다시 찍었다. "
               "'모든 날에 3조건이 다 있는 문항' 으로만 평가한다. 안 그러면 날짜 효과인지 "
               "문항 효과인지 구분이 안 된다.")
    note(s, "RQ5 와 대비하면 의미가 분명해진다. 모델 간 전이는 raw 가 무너지고 z 가 살렸는데, "
            "날짜 간에는 raw ≈ z 다. 절대 눈금이 날이 바뀌어도 안 밀렸다는 뜻 — "
            "11일 동안 서빙 설정이 안 바뀌었다고 읽힌다.")

    # ── 12. RQ3 단서 ───────────────────────────────────────────────────
    s = blank(prs)
    header(s, "RQ3 — 같이 읽어야 할 단서 셋", "숫자 하나만 들고 나가면 안 되는 이유")
    bullets(s, [
        ("1. 감소 추세가 없다. 날짜 거리보다 '그날 서버 상태' 가 지배적이다.", 0, True),
        (1, "12-17 이 두 provider 에서 똑같이 낮다 (58.6% / 66.0%).", False),
        (1, "멀어서가 아니다 — 같은 날 안에서 재도 낮다.", False),
        "",
        ("2. 표본이 시리즈마다 크게 다르다.", 0, True),
        (1, "OpenAI 136문항(n=408) 대 Gemini 11일 33문항(n=99).", False),
        (1, "Gemini 는 무료 한도로 매일 다른 문항이 깎여 교집합이 녹았다.", False),
        (1, "1~2%p 차이는 n=99 에서 잡음과 구분되지 않는다. OpenAI 쪽이 더 믿을 만하다.", False),
        "",
        ("3. 11일은 '짧은 기간' 이다.", 0, True),
        (1, "모델 버전 교체·서빙 인프라 변경이 일어나면 결론이 달라질 수 있다.", False),
        (1, "이 결과는 '버전이 안 바뀐 구간에서는 안정하다' 까지만 말한다.", False),
    ], size=15)
    callout(s, "결론이 달라질 조건 — provider 가 모델 가중치나 서빙 설정을 바꾸는 시점을 "
               "건너뛰는 장기 측정. 그 구간에서도 유지되는지는 측정하지 않았다.")
    note(s, "12-23·12-24 OpenAI 캡처는 크레딧 소진으로 840콜 전부 거부됐다. "
            "성공 0건이라 분석에서 격리했다. 비용은 발생하지 않았다.")

    # ── 13. 방어 ───────────────────────────────────────────────────────
    s = blank(prs)
    header(s, "방어 — 패딩만으로는 못 막는다", "단일 채널 방어는 전부 무력")
    picture(s, "defense", 2.35, 1.38, 8.6)
    bullets(s, [
        "하향 바이트를 4KB 버킷으로 올려(= 패딩) 인접 단계 판별을 다시 쟀다. 우연 50%.",
        ("바이트는 죽지만 타이밍이 그대로 남는다 — 73~81%.", 0, True),
        "바이트와 타이밍을 동시에 막아야 한다. 방어 비용은 둘의 합이다.",
    ], y=5.3, size=13.5)
    callout(s, "역설 — 가장 많이 새는 OpenAI 가 바이트 방어는 가장 싸다(+1~11%). "
               "기저 응답이 18~20KB 로 커서 같은 절대 패딩의 상대 비용이 작다. "
               "적게 새는 Gemini 는 기저가 6KB 라 +36% 다. '얼마나 새나' 와 '막기 얼마나 비싼가' 는 다른 축.")
    note(s, "이 시뮬레이션은 바이트만 버킷으로 올린 것이다. 실제 패딩 구현은 TLS 레코드 "
            "경계·청크 분할 때문에 그대로 재현되지 않을 수 있다. 상한 추정으로 읽어야 한다.")

    # ── 14. 악성/정상 ──────────────────────────────────────────────────
    s = blank(prs)
    header(s, "확장 — 악성 프롬프트도 구별되는가",
           "deepset/prompt-injections 120문항 · gpt-6.1-terra · 720콜")
    picture(s, "pi", 0.9, 1.5, 6.0)
    bullets(s, [
        "설계",
        (1, "정상 60 · 공격 60. 길이를 맞추고 전부 200자로 패딩", False),
        (1, "결과: 레이블 간 up_bytes 중앙값 차이 0.0 바이트", False),
        "",
        ("결론 — 암호화 트래픽은 '공격 프롬프트인가' 를 못 읽는다.", 0, True),
        (1, "읽는 것은 '모델이 짧게 답했는가' 다.", False),
        (1, "정상 832~996자 대 공격 182~195자", False),
        (1, "거절률 2.2% 대 24.7%", False),
        (1, "추론 토큰은 차이가 아니다 (정상 80 대 공격 74)", False),
    ], x=7.3, y=1.6, w=5.4, size=13.5)
    callout(s, "자료 설명 — 세 번째 막대가 핵심이다. 응답 길이를 같은 구간끼리 맞춰 비교하면 "
               "51~58% 로 무너진다. 방어로는 약하지만(길이 패딩 하나로 끝난다), "
               "부채널로는 의미가 있다 — 관측자가 '거절당했다' 를 알 수 있다.")
    note(s, "한계: 영어 데이터셋이라 본 연구의 한국어 140문항과 직접 비교는 안 된다. "
            "공격 레이블 중 상당수가 모델을 전혀 자극하지 않는다. "
            "24.7% 는 하한이다 — 로그에 답 앞 80자만 남기므로.")

    # ── 15. 함정 관리 ──────────────────────────────────────────────────
    s = blank(prs)
    header(s, "스스로 깨뜨린 결과들", "폐기한 결과가 이 연구의 신뢰도다")
    table(s, [
        ["한때 주장", "무엇이 틀렸나", "어떻게 잡았나"],
        ["조기 탐지가 전체 창보다 정확하다",
         "설정 문자열(low/medium/high)이\n패킷 크기로 에코됐다",
         "--quantize 100 으로 버킷 흡수\n→ 역전 사라짐"],
        ["배수 법칙 순위상관 1.0",
         "같은 에코가 섞여 있었다",
         "누출 제거 후 ρ=0.94 로 정정"],
        ["OpenAI 는 서명을 안 보낸다",
         "보낸다. 2~3번 중복 전송",
         "서명 바이트 분해 재측정"],
        ["길이 통제가 공정한 비교다",
         "통제가 아니라 핸디캡이었다",
         "free_full arm 으로 재측정"],
        ["악성 프롬프트 거절률 0%",
         "정규식이 곧은 따옴표만 봐서\nI can't(U+2019)를 전부 놓쳤다",
         "정규화 후 재측정 → 24.7%"],
    ], x=0.7, y=1.6, w=11.9, col_w=[3.4, 4.3, 4.2], size=11.5)
    bullets(s, [
        ("누출 감사를 상설 절차로 뒀다 — 피처가 지목되면 (1) 그것만 남기고 재측정, "
         "(2) 그것만 빼고 재측정. 둘 다 돌려야 판정한다.", 0, True),
    ], y=5.9, size=13.5)
    callout(s, "자료 설명 — 같은 실수(설정값 에코)를 세 번 겪었다. "
               "그래서 양자화와 누출 감사가 기본 절차가 됐다.")
    note(s, "심사자가 가장 먼저 물을 것이 '그거 그냥 duration 재포장 아니냐' 와 "
            "'reasoning 이 아니라 provider fingerprint 아니냐' 다. Task A/C 분리가 그 답이다.")

    # ── 16. 한계 ───────────────────────────────────────────────────────
    s = blank(prs)
    header(s, "한계", "확인한 것과 확인하지 못한 것을 가른다")
    bullets(s, [
        ("확인한 것", 0, True),
        (1, "3 provider · 7 모델에서 추론 깊이가 암호문 밖으로 샌다", False),
        (1, "모델 간 차이를 예측하는 지표가 있다 (배수 법칙, 두 축 독립 확인)", False),
        (1, "11일 구간에서 날짜 안정성", False),
        (1, "단일 채널 방어의 무력함", False),
        "",
        ("확인하지 못한 것", 0, True),
        (1, "모델 버전 교체를 건너뛰는 장기 안정성", False),
        (1, "네트워크 축 — 전부 같은 서버·같은 회선에서 찍었다. 모바일·VPN·혼잡 미측정", False),
        (1, "인접 단계 해상도의 한계 — 양극은 결정적이나 인접은 모델에 따라 63~92%", False),
        (1, "Gemini 의 답 흔들림(33.3%)이 체급 탓인지 단계 설계 탓인지", False),
        (1, "실제 TLS 패딩 구현에서의 방어 효과 (시뮬레이션은 상한 추정)", False),
    ], size=15)
    callout(s, "네트워크 축이 RQ3 의 남은 절반이다. 날짜는 쟀고 네트워크는 못 쟀다.")
    note(s, "학교 게이트웨이(BAZE)는 연구 범위에서 제외했다. 그 결과 동기 (B) 의 "
            "구체적 근거가 '자기보고 검증' 하나만 남아 약해졌다.")

    # ── 17. 결론 ───────────────────────────────────────────────────────
    s = blank(prs)
    header(s, "결론과 다음 단계")
    bullets(s, [
        ("결론", 0, True),
        (1, "암호화는 내용을 가리지만 '얼마나 생각했는가' 는 못 가린다.", False),
        (1, "얼마나 새는지는 모델이 정하고, 그 양은 추론토큰 배수로 예측된다.", False),
        (1, "탐지기는 날짜에 강하고 모델에 약하다 — 공격자는 대상 모델별로 "
            "표본을 모아야 하지만, 라벨은 필요 없다.", False),
        (1, "방어하려면 바이트와 타이밍을 같이 막아야 한다.", False),
        "",
        ("다음", 0, True),
        (1, "네트워크 축 측정 (모바일·VPN·혼잡)", False),
        (1, "모델 버전 교체를 포함한 장기 날짜 측정", False),
        (1, "패딩 + 지터 결합 방어의 실제 비용 측정", False),
        (1, "상위 Gemini 모델 — 답 흔들림이 체급인지 단계 설계인지 가르기", False),
    ], size=16)
    callout(s, "저장소: github.com/cole0213/LLM_Encrypted_Traffic_Research  ·  "
               "분석 스크립트와 원시 로그 전부 공개")
    note(s, "질문 대비: '왜 RF 냐' → lda·gnb 로 바꿔도 순위 불변, 오히려 lda 가 높은 경우도 "
            "있다. 신호가 거의 선형이라 복잡한 모델이 필요 없다는 뜻이다.")

    path = OUT / "심규상_261226_암호화트래픽_연구총정리.pptx"
    prs.save(str(path))
    print("[완료]", path, "슬라이드", len(prs.slides.__iter__.__self__._sldIdLst))


if __name__ == "__main__":
    build()
