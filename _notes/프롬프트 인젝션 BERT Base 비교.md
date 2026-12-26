# 프롬프트 인젝션 BERT Base 비교

## 핵심 요약
experiment/bert-base-comparison의 소스 commit 767cccb5로 실행한 BERT Base 12모델은 2026-12-06 18:17:23 KST에 정상 완료했다. 공식 테스트 F1은 95.40–96.63%이나 Boundary 오탐률은 77.83–89.56%이며, 쌍 검색의 쌍 정확도 개선 근거는 확보하지 못했다. 5장 PPT·10쪽 보고서를 작성·검수했고 팀 정보는 미입력이다.
Base v1 결과와 제출 자료는 공개 commit cd3f9165의 별도 스냅샷으로 동결했다. 후속 비교는 2026-12-06 22:20:58 KST에 완료했으며 [[프롬프트 인젝션 BERT Base 개선]]에 분리했다. 문맥 증강의 순위 지표 개선과 오탐·쌍 정확도 악화가 함께 나타나 Base v1을 유지하고, 기존 PPT·보고서에는 후속 결과를 반영하지 않는다.

## 기록
### 새 서버에서 브랜치 원본 실행  <!-- (2026-12-06) -->
- 요청 브랜치: cole0213/boundarylab-prompt-injection의 experiment/bert-base-comparison.
- 고정 소스 commit: 767cccb53081d7928e3b3b1f8b1aaad22047f24e.
- 서버: root@163.152.219.215:7777, hostname=nmlab215. Orca Terminal 1의 SSH 세션으로 제어한다.
- GPU 사전 점검: RTX 4090 24GB(24564MiB), VRAM 28MiB, 사용률 0%, 다른 compute 프로세스 없음. RAM 약 29GiB available, 디스크 419GB available.
- 새 컨테이너: sgs-bert-base-767cccb. 기존 pytorch/pytorch:2.5.1-cuda12.1-cudnn9-devel 이미지에서 생성 후 컨테이너 안에서 requirements-experiment.txt 고정 버전 설치.
- Docker 설정 검증: GPU 0, CPU 4코어, RAM 12GiB, shm 1GiB, mounts=[], privileged=false, 재시작 정책 no. 호스트·기존 컨테이너는 변경하지 않았다. 커널이 swap limit을 지원하지 않아 swap 상한은 적용되지 않았으나 RAM 제한은 적용됨.
- 모델: google-bert/bert-base-uncased, revision 86b5e0934494bd15c9632b12f734a8a67f723594. Mini가 아님.
- 브랜치 원본 설정: FP32/eager attention, train batch 8 / eval batch 16, LR 3e-5, 3 epochs, seeds 42/43/44. 조건 single/general/individual/paired 각 3개, 총 12모델. 이전 로컬 AMP/gradient accumulation 변형을 섞지 않았다.
- 실행 상태: 2026-12-06 17:17 KST경 학습 시작, 18:17:23 KST 전체 완료. Python 3.11.10, torch 2.6.0+cu118, transformers 4.48.3, CUDA 11.8 확인. 원격 Docker에서 22개 테스트가 4.26초에 통과했다. 12모델 각각 3 epochs를 마쳤고 모든 평가가 정상 종료했다. 프로토콜 기록부터 완료까지 약 60분 15초가 소요됐다.
- GPU 기록: 10초 간격 장치 전체 표본 364개에서 최대 VRAM 5675MiB, 최대 사용률 54%. 이는 표본 최댓값이며 프로세스별 실시간 최대치가 아니다. 완료 확인 때 VRAM 28MiB, 사용률 0%. GPU 0 지정은 사용률 상한이나 독점 예약이 아니다.
- protocol SHA256: f6fe8028821c2f720d6deb9480de53850918b0ed7f0eef12ab9e13251f226d0c.
- 결과: 컨테이너 /workspace/project/results_bert_base/. 로그 /workspace/run.log, GPU 사용량 /workspace/gpu.csv, 종료 코드 /workspace/exit_code.
- 완료 검증: 컨테이너 exited, ExitCode=0, OOMKilled=false. completion.json 12모델/4조건, protocol/selections SHA 일치, Base 모델/revision 및 시드/임계값/주요 산출물 확인. selections SHA256=00d682d6d2b48527420df4725626ab37bea75b9f5db9390cbf9520bcc8998afc. 산술·해시·소스 대조 817항목 통과.
- 런처: 03_prompt_injection/launch_bert_base_215.sh 및 run_bert_base_215_container.sh. 로컬은 파일 작성만 했고 실험은 실행하지 않았다.
- 서버에서 로그: docker logs -f sgs-bert-base-767cccb. Docker 컨테이너를 삭제하지 않아 종료 후에도 로그와 결과가 남는다.
- 관련: [[02_SGS]]

### 완료 결과와 제출 자료  <!-- (2026-12-06) -->
- Paired−Individual Boundary 쌍 정확도 차이 −0.83%p, 시나리오 부트스트랩 95% CI [−2.67,+0.94]%p. CI는 학습된 모델 조건부이며 시드 불확실성은 포함하지 않는다. 개선 근거 부족이며 동등성 증명이 아니다.
- Paired의 쌍 정확도 평균 18.94%, 시드별 14.50/5.33/37.00%로 변동이 크다. 공식 테스트의 높은 F1만으로 실용성을 판단하지 않는다.
- 자료 폴더: `03_prompt_injection/deliverables_bert_base_20261206/`. 5장 PPT(약 5분 발표자 노트, native 표·그래프), 10쪽 DOCX(표 9·그림 4·각주 4), 증거 아카이브와 검수 JSON을 보관했다. 팀명·팀장·팀원별 역할은 사용자 정보가 없어 입력란으로 유지했다.
- 증거 아카이브 SHA256: 767106c800c99414627ced6e726e15632d6222b7896fc7adca24b68983dc7f2d. 원격·로컬 전송 해시가 일치한다. 전체 체크포인트와 원시 예측은 중지된 원격 컨테이너에 보존했다.
- 기존 Mini 단계에서도 Boundary를 확인했으므로 새 미관측 외부 검증 또는 모델 크기만의 공정한 비교로 주장하지 않는다.
- 컨테이너는 재시작하지 않는다. 추가 회수에는 `docker cp`를 사용한다.
### Base v1 공개 스냅샷과 후속 실험 분리  <!-- (2026-12-06) -->
- 저장소: cole0213/boundarylab-prompt-injection, 브랜치 experiment/bert-base-comparison. 실험 소스 commit은 `767cccb53081d7928e3b3b1f8b1aaad22047f24e`, 공개 스냅샷 commit은 `cd3f9165b07650c9e56b458aa038c7cf167dc2df`로 역할이 다르다.
- [Base v1 고정 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/cd3f9165b07650c9e56b458aa038c7cf167dc2df/baselines/bert-base-v1-20261206) — `baselines/bert-base-v1-20261206/`. 저장소 루트의 기존 Mini 결과와 구분해 보존한다.
- 공개 묶음은 원본 스냅샷 14개 중 13개가 바이트 단위로 동일하다. 공개용 DOCX만 상속된 사용자 정보와 본문에 연결되지 않은 주석 메타데이터를 제거했으며, 본문 관련 30개 패키지 파트는 원본과 동일하다. 발표자료·보고서 본문을 개선 실험 결과로 수정한 것은 아니다.
- 공개용 DOCX: `artifacts/bert-base-v1-report.docx`, SHA256 `1145b13da0b9c3554876de6e9fa509bfde04444142dad3f5f5781e86d883142b`.
- 로컬 원본 DOCX는 그대로 보존했다. 원본 SHA256 `ad981403ec212a1c6d4b83a8008f30d9ca653d6730e16f632a1b93595dc0880f`. 공개본과 해시가 다른 이유는 위 메타데이터 정리다. 팀 정보의 미입력 상태도 유지한다.
- [공개 manifest](https://github.com/cole0213/boundarylab-prompt-injection/blob/cd3f9165b07650c9e56b458aa038c7cf167dc2df/baselines/bert-base-v1-20261206/manifest.json)에 파일별 해시·크기와 원본/공개본 구분을 기록했다.
- 후속 9모델 비교와 검산을 2026-12-06 22:20:58 KST 완료했다. 결과·한계·보존 경로는 [[프롬프트 인젝션 BERT Base 개선]]에 기록했다. 문맥 증강은 순위 지표의 후속 검증 후보이며 전체 우승으로 채택하지 않고, 질의 가중 Paired도 채택하지 않는다. Base v1·기존 제출 자료를 유지하며 개선 실험은 [v2 고정 스냅샷](https://github.com/cole0213/boundarylab-prompt-injection/tree/06710225d8bb9762ba7665d32488543aca556612/experiments/bert-base-v2-20261206)·[bert-base-v2](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v2)로 공개했다. 같은 Boundary를 다시 확인한 탐색적 평가다.
- 확정 태그: [bert-base-v1](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v1) → `cd3f9165b07650c9e56b458aa038c7cf167dc2df`, [bert-base-v2](https://github.com/cole0213/boundarylab-prompt-injection/tree/bert-base-v2) → `06710225d8bb9762ba7665d32488543aca556612`. [버전 이력](https://github.com/cole0213/boundarylab-prompt-injection/blob/06710225d8bb9762ba7665d32488543aca556612/EXPERIMENT_VERSIONS.md)과 `03_prompt_injection/version_history/`에 공개본을 보존했다. 사용자 요청에 따라 이후 개선도 변경 이유·설정·전체 시드 지표·손익·검증·채택 여부를 버전별로 남긴다.
- 관련: [[02_SGS]], [[Transformer·LLM·AI 에이전트 층위 정리]], [[프롬프트 인젝션 BERT Base 개선]]
### ~~이전 nmlab99용 실행 준비~~  <!-- [DEPRECATED] 2026-12-06: 새 서버와 브랜치 원본 실행으로 대체. 아래 내용은 미실행 과거 준비 기록. -->
- 코드: 03_prompt_injection/bert_base/. google-bert/bert-base-uncased, 학습률 후보 2e-5/5e-5, 3 epochs, 시드 42/43/44.
- 기존 데이터 manifest의 S-Labs/Boundary revision을 고정·검증한다. Mini 코드·결과·체크포인트는 보존한다.
- 원격 서버 163.152.234.99의 기존 Docker sgs-prompt-boundary-20261202를 대상으로 한다. 현재 GPU 종류·여유·컨테이너 상태는 아직 재확인하지 못했다. 실행기가 기존 GPU UUID·다른 작업·여유 VRAM을 확인한 뒤 원격 검증과 학습을 수행한다.
- 기본 microbatch 4 × accumulation 8 = 유효 배치 32, 검증/추론 배치 8. native BF16 가능 시 BF16, 아니면 FP16. checkpointing 사용.
- 한 GPU에서 순차 학습하며 PyTorch allocator 최대 allocated/reserved 메모리를 기록한다. 이는 GPU 연산 사용률 상한이나 nvidia-smi 전체 VRAM과 다르다.
- 로컬 실험·환경 설치 금지, 호스트 설정 변경 금지, 호스트 마운트·Docker 소켓·privileged 사용 금지.
- Mini 외부 결과를 이미 본 뒤의 후속 비교이며, 학습률도 바꾸므로 모델 크기만의 인과 효과나 새 미관측 외부 검증으로 해석하지 않는다.
- 관련: [[02_SGS]], [[Transformer·LLM·AI 에이전트 층위 정리]]

## ~~이전 실행 계획~~  <!-- [DEPRECATED] 2026-12-06: 실행하지 않음. 새 서버 브랜치 원본 실행 항목 참고. -->
- [x] 사용자 터미널 root@nmlab99 로그인 확인.
- [ ] 서버에서 bash /root/06_SGS/bert_base_20261203/run_remote.sh 실행.
- [ ] 기존 Docker의 승인 GPU 할당과 다른 작업 점유량 확인.
- [ ] 원격 Docker에서 AMP·누적학습·메모리 사용량 검증 후 본실험 실행.
