# lab_dashboard 저장소 구조·운영

## 핵심 요약
lab_dashboard_ver0.1 (서버17 `/root/02_SGS/`, 곧 `01_MachineLearning`으로 개명 예정) 프로젝트의 폴더 구조·git 버전관리·정리 규칙. 연구 내용은 [[앙상블 Bias-Variance·튜닝]]·[[노이즈 정의·정제 파이프라인]]·[[PRISM(LAB) 데이터·진단]] 등 별도.

## 기록

### 저장소 대청소 + 01_~07_ 재편  <!-- (2026-08-13) -->
- 루트 40폴더 → 8: `01_code 02_dataset 03_json 04_logs 05_docs 06_data 07_app 99_trash_20260813`.
- 데이터(seq789·canonical) → `06_data/`, 대시보드 런타임(models/static/tools) → `07_app/`.
- `01_code` 121 → 17개 (연구핵심 4 + 러너 10 + 대시보드 3). 미사용 코드·데이터는 `99_trash_20260813/`로 이동(되돌리기 가능, 하드삭제 보류). STTabNet 폐기 산출물도 여기로.
- 유지 코드 경로 참조 일괄 갱신: 러너 `$BASE/06_data/...`, app 3파일 `BASE_DIR/07_app/...`.
- 유지 코드는 전부 상대경로(`BASE=$(pwd)`, `BASE_DIR=Path(__file__).parent.parent`). 절대경로 박은 스크립트는 전부 미사용이라 아카이브됨.
- 상세 = 프로젝트 `STRUCTURE.md`.

### git 버전관리 시작  <!-- (2026-08-13) -->
- repo: `github.com/cole0213/LightGBM_Traffic_Classification` (origin/master, push 완료).
- `.gitignore`: `06_data/ 07_app/ 04_logs/ 99_trash*/ *.db *.out *.pkl *.csv *basenames*.txt` 등 대용량·런타임 제외 → 코드·문서·결과 json만.
- `.gitattributes`: `* text=auto eol=lf` — 서버(Linux) .sh CRLF 오염 방지.
- 커밋·push는 글로벌 `/commit` 커맨드(수동 트리거). 글로벌 `~/.claude/CLAUDE.md`·`AGENTS.md`에 코드 주석 규칙 + git 규칙 상주(모든 프로젝트 공통).

### 폴더 개명 예정  <!-- (2026-08-13) -->
- `lab_dashboard_ver0.1` → `01_MachineLearning`.
- 코드가 상대경로라 **개명 시 코드 수정 0**. 이름 박힌 곳은 문서·주석뿐.
- 실행 중 LAB 튜닝 job의 작업 디렉터리라 **job 완주 후** 진행(optuna sqlite 경로·SMB open-file 충돌 회피). optuna resume 가능이라 최악도 재실행 복구.

### 디스크 회수 — 99_trash 하드삭제 + 공개 데이터셋 사본 정리  <!-- (2026-12-17) -->
- 서버 루트가 98%(여유 2.3G)까지 차서 진행 중인 L4 캡처가 중단될 위험이 있었다. 45.1G 회수해 50%로 내렸다.
- 삭제 1 — `02_dataset/iscx_vpn_2016` (7.1G, pcap 55개). ISCXVPN2016 은 UNB CIC 가 지금도 배포하는 공개 데이터셋이라 언제든 다시 받는다. 파생 `02_dataset/vpn2016_seq_100`(71M)과 추출기 `01_code/extract_pcap_seq_sni_v2.py` 가 남아 있어 재현 경로도 유지된다.
- 삭제 2 — `99_trash_20260813/_lab_pcap_week2_tmp` (27G, 플로우 pcap 1,460,044개, 2026.07.10~12). PRISM(LAB) week2 원본. 서버에는 유일 사본이었지만 **별도 보관본이 있어** 지웠다.
- 삭제 전 확인: 유지 코드(`01_code` `07_app` `03_json`)와 서버 전체 `.py/.sh/.md/.json/.yaml` 에서 `_lab_pcap_week2` 참조 0건. 둘 다 `.gitignore` 대상이라 git 이력에도 없다.
- 삭제 3 — `02_dataset/cipherspectrum` (11G, pcap 123,000개). 도메인 x 암호스위트 조합으로 직접 캡처한 것이라 재다운로드는 불가하지만, week2 와 마찬가지로 별도 보관본이 있어 지웠다. `01_code` 는 원본이 아니라 파생 시퀀스를 쓰므로(`06_data/canonical_cipherspec_seq_v2` 54M, `02_dataset/cipherspectrum_seq_100_v1` 48M — 둘 다 보존) 실험 경로는 그대로다.
- 합계 45.1G 회수, 98% → 50%.
- `99_trash_20260813` 잔여 130M(= `01_code_dead` 등 코드 아카이브)은 용량 영향이 없어 보존.
- **서버에 원본 패킷은 이제 없다.** week2·week3·cipherspectrum 전부 외부 보관본이 유일본이다. 새 특징을 뽑으려면 먼저 되가져와야 한다.
- 관련: [[PRISM(LAB) 데이터·진단]], [[노이즈 정의·정제 파이프라인]]

## 다음 할 일
- [ ] LAB LightGBM 클린 튜닝 완주 후 폴더 개명 + 문서·주석 이름 일괄 갱신
- [x] `99_trash_20260813` 무문제 확인 후 하드삭제 — 2026-12-17 완료 (아래 기록)
