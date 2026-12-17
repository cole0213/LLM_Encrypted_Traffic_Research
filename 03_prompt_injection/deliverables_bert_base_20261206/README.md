# BERT Base 비교 실험 발표·보고서

- 실험: `experiment/bert-base-comparison`, commit `767cccb53081d7928e3b3b1f8b1aaad22047f24e`.
- 모델: `google-bert/bert-base-uncased` (BERT Base).
- 원격 실행: `163.152.219.215:7777`, Docker `sgs-bert-base-767cccb`.
- 2026-12-06 18:17:23 KST 완료, 18:50 완료 검증. 4조건 × 3시드 = 12모델, 종료 코드 0.
- 로컬에서는 문서·슬라이드 작성과 기존 결과 검증만 수행했다.

## 제출 자료

- `BERT_Base_프롬프트인젝션_발표.pptx`: 5장, 약 5분 발표자 노트, 편집 가능한 표 2개와 차트 2개. PowerPoint 16에서 읽기 전용 열기·전 슬라이드 렌더 검수 완료.
- `BERT_Base_프롬프트_인젝션_탐지_결과보고서.docx`: 제공된 Word 예시의 형식에 맞춘 10쪽 보고서. 표 9개·그래프 4개·각주 4개. Word 전 페이지 렌더 검수 완료.
- 팀명·팀장·팀원별 이름과 역할은 미제공 상태이므로 제출 전에 입력해야 한다. 예시 보고서의 이름과 연구 결과는 사용하지 않았다.

## 주요 해석

공식 테스트의 조건별 평균 F1은 95.40–96.63%이나 Boundary의 정상 오탐률은 77.83–89.56%다. Paired의 Boundary 쌍 정확도는 18.94%, Individual은 19.78%다. Paired−Individual 차이는 −0.83%p, 시나리오 부트스트랩 95% CI는 [−2.67,+0.94]%p로 개선 근거를 확보하지 못했다. 이는 동등성 증명이 아니며 CI는 학습 모델을 고정한 조건부 추론으로 시드 불확실성을 포함하지 않는다.

## 검증 근거

`evidence.tar.gz`에는 완료 상태, 설정·선택 파일, 요약 결과, 소스·로그·GPU 표본 기록을 보관했다. 전체 체크포인트와 문장별 원시 예측은 이 경량 증거 묶음에 포함되지 않는다. 원격 컨테이너의 `/workspace/project/results_bert_base/`에 원본을 보존한다. 중지된 컨테이너를 `docker start`하면 실행기가 다시 실행될 수 있으므로 결과 회수에는 `docker cp`를 사용한다.

`independent_results_audit.json`은 결과 산술·해시·소스 대조 817개 항목, `report_qa.json`은 보고서 108개 성능표 셀 및 페이지 검수, `presentation_validation.json`과 `presentation_native_validation.json`은 PPT 구조·편집 가능 차트·PowerPoint 열기 검수 기록이다. 검수 JSON의 로컬 작업 경로는 작성 당시의 경로다.