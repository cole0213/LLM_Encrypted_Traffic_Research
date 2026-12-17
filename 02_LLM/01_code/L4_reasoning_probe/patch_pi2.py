# -*- coding: utf-8 -*-
"""악성/정상 프롬프트 실험 패치 2단계 (2026-12-14).

무엇을: openai_capture_run_strict.py 에
  --qtextfile  문항 텍스트를 JSON 으로 직접 주입 (내장 리스트 번호 선택을 우회)
  --system     모든 콜에 붙는 시스템 프롬프트
  로그에 label 기록
왜: 기존 --qfile 은 내장 QUESTIONS 의 '번호'만 고른다. 외부 데이터셋 문장을 넣을 길이 없다.
"""
from pathlib import Path
import shutil

p = Path("/root/02_SGS/02_LLM/01_code/L4_reasoning_probe/openai_capture_run_strict.py")
s = p.read_text(encoding="utf-8")

def rep(old, new):
    global s
    n = s.count(old)
    if n != 1:
        raise SystemExit(f"패턴 {n}번 매칭(1이어야 함)\n--- {old[:100]!r}")
    s = s.replace(old, new)

# 1) 인자 추가
rep('''    ap.add_argument("--qfile", default="",''',
'''    ap.add_argument("--qtextfile", default="",
                    help="문항 '텍스트'를 직접 주는 JSON. --qset/--qfile/--sample 을 모두 무시한다. "
                         "형식: {\\"questions\\":[...], \\"families\\":[...], \\"labels\\":[...]}. "
                         "families 는 질문족 교차검증의 클러스터 키라 반드시 필요하고, "
                         "labels 는 로그에 그대로 실려 분석이 정답지로 쓴다(없으면 null)")
    ap.add_argument("--system", default="",
                    help="모든 콜에 동일하게 붙는 시스템 프롬프트. 콜마다 같으므로 요청 바이트는 "
                         "상수만큼만 커지고 조건·라벨과 상관이 생기지 않는다")
    ap.add_argument("--qfile", default="",''')

# 2) 문항 주입
rep('''    qs, fams, keep = select_questions(args, qset)''',
'''    qs, fams, keep = select_questions(args, qset)
    # --qtextfile 은 위 선별 결과를 통째로 갈아끼운다. 내장 문항 리스트가 아니라
    # 외부 데이터셋 문장을 쓰는 실험(악성/정상 프롬프트)을 위한 경로다.
    # keep(원본 번호)은 주입 리스트 안에서의 위치로 둔다 — 되짚을 원본 리스트가 따로 없다.
    qlabels = [None] * len(qs)
    if args.qtextfile:
        spec = json.loads(Path(args.qtextfile).read_text(encoding="utf-8"))
        qs = spec["questions"]
        fams = spec.get("families") or [f"inj_{i:04d}" for i in range(len(qs))]
        qlabels = spec.get("labels") or [None] * len(qs)
        if not (len(qs) == len(fams) == len(qlabels)):
            raise SystemExit("--qtextfile: questions/families/labels 길이가 다르다")
        keep = list(range(len(qs)))
        print(f"문항 주입: {args.qtextfile} -> {len(qs)}문항 "
              f"(라벨 분포: {dict((v, qlabels.count(v)) for v in sorted(set(qlabels), key=str))})")''')

# 3) run_one 에 시스템 프롬프트 전달
rep('''                m = run_one(client, args.model, qs[qi], effort, pad,
                            instr=instr, max_tok=max(max_tok, args.max_tok),
                            include_usage=not args.no_usage,
                            api=api); m["error"] = None''',
'''                m = run_one(client, args.model, qs[qi], effort, pad,
                            instr=instr, max_tok=max(max_tok, args.max_tok),
                            include_usage=not args.no_usage,
                            api=api, system=args.system or None); m["error"] = None''')

# 4) 로그에 라벨
rep('''                      "family": fams[qi], "qset": args.qset,''',
'''                      "family": fams[qi], "qset": args.qset,
                      # 악성/정상 라벨. --qtextfile 을 안 쓰면 None 이라 기존 분석은 무시한다.
                      "label": qlabels[qi],''')

shutil.copy(p, str(p) + ".bak_pi2")
p.write_text(s, encoding="utf-8", newline="\n")
print("[완료] 2단계 패치 4곳")
