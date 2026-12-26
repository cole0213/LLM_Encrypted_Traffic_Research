# BERT Base 후속 실험 — 실행 준비본

2026-12-03. 상태: 코드 및 원격 실행기 준비 완료. 사용자 터미널은 root@nmlab99에 로그인되어 있습니다. 화면 조작 도구의 Windows 오류 267 때문에 명령 전송이 막혀 있으며, 아래 실행 명령의 수동 입력을 기다립니다. Base 학습·추론 및 원격 런타임 검증은 아직 시작하지 않았습니다.

## 변경 범위

- 원본: 이전 BoundaryLab 실험의 experiment/boundary-comparison 코드. 기존 Mini 결과 및 체크포인트는 변경하지 않습니다.
- 백본: google/bert_uncased_L-4_H-256_A-4 → google-bert/bert-base-uncased.
- 모델 revision은 첫 원격 실행에서 고정하고 model_manifest.json에 기록합니다.
- 학습률 후보: Base에 맞춰 2e-5, 5e-5로 변경합니다. 두 후보, 3 epochs, 시드 42/43/44라는 탐색 규모는 유지합니다. 따라서 Mini 대비 결과 차이를 모델 크기만의 순수 인과 효과로 해석하지 않습니다.
- 데이터 manifest는 기존 실행본에서 복사했습니다. 같은 원본 revision과 파일 SHA-256을 사용하며 data_pipeline.py가 캐시 해시를 확인합니다. 새로 내려받아야 한다면 지정된 기존 revision을 사용합니다.
- 기존 대상 192토큰, 정상/인젝션 참고 사례 각각 96토큰, 동적 padding, TF-IDF 검색, 학습/검증/평가 분리 규칙을 유지합니다.
- Mini 외부 결과를 이미 본 뒤의 후속 비교입니다. 같은 Boundary 데이터를 완전히 새로운 미관측 외부 평가라고 표현하지 않습니다.

## GPU 관리

- 실행은 기존 승인 서버 163.152.234.99의 Linux Docker 컨테이너 안에서만 합니다. 로컬에서 ML 패키지 설치, 학습, 추론, 평가를 하지 않습니다.
- 기존 컨테이너 기록: sgs-prompt-boundary-20261202, GPU 0 한 개, CPU 4개, RAM 12GiB, privileged=false, 호스트 마운트 없음. 현재 설정은 실행 전에 다시 확인해야 합니다. RAM 12GiB는 GPU VRAM 제한이 아닙니다.
- GPU 한 개에 모델 하나씩 순차 실행합니다. 컨테이너에서 CUDA GPU가 정확히 한 개 보이지 않으면 중단합니다.
- 기본 microbatch=4, gradient accumulation=8, 유효 배치=32. --micro-batch-size를 2로 낮추면 누적 횟수는 자동으로 16이 됩니다.
- 검증/추론 배치도 8로 낮춥니다. --eval-batch-size로 조절할 수 있습니다.
- auto precision: 지원하면 bf16, 아니면 fp16. 실제 선택한 정밀도를 protocol에 고정합니다.
- gradient checkpointing을 사용합니다. 메모리를 줄이는 대신 재계산으로 시간이 늘 수 있습니다.
- epoch별 및 전체 최대 allocated/reserved GPU 메모리를 기록합니다. 이는 PyTorch allocator 통계이며 nvidia-smi의 프로세스 전체 VRAM과 다릅니다.
- 작은 배치/AMP는 메모리 절약 수단이며 GPU 연산 사용률을 30%, 50% 등으로 제한하지 않습니다. 계산 중 100%가 될 수 있습니다. GPU 예약이나 다른 사용자의 작업에 영향이 없다고 보장하지 않습니다.
- VRAM 고정 상한이나 완료 시간은 아직 측정하지 않았습니다. 실제 여유 VRAM과 다른 작업을 확인한 다음 첫 실행에서 측정하고 배치를 정합니다. OOM이면 중단하며 CPU로 자동 전환하지 않습니다.
- MPS/MIG, 전력 제한, 드라이버, Docker 설정, 사용자 권한을 변경하지 않습니다. 다른 사용자의 프로세스를 종료하지 않습니다.

## 원격 실행 절차

1. SSH 접속을 복구한 뒤 서버의 nvidia-smi와 기존 컨테이너 상태, GPU 할당, 마운트, privileged 설정을 읽기 전용으로 확인합니다. 공유 GPU가 다른 작업으로 바쁘면 함께 돌리지 않고 사용 가능한 시간/할당을 정합니다.
2. 필요한 프로젝트 파일만 docker cp로 기존 컨테이너의 /workspace/bert_base에 전달합니다. 기존 /workspace/project의 Mini 코드·결과를 덮어쓰지 않습니다.
3. 기존 컨테이너의 /workspace/project/data 캐시를 /workspace/bert_base/data로 복사할 수 있습니다. 함께 제공한 고정 manifest와 일치하는지 확인합니다. 모델·결과 폴더는 복사하지 않습니다.
4. 기존 Python 패키지 버전을 확인하고, 별도 설치 없이 가능한 경우 그 환경을 재사용합니다.
5. 원격 Docker에서만 문법 검사, 회귀 테스트, 첫 학습 단계의 메모리 확인을 수행한 후 본실험을 시작합니다.

기존 컨테이너 내부에서 실행할 명령:

    python /workspace/bert_base/experiment.py --root /workspace/bert_base --device cuda --micro-batch-size 4 --eval-batch-size 8 --precision auto

메모리가 부족해 배치를 바꿀 경우, 이미 protocol이 확정된 결과 경로를 재사용하지 않고 별도 root를 사용합니다. 새 root에도 같은 data/manifest.json을 전달해야 합니다. 배치 크기를 바꿔도 유효 배치 32와 토큰 예산은 유지합니다.

이 디렉터리에 Base 성능 결과는 없습니다. 실행 완료 후 생성되는 results/completion.json과 원본 지표를 확인해야 완료로 보고할 수 있습니다.
## 한 번에 실행하는 서버 명령

사용자가 로그인한 root@nmlab99 터미널에서 다음 한 줄을 실행합니다.

    bash /root/06_SGS/bert_base_20261203/run_remote.sh

run_remote.py는 호스트에서 표준 라이브러리로 Docker와 nvidia-smi를 관리하는 실행기이며, ML import·테스트·학습·추론은 모두 기존 Docker 안에서만 실행합니다. 새 환경이나 패키지를 설치하지 않습니다.

- 기존 GPU 0의 UUID와 컨테이너가 보는 GPU UUID가 같고, GPU가 한 개만 할당되어 있는지 확인합니다.
- 다른 계산 프로세스가 없고, 여유 VRAM 8GiB 이상, GPU 연산 사용률 10% 이하인 상태가 연속 3회 확인되어야 시작합니다. 이는 시작 조건이며 사용량 상한이나 GPU 예약은 아닙니다.
- 원격 Docker에서 기존 회귀 테스트와 작은 합성 BERT의 GPU 통합 테스트 2개가 실제로 통과해야 본실험을 진행합니다.
- 본실험은 한 번에 하나만 실행합니다. 다른 GPU 계산 작업이 연속 2회 관측되면 등록된 이번 실험 프로세스만 중단합니다. 다른 사용자의 프로세스는 종료하지 않습니다.
- run_remote.sh는 연결이 끊겨도 계속 동작하도록 실행기를 시작합니다. 상태는 /root/06_SGS/bert_base_20261203/latest.json, 실행별 로그는 runs/<attempt>/ 아래에 기록합니다.
- 모델 체크포인트는 컨테이너의 별도 /workspace/bert_base_<attempt>에 남깁니다. 종료 후 metrics·predictions·history·protocol 등은 artifacts.tar.gz로 내보냅니다.
- 성공 판정은 이번 학습 프로세스 exit=0, 평가 모델 10개, protocol/selections SHA 일치와 completion 기록을 함께 확인합니다.
- 실험 중단/실패 시 설정을 자동 변경해 재시도하지 않습니다. 원인을 확인한 뒤 별도 실행으로 진행합니다.