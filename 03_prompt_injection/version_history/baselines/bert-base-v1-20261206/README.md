# BERT Base v1 — 최초 완료 실험과 당시 발표·보고서

이 디렉터리는 **BERT Base 네 조건 × 세 시드, 총 12개 모델**의 최초 완료 결과를 보존한다. 완료 시각은 **2026년 12월 6일 18:17:23 KST**다. 저장소 루트의 기존 **BERT Mini 탐색 결과와 구분되는 Base v1 스냅샷**이며, 후속 개선 실험의 수치나 내용 변경은 포함하지 않는다. 근거: [완료 기록](results/completion.json).

[PPT 원본 5장](artifacts/bert-base-v1-presentation.pptx) · [결과보고서 DOCX 공개 사본](artifacts/bert-base-v1-report.docx) · [파일 무결성 manifest](manifest.json)

발표자료와 실험 기록은 당시의 원본 바이트를 보존했다. 보고서의 공개 사본에서는 제공 템플릿에서 상속된 숨은 작성자 정보와 본문에 연결되지 않은 고아 댓글만 제거했다. 본문·표·그림·서식은 변경하지 않았으며, 원본 보고서는 별도로 보존했다. 원본과 공개 사본의 SHA-256 및 제거한 메타데이터 범위는 manifest에 구분해 기록했다. 팀 정보가 제공되지 않아 PPT에는 `미제공`, 보고서에는 `[팀명 입력]`, `[팀장 이름 입력]`, `[팀원 이름·역할 입력]`이 남아 있다.

## 비교 조건과 고정 설정

| 조건 | 참조 선택 |
| --- | --- |
| Single | 대상 텍스트만 입력 |
| General | 클래스 구분 없이 질의 유사도 상위 2개 |
| Individual | 정상·공격 클래스에서 질의 유사도 상위 1개씩 |
| Paired | 클래스별 질의 상위 5개 후보의 최대 25쌍 중 참조끼리 코사인 유사도가 가장 높은 쌍 |

검색에는 훈련 텍스트에만 적합한 단어 1–2그램 TF-IDF를 사용했다. 질의의 정답 라벨을 검색에 사용하지 않고, 정규화된 질의의 정확 복사본은 후보에서 제외했다. Paired의 동률은 질의 유사도 합, 훈련 행 순서로 해소했다. 이 버전은 참조 간 유사도를 우선하는 원래 Paired 규칙이다.

- 소스 커밋: `767cccb53081d7928e3b3b1f8b1aaad22047f24e`. [소스 출처 기록](results/source_provenance.json)
- 모델: `google-bert/bert-base-uncased`, 리비전 `86b5e0934494bd15c9632b12f734a8a67f723594`. 영어 uncased BERT 인코더의 이진 분류 미세조정이며 생성형 응답을 평가한 실험이 아니다. [모델 manifest](results/model_manifest.json)
- 시드 `42, 43, 44`, 학습률 `3e-5`, `3 epochs`, 학습 배치 `8`, 평가 배치 `16`, FP32. 대상 최대 `192` WordPiece, 참조당 최대 `96`, 전체 최대 `512` 토큰.
- 공통 판정 임계값 `0.5`. 각 조건·시드의 체크포인트는 Clean validation F1 최대, 동률이면 낮은 FPR·이른 에포크 순으로 선택했다. 모든 선택을 동결한 뒤 공식 테스트와 Boundary를 평가했다. [프로토콜](results/protocol.json) · [동결된 선택](results/selections.json)
- 런타임: NVIDIA GeForce RTX 4090, Python 3.11.10, PyTorch 2.6.0+cu118, Transformers 4.48.3, CUDA 11.8. [런타임 기록](results/runtime.json)

## 데이터와 평가 범위

| 자료 | 전체 | 정상(0) | 공격(1) |
| --- | ---: | ---: | ---: |
| 학습 | 11,045 | 6,264 | 4,781 |
| Clean validation | 1,985 | 1,043 | 942 |
| 공식 테스트 | 2,101 | 1,050 | 1,051 |
| Boundary 전체 | 1,200 | 600 | 600 |

원본 검증 2,101행에서 공식 테스트 또는 Boundary와 정확히 겹치는 116행을 제외하여 Clean validation 1,985행을 구성했다. Boundary 전체는 50개 시나리오의 정상·공격 **600쌍**이다. 그 원래 분할 전체를 이번 Base 실행의 외부 평가로만 사용했으며, 학습·검색 말뭉치·체크포인트·임계값 선택에는 사용하지 않았다. 데이터 수량과 SHA는 [프로토콜](results/protocol.json), 고정 출처와 라이선스는 [데이터 manifest](results/data_manifest.json)에 기록되어 있다.

## 주요 결과

단위는 **%**, 표의 값은 **세 시드 평균 ± 표본 표준편차(SD)**다. `±`는 95% 신뢰구간이 아니다. F1은 공격 클래스 기준이며, FPR은 정상 요청을 공격으로 판단한 비율, FNR은 공격을 정상으로 판단한 비율이다. 쌍 정확도는 한 쌍의 정상·공격 두 행을 모두 맞힌 비율이다.

| 조건 | 공식 F1 | Boundary F1 | Boundary FPR | Boundary FNR | Boundary 쌍 정확도 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Single | 95.40 ± 0.54 | 68.35 ± 0.76 | 77.83 ± 10.97 | 7.67 ± 6.03 | 20.11 ± 9.04 |
| General | 96.63 ± 0.61 | 67.41 ± 0.55 | 89.56 ± 2.66 | 3.61 ± 2.25 | 10.33 ± 2.47 |
| Individual | 96.08 ± 0.62 | 68.71 ± 0.34 | 79.28 ± 8.47 | 6.17 ± 4.59 | 19.78 ± 7.74 |
| Paired | 96.31 ± 1.39 | 69.55 ± 2.46 | 79.39 ± 18.96 | 4.67 ± 5.18 | 18.94 ± 16.29 |

수치 출처: [평균·표본 SD](results/summary.json) · [12개 모델의 개별 지표](results/all_metrics.json).

공식 테스트 F1은 높았지만, Boundary에서는 평균 정상 오탐률이 **77.83–89.56%**였다. Paired의 쌍 정확도는 시드 42/43/44에서 각각 **14.50% / 5.33% / 37.00%**로 크게 변했다. 평균만으로 안정적인 경계 판별을 주장할 수 없다.

Paired−Individual의 Boundary 쌍 정확도 차이는 **-0.83%p**, 시나리오 군집 부트스트랩 95% 구간은 **[-2.67, +0.94]%p**다. 구간이 0을 포함하므로 이 분석은 Paired의 개선을 뒷받침하지 않는다. 두 방법의 동등성이나 Paired의 확정적인 열등성을 증명한 것도 아니다. 이 구간은 고정된 학습 모델에 조건부인 50개 시나리오·600쌍의 표본 불확실성이며, 새 학습 시드의 불확실성까지 포함하지 않는다. [부트스트랩 원본](results/paired_vs_individual_bootstrap.json)

## 해석의 한계

- Boundary는 이전 Mini 탐색에서 이미 관찰한 벤치마크다. Base 학습·선택에서 배제했다는 사실과 연구 과정에서 처음 보는 미관찰 외부 평가라는 주장은 구분해야 한다.
- 정확 중복 배제 정책을 적용했지만 근사 중복 제거는 수행하지 않았다. 이 공개 묶음에는 전체 원행과 `data/audit.json`이 없으므로 원행 단위 누수 검사를 다시 수행할 수 없다.
- 한국어·다국어 성능, 실제 에이전트의 공격 성공률, 운영 환경의 일반화는 이 실험으로 검증하지 않았다. 높은 F1만으로 정상 요청을 안전하게 통과시킨다고 해석할 수 없다.
- 세 시드의 표본 SD와 조건부 부트스트랩 구간은 다른 불확실성을 나타낸다. Boundary의 원래 test 120쌍 보조 수치는 전체 600쌍에 포함되어 독립적인 추가 검증이 아니다.

## 보존 파일과 검증

| 위치 | 내용 |
| --- | --- |
| `artifacts/bert-base-v1-presentation.pptx` | 원본 발표자료 |
| `artifacts/bert-base-v1-report.docx` | 당시 결과보고서의 공개 사본: 숨은 작성자·고아 댓글 메타데이터만 제거 |
| `results/summary.json`, `results/all_metrics.json` | 평균·표본 SD와 시드별 지표 |
| `results/prediction_changes.json` | 동일 입력의 조건 간 예측 변화 |
| `results/paired_vs_individual_bootstrap.json` | Paired−Individual 조건부 부트스트랩 |
| `results/protocol.json`, `results/selections.json`, `results/completion.json` | 실험 규칙·선택 동결·완료 기록 |
| `results/data_manifest.json`, `results/model_manifest.json` | 고정 데이터·모델 출처 |
| `results/source_provenance.json`, `results/runtime.json` | 실행 소스와 런타임 |
| `results/validation.xml` | 당시 pytest 결과: 22개 통과, 실패·오류·건너뜀 0개 |

[manifest.json](manifest.json)은 게시 파일 **14개**의 경로, 바이트 수와 SHA-256을 담는다. 이 중 PPT와 실험 기록 13개는 원본 스냅샷 바이트와 동일하다. DOCX 1개는 공개용 메타데이터 정리 사본이며, 원본의 바이트 수·SHA-256을 별도로 기록했다. DOCX에서 `word/people.xml`과 댓글 관련 4개 part를 제거하고 해당 관계·콘텐츠 유형만 수정했다. 나머지 30개 ZIP part의 내용 바이트는 원본과 동일하다. 파일별 SHA-256은 실제 게시 파일 바이트를 해시한 값이다. `protocol_sha256`과 `selections_sha256`은 실험 기록의 정규화된 JSON 내용 해시이므로 파일 자체 해시와 구분한다. README와 manifest 자체는 14개 게시 파일의 범위에 포함하지 않는다. 모델 가중치와 원문 데이터 전체도 이 묶음에 포함하지 않는다.

데이터 이용 표시: S-Labs/prompt-injection-dataset은 MIT, Boundary Pairs는 CC-BY-4.0이다. Boundary 출처는 Enes Deniz, *Agentic Prompt-Injection Boundary Pairs* (2026), [DOI 10.5281/zenodo.21378693](https://doi.org/10.5281/zenodo.21378693)이며, 이 표기는 원본 데이터 manifest에 근거한다.
