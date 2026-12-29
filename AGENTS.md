# AI 작업 안내

이 파일은 안내판입니다. 규칙 내용은 여기에 쓰지 않고, 작업에 맞는 문서를 **그 작업을 할 때만** 열어 읽고 따릅니다. (같은 내용이 `CLAUDE.md`에도 있습니다. 하나를 고치면 다른 하나도 고칩니다.)

| 작업 | 먼저 읽을 문서 |
|---|---|
| ROS 2 통신 코드 (토픽 · 서비스 · 액션, QoS, 재시도, `fleet_interfaces`) | `docs/설계/통신_규칙.md` (규칙 `IR-nn`을 따름) |
| 인터페이스 구현 · 변경 (이름 · 타입 · 칸) | `docs/설계/인터페이스_명세.md`와 `interfaces/fleet_interfaces/contract.yaml` (contract가 원본, 기준 버전은 명세 머리 참고) |
| 코드 · 시험 주석의 `W-nn` 뜻 찾기 | `docs/설계/fleet_작업_목록.md` (2026-11-20 기준 보관 기록. 새 작업의 기준으로 쓰지 않음) |
| 미확정 항목에 걸림 | `docs/설계/설계_검토_사항.md` (`Q-nn`. "열림"이면 짐작해 구현하지 말고 사용자에게 물음) |
| 서비스 브리지 · central 호출 · `ReportTrip` 처리 · 재시도 · 재시작 (주문 흐름 구현과 그 논의) | `docs/설계/서비스_브리지_기술_조사.md` 7장 (`SB-nn`. "제안"이면 그 안으로 논의하고, 코드에 넣기 전에 사용자에게 확정을 물음) |
| 주행 관제(fleet) 재시작 복구(C-01) 동작 이해 · C-01 PR 리뷰 공통 참조 | 사람용 `docs/주행_관제_재시작_복구_안내.md`, AI용 `docs/주행_관제_재시작_복구_AI_작업기록.md` (기준 브랜치 `dev`, ① 12-10, ② ~ ⑤ 12-14 병합. 사람용 2장 · AI용 4장의 병합 방법 · 충돌 줄은 12-11 계획 기록) |
| 로봇 로그 DB · 기록 노드 · 로그 기록 도구 (Q-22) | `docs/설계/로그_기록_서비스_기술_조사.md` 7장 (`LG-nn`. "제안"이면 그 안으로 논의하고, 코드에 넣기 전에 사용자에게 확정을 물음) |
| 로그 DB · 기록 노드 실행 | `design/logdb/README.md`, `pc/log_recorder/README.md` |
| 로그 서버(받는 서비스 · 보내는 도구) 설치 · 실행 | `pc/log_ingest/README.md` |
| 통신 기록 `comm_log` 붙이기 · 기록 파일 확인 · 로그 서버(HTTP + JWT) 연결 준비 | `docs/로그_서버_연결_및_comm_log_사용_안내.md` |
| 주문 · 운영 백엔드에서 무엇이 정해졌고 무엇이 열렸는지 (알림 · 재연결 · 마감 · 주문 흐름) | `docs/설계/백엔드_검토_목록.md` (목록일 뿐 원본이 아님. 원래 번호로 원본 문서를 찾아 읽음) |
| 기능 번호(`SCR` · `OMS` · `BRG` · `CEN` · `FLT` · `PDE` · `PHD` · `PHN` · `COM`-nn)의 뜻 · 범위 확인 | `docs/기능_목록/기능_목록.csv` (전체 탭은 같은 폴더의 엑셀 파일. Google 시트는 12-28로 닫음. 고칠 일이 있으면 사용자에게 물은 뒤 CSV와 엑셀을 함께 고침) |
| 브랜치 · PR · 병합 · 버전 · 태그 | `docs/브랜치_운영_안내.md` (기준 브랜치 `dev`, PR로만 병합) |
| CI(GitHub Actions) · `ci.yml` · ruff · gitleaks · contract 준수 검사 · ROS 공식 린트 설정과 실패 대처 · ROS 빌드 · 시험을 PR 전에 내 PC에서 돌리기 | `docs/CI_안내.md` |
| 실물 망 통신 설정 · 디스커버리 서버 · 도메인 | `docs/설계/디스커버리_서버_안내.md` (설정은 `tools/net/net_ds.sh` 한 곳) |
| 빌드 · 실행 · ROS 도메인 | `docs/개발_규칙.md` |
| 시험 모드 실행 · 시험 DB 준비 | `docs/시험_모드_실행_안내.md` |
| 고래밥(RL 상품) 운영 켜기 · 끄기 · 막혔을 때 | `docs/RL_운영_실행_안내.md` |
| 서비스 브리지 코드 · 시험 도구 (실행 · 시험 명령) | `pc/service_bridge/README.md`, 컨테이너로 띄우기는 `docker/bridge/README.md` |
| 주행 관제 · central 컨테이너 띄우기 · 셸 시험 | `docker/fleet/README.md` (평소에는 운영 화면, 설명은 `tools/ops/README.md`) |
| 운영 화면(관제 PC에서 DB · 브리지 · 주문 처리(central) · 주행 관제 컨테이너 켜고 끄기 · 상태 · 이력) 띄우기 · 원격 접속 | 쓰는 법은 `docs/운영_화면_사용_안내.md`, 검사 목록 · 시험은 `tools/ops/README.md` |
| 화면 · 다이어그램 · 스토리보드 | `design/README.md` |
| 주문 DB | `docs/superpowers/specs/2026-11-18-order-db-design.md`, `design/db/README.md` |
| DB 접속 · 비밀번호 · DBeaver | `design/db/DB_접속_안내.md` |

공통:
- 인터페이스를 바꾸면 `contract.yaml` · 명세 · (필요하면) 통신 규칙을 같은 커밋에서 고칩니다.
- 문서와 답변은 한국어로 씁니다.
