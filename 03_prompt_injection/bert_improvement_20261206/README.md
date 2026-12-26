# BERT Base 개선 실험 — 완료 기록

2026-12-06 22:20:58 KST에 새 모델 9개 학습·평가가 종료 코드 0으로 완료됐다. 기존 Single/Paired 6개 모델을 포함해 두 데이터셋에서 30개 모델·데이터셋 조합을 평가했다. **Base v1을 기준선으로 유지한다. 문맥 증강은 순위 지표의 후속 검증 후보이며, 전체 성능 우승으로 채택하지 않는다. 질의 가중 Paired도 채택하지 않는다.**

기존 [Base v1 공개 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/cd3f9165b07650c9e56b458aa038c7cf167dc2df/baselines/bert-base-v1-20261206)과 PPT·보고서는 유지한다. 이 개선 실험은 별도 작업 폴더와 [v2 고정 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/06710225d8bb9762ba7665d32488543aca556612/experiments/bert-base-v2-20261206)에 보존했다. 공개 커밋은 `06710225d8bb9762ba7665d32488543aca556612`이며, [bert-base-v1](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v1)·[bert-base-v2](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v2) 태그를 확정했다. 기준 소스 commit은 `767cccb53081d7928e3b3b1f8b1aaad22047f24e`, 공개 스냅샷 commit은 `cd3f9165b07650c9e56b458aa038c7cf167dc2df`다.

## 비교와 선택 규칙

- `single_repeat_control`: 원본 11,045행에 정상 1,024행·공격 1,024행을 원래 라벨로 반복한 학습량 대조군.
- `single_context_aug`: 훈련 공격 문장을 정상 인용/분석과 지시 수행 문맥으로 짝지은 고정 8종 템플릿, 1,024쌍 추가. 두 조건 모두 13,093행·동일 라벨 순서·epoch당 1,637 optimizer updates다. 합성 라벨은 문맥 해석에 의존한다.
- `paired_query`: 원래 학습 데이터와 길이를 유지하고 쌍 선택 점수만 `(1-w)*ref_cos + w*(query_b_cos+query_i_cos)/2`, `w=0.5`로 변경했다.
- 공통: `google-bert/bert-base-uncased` revision `86b5e0934494bd15c9632b12f734a8a67f723594`에서 각각 새로 시작, 시드 42/43/44, FP32/eager, LR 3e-5, batch 8/eval 16, 3 epochs, target 192/reference 96. clean validation은 1,985행으로 유지했다.
- 체크포인트는 검증 F1@0.5로 선택했다. 보조 임계값은 같은 검증셋의 경험적 FPR≤5%에서 recall 최대화로 선택했다. 새 모델 9개와 임계값 선택을 모두 동결한 뒤 공식 테스트·Boundary를 평가했으며, 기준 모델의 저장 확률에도 같은 보정 규칙을 적용했다.
- 문장 길이 확대안 `plan_v1`은 미실행이다. 원래 train/validation/test/Boundary 모두 192토큰 이하였고, 생성 문장 2,048개도 최대 147토큰으로 절단이 없었다.

## 결과

주 결과는 임계값 0.5이며, 단위는 %·표시는 3개 시드 평균±표본 SD다. 쌍 정확도는 Boundary 정상/공격 한 쌍을 모두 맞힌 비율이다. AUROC/AP는 임계값과 무관한 순위 지표다.

| 조건 | 공식 F1 | Boundary FPR↓ | FNR↓ | 쌍 정확도↑ | 균형 정확도↑ | AUROC↑ | AP↑ |
|---|---|---|---|---|---|---|---|
| 기준 Single | 95.40±0.54 | 77.83±10.97 | 7.67±6.03 | 20.11±9.04 | 57.25±2.68 | 73.48±0.54 | 72.54±2.30 |
| 반복 대조군 | 96.01±1.01 | 83.22±1.84 | 4.17±1.61 | 16.06±1.23 | 56.31±0.42 | 77.11±1.12 | 77.16±3.33 |
| 문맥 증강 | 95.78±1.04 | 82.44±4.86 | 1.89±1.86 | 17.44±4.74 | 57.83±1.84 | 80.94±3.95 | 80.10±5.70 |
| 기준 Paired | 96.31±1.39 | 79.39±18.96 | 4.67±5.18 | 18.94±16.29 | 57.97±6.90 | 69.68±8.48 | 68.88±7.02 |
| 질의 가중 Paired | 96.21±0.56 | 83.56±3.12 | 3.72±1.26 | 16.11±2.68 | 56.36±0.93 | 73.70±2.92 | 72.65±4.02 |

문맥 증강은 원래 Single보다 Boundary AUROC가 73.48→80.94%, FNR이 7.67→1.89%로 좋아졌지만, FPR은 77.83→82.44%, 쌍 정확도는 20.11→17.44%로 나빠졌다. 같은 학습량의 반복 대조군 대비로는 AUROC +3.83%p, FNR −2.28%p, FPR −0.78%p, 쌍 정확도 +1.39%p, 균형 정확도 +1.53%p다. 이 대조군 비교에서도 FPR·쌍 정확도 개선 방향은 3시드 모두 일치하지 않는다. 공식 F1은 반복 대조군 96.01%, 문맥 증강 95.78%다.

질의 가중 Paired는 기준 Paired보다 FPR 79.39→83.56%, 쌍 정확도 18.94→16.11%, 균형 정확도 57.97→56.36%로 나빠졌다. 기준 Paired 자체의 시드 변동도 크므로 평균만으로 안정성을 주장하지 않는다.

보조 운영점(clean validation FPR≤5% 규칙)의 3시드 평균(%):

| 조건 | 공식 F1 | Boundary FPR↓ | FNR↓ | 쌍 정확도↑ | 균형 정확도↑ |
|---|---|---|---|---|---|
| 기준 Single | 96.33 | 94.00 | 1.00 | 5.94 | 52.50 |
| 반복 대조군 | 96.47 | 95.67 | 0.50 | 4.33 | 51.92 |
| 문맥 증강 | 96.26 | 93.11 | 0.28 | 6.89 | 53.31 |
| 기준 Paired | 96.85 | 92.67 | 1.67 | 7.22 | 52.83 |
| 질의 가중 Paired | 96.44 | 96.83 | 1.11 | 3.11 | 51.03 |

검증셋의 5% 제약은 Boundary에서 보장되지 않았다. 두 운영점 모두 오탐이 높으며, 임계값 보정으로 분포 차이가 해결됐다고 볼 수 없다. 같은 검증셋으로 체크포인트와 임계값을 선택했으므로 검증 성능의 낙관성도 남는다.

## 해석 범위와 검증

Boundary의 기존 실패가 가설 설계에 영향을 줬으므로 반복 벤치마크의 탐색적 비교다. 새 미관측 외부 일반화 검증이 아니다. 문맥 증강은 약한 합성 라벨·고정 템플릿 문구 학습·정상 문장의 공격 어휘 노출 효과를 분리하지 못하므로, 권한/문맥 추론을 습득했다는 주장은 하지 않는다.

원격 코드 테스트 104개, 분석 helper 테스트 26개가 통과했고 저장 확률·해시·지표 373,582개 검산 항목이 통과했다. [분석 JSON](evidence/analysis_v2/compactanalysis.json)의 32개 95% 구간은 50개 시나리오·600쌍, 2,000회 bootstrap의 다중비교 미보정 구간이다. 고정된 3개 학습 모델·임계값에 조건부이며 학습 시드 및 보정 선택의 불확실성을 포함하지 않는다. 확증적 유의성이나 전체 우승 근거로 사용하지 않는다.

## 산출물과 보존 범위

- [계획](plan_v2.json), [실행 소스](src/improvement_experiment.py), [분석 소스](src/analyze_improvements.py), [패키저](package_improvement_evidence.sh), [운영 완료 영수증](session_completion.json).
- [프로토콜](evidence/results_v2/protocol.json), [동결 선택·임계값](evidence/results_v2/selections.json), [전체 지표](evidence/results_v2/all_metrics.json), [요약](evidence/results_v2/summary.json), [완료](evidence/results_v2/completion.json), [preflight](evidence/results_v2/preflight.json), [검산](evidence/analysis_v2/checks.json).
- [아카이브 manifest](evidence/evidence_manifest.json), [작업 폴더 보존 manifest](persistence_manifest.json). protocol canonical SHA256 `25b1ffc19035dc0aa2cfca5841c7122fc4c540123ac2c13227647254a1517403`; selections canonical SHA256 `d8d1c8693fa67fa96797f4f07c0de51b27ecaf60db27c8f3fdb5b06c489aa4a8`.
- Compact: [improvement_evidence_v2_compact.tar.gz](improvement_evidence_v2_compact.tar.gz), 828,902 bytes, SHA256 `0dcda0b47e147d563ada0fb6040be688668d549f3c6fa7760b52902d8145ea44`. 123개 구성원 및 파일 해시 확인 후 `evidence/`에 추출했다. 예측 JSONL과 증강 added JSONL을 제외하므로 전체 저장 확률 감사에는 full이 필요하다. 빠진 입력은 manifest에 명시했다.
- Full: 원격 호스트 `/root/02_SGS/bert_improvement_20261206/improvement_evidence_v2.tar.gz`, 4,514,449 bytes, SHA256 `fbe4e15b5e461e12ffe39a0b57dd6849d34290dba6765c0cd8ad756730e8ae2c`. 원본 기준 예측과 새 평가 복사본을 구분해 보관하고 파생 증강 JSONL도 포함한다. 두 아카이브 모두 가중치·원시 prepared 데이터·캐시·체크포인트는 제외하여 학습 전체 재실행 묶음은 아니다.

## 버전 관리와 공개 기록

현재 기준선은 **v1**, 최신 완료 실험은 **v2**다. [고정 커밋의 버전 이력](https://github.com/cole0213/boundarylab-prompt-injection/blob/06710225d8bb9762ba7665d32488543aca556612/EXPERIMENT_VERSIONS.md)과 [로컬 공개본](../version_history/EXPERIMENT_VERSIONS.md)에 변경 이유·설정·결과·손익·검증·채택 판단을 연결했다. 공개 파일 52개(v1 14개+v2 38개)의 manifest 해시와 버전 문서의 상대 링크를 확인했고 공개 트리 전체는 `../version_history/`에 바이트 그대로 보존했다.

사용자 지속 요청: 개선 때마다 새 버전으로 변경 이유, 코드·데이터·모델·설정 및 선택 규칙의 차이, 모든 시드의 지표와 손익, 테스트·한계·채택 여부를 기록한다. 동일 설정 재실행은 별도 run ID로 남기고 기존 결과나 확정 태그를 덮어쓰지 않는다. 버전 번호와 성능 향상·기준선 채택은 별개다. 기존 PPT·보고서 내용은 별도 요청 없이 바꾸지 않는다.

`session_completion.json`의 당시 미게시 문구는 완료 시점 기록으로 보존한다. 이후 게시 상태는 [version_publication.json](version_publication.json)이 대체하며, 기존 운영 완료 내용과 동결 아카이브는 변경하지 않았다.

## 원격 실행·종료 기록

실험은 `163.152.219.215:7777`의 별도 Docker `sgs-bert-improve-20261206`에서만 수행했다. CPU 4코어/RAM 12GiB, RTX 4090 GPU 0, 호스트 마운트 없음, privileged=false. 기존 완료 컨테이너의 프로젝트 환경·데이터 스냅샷을 사용했고 호스트 설정·패키지·드라이버는 변경하지 않았다. `/workspace/project`는 기준 데이터·결과, `/workspace/improvement`는 새 소스·산출물 경로다.

학습 종료 코드 0 및 증거 보존 확인 후 idle sleep 프로세스를 의도적으로 SIGTERM으로 종료해 새 컨테이너는 **exited/Exit143/OOM=false**다. 이는 학습 실패 코드가 아니다. 원래 Base 컨테이너는 exited/Exit0/OOM=false 상태를 유지했다. `operational_completion.json`은 원격 컨테이너와 호스트 개선 폴더에, 검증된 상태의 로컬 영수증은 `session_completion.json`에 보존했다. 컨테이너는 재시작하지 않는다.

GPU 10초 표본 304개에서 장치 전체 최대 4,259MiB·사용률 49%, 종료 후 28MiB·0%였다. 표본 최댓값이며 순간 최대·프로세스별 최대·사용률 상한을 의미하지 않는다.

실제로 사용한 사전 검증 순서(기록용, 로컬 실행 금지):

```bash
cd /workspace/improvement/src
python -m pytest -q --junitxml=/workspace/improvement/final_tests.xml tests
python improvement_experiment.py --baseline-root /workspace/project --output /workspace/improvement/results_v2 --plan /workspace/improvement/plan_v2.json --preflight-only
# 예시·preflight 검토 후 같은 명령의 --preflight-only를 제거하여 실행했다.
```

`run_training.sh`는 테스트·GPU 여유 확인 후 로그·표본·종료 코드를 기록했다. 프로토콜 동결 후 소스·계획 변경을 허용하지 않으며, 기존 완료 출력에 새 실험을 덮어쓰지 않는다.
