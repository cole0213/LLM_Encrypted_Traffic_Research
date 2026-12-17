# 프롬프트 인젝션 BERT Base 개선

## 핵심 요약
2026-12-06 22:20:58 KST에 후속 9모델과 기준 6모델의 비교·검산을 완료했다. 문맥 증강은 Boundary 순위 지표와 미탐을 개선했지만 원래 Single보다 오탐과 쌍 정확도가 나빠져 전체 우승으로 채택하지 않는다. Base v1과 기존 PPT·보고서는 유지하며, 개선 실험은 v2 커밋 `06710225`·`bert-base-v2` 태그로 게시했다.

## 기록
### 학습량 대조군을 포함한 비교  <!-- (2026-12-06) -->
- 기준: [[프롬프트 인젝션 BERT Base 비교]]의 소스 commit `767cccb53081d7928e3b3b1f8b1aaad22047f24e`. 동일한 고정 BERT Base에서 새로 시작, 시드 42/43/44, FP32, LR 3e-5, batch 8/eval 16, 3 epochs.
- 반복 대조군과 문맥 증강 모두 원본 11,045행에 정상/공격 각 1,024행을 추가했다. 전자는 원래 라벨로 반복, 후자는 같은 훈련 공격 문장을 인용/분석 대 지시 수행의 고정 8개 템플릿으로 짝지었다. 둘 다 13,093행·epoch당 1,637 updates다.
- 질의 가중 Paired는 쌍 선택 점수를 `(1-w)*ref_cos+w*(query_b_cos+query_i_cos)/2`, `w=0.5`로 변경했다. 원래 학습 데이터·입력 길이는 유지했다.
- 길이 확대안은 미실행이다. 원래 모든 대상 문장이 192토큰 이하여서 입력이 변하지 않았다. 보강 문장도 최대 147토큰으로 절단이 없었다.
- clean validation 1,985행만으로 F1@0.5 체크포인트와 보조 FPR≤5% 임계값을 선택하고 모두 동결한 뒤 두 테스트셋을 평가했다. 기준 모델에도 같은 보정 규칙을 적용했다.

### 최종 결과와 결정  <!-- (2026-12-06) -->
아래는 임계값 0.5, 세 시드 평균(%)이다. 표본 SD와 시드별 결과는 작업 폴더 JSON에 있다.

| 조건 | 공식 F1 | Boundary FPR↓ | FNR↓ | 쌍 정확도↑ | 균형 정확도↑ |
|---|---|---|---|---|---|
| 기준 Single | 95.40 | 77.83 | 7.67 | 20.11 | 57.25 |
| 반복 대조군 | 96.01 | 83.22 | 4.17 | 16.06 | 56.31 |
| 문맥 증강 | 95.78 | 82.44 | 1.89 | 17.44 | 57.83 |
| 기준 Paired | 96.31 | 79.39 | 4.67 | 18.94 | 57.97 |
| 질의 가중 Paired | 96.21 | 83.56 | 3.72 | 16.11 | 56.36 |

- 문맥 증강의 Boundary AUROC는 기준 Single 73.48→80.94%, FNR은 7.67→1.89%로 좋아졌다. 반면 FPR 77.83→82.44%, 쌍 정확도 20.11→17.44%로 나빠져 순위 지표의 후속 검증 후보로만 보존한다.
- 반복 대조군 대비 문맥 증강: AUROC +3.83%p, FNR −2.28%p, FPR −0.78%p, 쌍 정확도 +1.39%p, 균형 정확도 +1.53%p. FPR·쌍 정확도 방향은 시드마다 달랐고 공식 F1도 96.01→95.78%였다. 학습량 증가만의 효과와 분리해 본 결과다.
- 질의 가중 Paired는 기준 Paired 대비 FPR +4.17%p·쌍 정확도 −2.83%p로 채택하지 않는다. 기준 Paired의 큰 시드 변동도 함께 해석한다.
- 보조 검증 FPR≤5% 규칙을 적용해도 Boundary FPR은 기준 Single 94.00%, 반복 대조군 95.67%, 문맥 증강 93.11%, 기준 Paired 92.67%, 질의 가중 96.83%였다. 검증셋의 제약이 외부 분포로 전이되지 않았다.
- 이미 본 Boundary가 가설 설계에 영향을 준 반복 벤치마크이며 새 외부 일반화 증거가 아니다. 합성 약한 라벨·템플릿 문구·공격 어휘 노출을 분리하지 못한다. 동일 검증셋으로 epoch와 임계값을 정한 선택 불확실성도 남는다.
- 50시나리오/600쌍 bootstrap의 32개 95% 구간은 다중비교 미보정이며 고정 모델·임계값 조건부다. 시드·보정 선택 불확실성을 포함하지 않아 확증적 유의성이나 전체 우승으로 해석하지 않는다.

### 검증·보존·운영 종료  <!-- (2026-12-06) -->
- 학습 exit 0, 새 9모델+기준 6모델×2데이터셋=30평가. 원격 코드 테스트 104개·분석 helper 테스트 26개와 저장 확률/해시/지표 검산 373,582항목 통과.
- 관련 파일: `03_prompt_injection/bert_improvement_20261206/README.md`, `plan_v2.json`, `src/`, `evidence/results_v2/summary.json`, `evidence/analysis_v2/compactanalysis.json`, `session_completion.json`, `persistence_manifest.json`. README에 상세 지표·아카이브 해시·재현 경로를 기록했다.
- Compact 828,902 bytes는 작업 폴더와 로컬에 보존, SHA256 `0dcda0b47e147d563ada0fb6040be688668d549f3c6fa7760b52902d8145ea44`. 예측·증강 JSONL이 생략돼 전체 감사에는 원격 full이 필요하다. Full 4,514,449 bytes는 원격 `/root/02_SGS/bert_improvement_20261206/`에 보존, SHA256 `fbe4e15b5e461e12ffe39a0b57dd6849d34290dba6765c0cd8ad756730e8ae2c`. 가중치·원시 데이터·캐시는 두 압축본 모두 제외한다.
- 별도 원격 Docker에서만 실험했다. 학습·증거 확인 뒤 새 컨테이너 idle sleep을 의도적으로 종료해 exited/Exit143/OOM=false다. 학습 exit 0과 구분한다. 기존 Base 컨테이너 exited/Exit0/OOM=false는 유지했고 재시작하지 않는다. 원격 `operational_completion.json`과 로컬 영수증에 운영 상태를 남겼다.
- GPU 10초 표본 304개에서 장치 전체 최대 4,259MiB·49%, 종료 후 28MiB·0%. 순간 최대나 프로세스별 최대는 아니다. 로컬 실험·환경 설치 및 서버 호스트 설정 변경은 하지 않았다.
- [[프롬프트 인젝션 BERT Base 비교]]의 v1 공개 스냅샷은 유지하며 후속 v2도 별도 디렉터리·태그로 게시했다. 개선 결과로 기존 발표자료·결과보고서를 수정하거나 기준선을 교체하지 않는다. 관련: [[02_SGS]].

### 공개 버전과 이후 기록 원칙  <!-- (2026-12-06) -->
- [v1 고정 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/cd3f9165b07650c9e56b458aa038c7cf167dc2df/baselines/bert-base-v1-20261206)·[bert-base-v1](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v1) → `cd3f9165b07650c9e56b458aa038c7cf167dc2df`. [v2 고정 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/06710225d8bb9762ba7665d32488543aca556612/experiments/bert-base-v2-20261206)·[bert-base-v2](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v2) → `06710225d8bb9762ba7665d32488543aca556612`. 기준선은 v1, 최신 완료는 v2이며 공개가 채택을 뜻하지 않는다.
- [변경 이력 문서](https://github.com/cole0213/boundarylab-prompt-injection/blob/06710225d8bb9762ba7665d32488543aca556612/EXPERIMENT_VERSIONS.md), `03_prompt_injection/version_history/EXPERIMENT_VERSIONS.md`·`experiment_versions.json`에 비교를 보존했다. 공개 트리 복사본의 52개 manifest 파일(v1 14개+v2 38개) 해시를 확인했다.
- 사용자 지속 요청: 개선마다 버전, 바꾼 내용·이유, 설정·데이터/모델 리비전, 전체 시드 지표·손익, 검증·한계·채택 여부를 기록한다. 동일 설정 재실행은 별도 run ID, 확정 결과·태그는 덮어쓰지 않는다. 기존 보고서·PPT 수정은 별도 요청 때만 한다.
- `bert_improvement_20261206/version_publication.json`이 이전 `session_completion.json`의 미게시 상태를 대체한다. 이전 영수증과 아카이브는 당시 기록 그대로 보존한다.

## 다음 할 일
- [ ] 별도 후속 실험 시 새 독립 외부 데이터와 운영상 허용할 FPR/FNR 기준을 먼저 정하기.
- [ ] 합성 문맥 라벨의 타당성을 사람 검토하고, 템플릿 문구 효과를 분리하는 비교 설계하기.
