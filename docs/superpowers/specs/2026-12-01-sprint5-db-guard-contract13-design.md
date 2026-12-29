# 스프린트 5 첫 묶음 설계: DB 노출 막기(G1) · contract 1.3 · ReportOrder NOT_READY 다시 보내기(F-1)

- 작성 2026-12-01 · 상태: 구현됨 (2026-12-01)
- 브랜치: `feat/sprint5-db-guard-contract13` (처음 이름 `feat/sprint5-db-guard-contract12`, contract 번호가 1.3이 되어 바꿈. 처음에는 `docs/sprint5-roadmap`의 `10c7bca`에서 나눴고, GitHub PR #26 병합 뒤 dev 위로 다시 올림. 로드맵 커밋은 PR #26으로 들어가 이 PR에는 없음)
- 묶음: [로드맵](../../../reports/스프린트_5회차/주문-운영-로드맵.md) "구현 가이드" 3장의 PR #1 · #2 · #3을 PR 하나로 (사용자 결정 2026-12-01)
- 담는 결정: G 1단계(Q-25, Q25-1), D-01 (나), D-05 · D-05c 중 contract 부분
- 합의: D-01 (나)의 fleet `report_queue.py` 변경은 주문·운영 관제 담당(사용자) 승인으로 합의됨 (가이드 2장 2번. Pode(AMR) 주행 관제와는 다른 담당)

## 1. 목적과 까닭

- **G1:** 시험 DB가 superuser 비밀번호 `ifp_test`를 저장소에 공개한 채 모든 주소(`55432`)에 열려 있습니다. 같은 망의 누구나 superuser로 들어올 수 있습니다(토의 기록 ⑤ · ⑥, 5 : 0). 시험 1차 · 2차 때 실제로 망에 연결됐습니다(Q25-1).
- **contract 1.3:** B(개발자 강제 종료)와 F-1이 모두 인터페이스를 바꿉니다. 한 번에 올려 모두 다시 빌드하는 일을 한 번으로 줄입니다(D-01 조건).
- **F-1:** 명세 147행 · IR-70은 central이 준비 중이면 `ReportOrder`를 `NOT_READY`로 거절한다고 적었습니다. 하지만 응답에 `reason` 칸이 없고, fleet은 거절을 다시 보내지 않습니다. 그래서 SYNCING 중 끝 상태 보고가 사라지면, fleet이 다시 켜질 때 같은 건을 두 번 출고할 수 있습니다(로드맵 F-1 "피해").

## 2. 목표 · 비목표 · 반목표

**목표**
- 시험 DB에는 이 PC 안에서만 접속할 수 있습니다. 비밀번호는 저장소 밖에 있습니다.
- DB 주소를 주지 않으면 브리지와 시험이 안내 메시지와 함께 바로 실패합니다.
- `ReportOrder` 응답에 `reason`이 있습니다. fleet은 `NOT_READY`일 때만 다시 보냅니다.
- `FillBasket` 결과 사유와 사유 코드 표에 `OPERATOR_ABORT`가 있습니다(값만. 처리는 #4).

**비목표**
- DB 역할 분리 · GRANT(G 2단계, #13), 운영 DB 영속 볼륨(6회차), 정상 운영 전 비밀번호 교체 · 이력 정리(Q25-1, 6회차)
- `OPERATOR_ABORT` 처리: DB CHECK, 브리지 `TRIP_REASONS`, 주문 코어, 사유를 고정하는 두 곳(`adapters.py`, `report_queue.py:180`). 모두 #4.
- 지난 설계 · 계획 문서(`docs/superpowers/` 11월 문서)의 옛 DSN 예시. 기록이므로 그대로 둡니다.

**반목표 (이렇게 되면 실패)**
- 기존 시험(브리지 · fleet · central · DB `pytest`, 가짜 로봇 시나리오 12개, `test_central_restart.sh`)이 새 설정에서 돌지 않음
- 비밀번호가 다시 저장소에 들어감
- `NOT_READY` 말고 다른 거절까지 다시 보내 같은 보고를 끝없이 되풀이함

## 3. 접근 방법

로드맵에서 정한 길을 따르므로 사실상 한 가지입니다. 고른 것과 버린 것만 적습니다.

| 항목 | 고른 안 | 버린 안 · 까닭 |
|---|---|---|
| F-1 | (나) 명세대로: 응답에 `reason`, fleet은 `NOT_READY`만 다시 보냄 (D-01) | (가) central만 고치기: contract 1.3을 B가 어차피 올리므로 (나)의 비용이 줄었음 |
| 비밀번호 전달 | compose secrets + `.pgpass` + `pg_service.conf` (조사 문서 권장 1단계) | 환경 변수 비밀번호: `ps` · 로그에 보이기 쉬움 |
| PR 나누기 | #1 ~ #3을 PR 하나로 (사용자 결정) | 가이드대로 PR 셋: 셋 다 S 크기이고 #2 · #3은 붙어 있음 |

## 4. 설계

### 4.1 G1 DB 노출 막기

- **`design/db/compose.yaml`:**
  - 포트 `"127.0.0.1:55432:5432"`
  - `POSTGRES_PASSWORD_FILE: /run/secrets/postgres_password`, compose `secrets`의 `file: ./secrets/postgres_password`
  - 서비스 이름은 **`pg` 그대로**(설계 단계에서 정할 것 #1). 바꾸면 `test_central_restart.sh`의 컨테이너 이름 `db-pg-1`이 깨집니다.
- **`.gitignore`:** `design/db/secrets/`
- **설치 스크립트 (새로):** `tools/db/setup_db_secrets.sh`
  - 무작위 비밀번호를 만듭니다(`openssl rand`, `:` · `\` 없는 문자만).
  - 다음 세 파일을 만듭니다. 이미 있으면 덮지 않고 알립니다. 모두 `chmod 600`.
    - `design/db/secrets/postgres_password`
    - `~/.pgpass`: `127.0.0.1:55432:*:postgres:<비밀번호>`
    - `~/.pg_service.conf`: 두 섹션
  - 비밀번호를 바꾸려면 파일을 지우고 다시 실행한 뒤 DB 컨테이너를 다시 띄웁니다(tmpfs라 바로 반영).
- **`pg_service.conf` 섹션 이름** (설계 단계에서 정할 것 #1):
  - `[ifp_test]`: `host=127.0.0.1 port=55432 dbname=ifp_test user=postgres`. 브리지가 씀(`IPONIC_DB_DSN=service=ifp_test`)
  - `[ifp_test_admin]`: 같은 서버, `dbname=postgres`. 시험 틀이 DB를 만들고 지울 때 씀(`IFP_PG_DSN=service=ifp_test_admin`)
  - 저장소에는 비밀번호 칸을 비운 예시 `design/db/pg_service.conf.example` · `design/db/pgpass.example`을 둡니다.
- **기본 DSN 지우기:**
  - `service_bridge/core/db.py`: `DEFAULT_DSN`을 지웁니다. `IPONIC_DB_DSN`이 없으면 `SystemExit`. 메시지에 설치 스크립트와 `service=ifp_test`를 안내합니다.
  - `pc/service_bridge/test/conftest.py` · `design/db/tests/conftest.py`: `IFP_PG_DSN`이 없으면 `pytest.exit`로 바로 멈추고 같은 안내를 냅니다.
  - `pc/service_bridge/test/test_trips.py:27`: DSN 문자열 파싱 시험의 예시 값은 비밀번호가 아니므로 `ifp_test`를 DB 이름으로 남겨도 됩니다(`u:p@h`). 그대로 둡니다.
- **`tools/net/test_central_restart.sh`:**
  - `IPONIC_TEST_DB_BASE` URL 이어 붙이기를 libpq 접속 문자열로 바꿉니다. 기본 `service=ifp_test_admin`, 시험 DB는 `"$BASE dbname=iponic_restart_test"`.
  - `docker exec … psql`의 `PGPASSWORD=ifp_test`를 지웁니다. 컨테이너 안 소켓 접속은 이미지 기본 설정에서 비밀번호를 묻지 않습니다.
- **gitleaks:**
  - 저장소에 `.gitleaks.toml`(기본 규칙 + `ifp_test` 비밀번호 같은 DSN 비밀번호 규칙)과 사용 안내를 둡니다.
  - 커밋 전 검사는 git 훅 예시(`tools/git-hooks/pre-commit`)와 설치 한 줄로 둡니다. `pre-commit` 프레임워크는 이 PC에 없어 들이지 않습니다.
  - 이력 검사(`gitleaks git`)는 사용자가 gitleaks를 설치한 뒤 한 번 돌리고, 결과는 PR 설명에 적습니다. 이력 정리 여부는 6회차(Q25-1).
- **고칠 안내 문서:** `docs/개발_규칙.md`, `design/db/README.md`, `pc/service_bridge/README.md`의 DB 준비 절차, `docs/1차_연동_실행_안내.html`(마지막 점검에서 찾아 함께 고침)
- **새 안내 문서 (사용자 요청 2026-12-01):** `design/db/DB_접속_안내.md`. 개발 초급자 대상으로 `.pgpass`, 계정 준비, 비밀번호 등록 · 변경, DBeaver 연결을 다룹니다.
  - 같은 PC의 DBeaver는 이전처럼 비밀번호 입력 방식이므로 한 줄로 안내합니다.
  - 다른 PC의 DBeaver는 포트가 `127.0.0.1`에만 열려 바로 붙지 않으므로, SSH 터널 설정을 따로 설명합니다.
  - 안내판(`CLAUDE.md` · `AGENTS.md`)에 한 줄을 더합니다.

### 4.2 contract 1.3

- **`ReportOrder.srv` 응답:**
  ```
  bool accepted
  string reason   # accepted=false일 때만: NOT_READY(central 준비 중, fleet이 다시 보냄) · ORDER_STATE(끝 상태 · HELD가 아님)
  ```
  상수 `REASON_NOT_READY` · `REASON_ORDER_STATE`를 응답 쪽에 둡니다.
- **`FillBasket.action` 결과:** `string REASON_OPERATOR_ABORT="OPERATOR_ABORT"`와 뜻 주석(D-05, 개발자 강제 종료. 담은 것 ≥ 1이면 일부 출고, 0이면 취소. 처리는 #4).
- **`contract.yaml`:**
  - `version: 1.3`와 변경 이력 한 줄
  - 사유 코드 표에 새 묶음 `operator_abort: [OPERATOR_ABORT]`. `FillBasket` 결과 사유이자 PARTIAL · CANCELLED 보고 사유(D-05c)라 `cancel` · `admin` 어느 쪽에도 맞지 않습니다.
- **명세 · 통신 규칙 (같은 커밋, IR-90):**
  - `인터페이스_명세.md`: 머리 기준 버전, 사유 표(81 · 91행 근처)에 `OPERATOR_ABORT`, `ReportOrder` 응답 칸, 147행은 문구가 맞게 되므로 응답 칸 언급만 더함, `FillBasket` 사유 목록(559행 근처), 변경 이력
  - `통신_규칙.md` IR-70: "fleet은 `ReportOrder`의 `NOT_READY`도 실패로 세지 않고 다시 보낸다"를 더함
- `scripts/check_interfaces.py`와 contract 검사 시험(`pc/fleet_core/test/test_contract_check.py`)이 새 칸 · 묶음을 받는지 확인하고 필요하면 고칩니다.

### 4.3 F-1 NOT_READY 다시 보내기

- **central (`central_node.py` `_report`):**
  - `RUNNING` 전: `accepted=False, reason=NOT_READY`
  - 끝 상태도 HELD도 아님: `accepted=False, reason=ORDER_STATE` (설계 단계에서 정할 것 #3. 기존 요청 거절 코드를 다시 씀)
  - 받아들임: `reason=""`
- **fleet (`report_queue.py`):**
  - 답을 넣는 함수가 `reason`도 받습니다.
  - `ReportOrder`가 `accepted=False, reason=NOT_READY`이면 `ReportTrip` 실패와 같은 길(`_fail`, IR-40 간격)로 다시 보냅니다. 포기 한도도 같습니다.
  - 그 밖의 거절은 지금처럼 다시 보내지 않고 노드가 `ORDER_REPORT_REFUSED` ERROR를 냅니다. ERROR에 받은 `reason`을 함께 적습니다.
  - `fleet_manager_node.py`가 응답의 `reason`을 넘기도록 고칩니다.
- **가짜 노드:**
  - `sim/fake_robots/fake_robots/fake_central_node.py`: 실제 central과 같은 `reason`을 답합니다.
  - `service_bridge/tools/fake_fleet.py`: 지금도 `accepted=true`까지 다시 보냅니다. 그대로 두고, 거절 로그에 `reason`만 더합니다.
- **시험:**
  - `report_queue`: `NOT_READY` 거절은 다시 보내고, `ORDER_STATE` 거절은 다시 보내지 않고 명령을 돌려줌
  - central: SYNCING 중 `ReportOrder` → `NOT_READY`, 끝 상태가 아닌 보고 → `ORDER_STATE`
  - 연결 시험: SYNCING 중 끝 상태를 보고하면 RUNNING 뒤에 다시 와서 주문판에서 빠짐

## 5. 완료 조건 (가이드 1장)

- `pytest`: 브리지 · fleet_core · fleet_manager · central · DB(`design/db/tests`) · 가짜 로봇이 새 DSN으로 통과
- 가짜 로봇 시나리오 12개가 이전처럼 통과
- `tools/net/test_central_restart.sh`가 새 DSN으로 통과
- DSN 없이 브리지 · 시험을 켜면 안내와 함께 바로 실패
- PR 설명에 담은 결정(G 1단계, D-01, D-05 · D-05c contract 부분)과 고친 문서

## 6. 빌더에게 맡기는 것

- 설치 스크립트의 세부(옵션 이름, 이미 있는 파일 처리 문구)
- `.gitleaks.toml` 규칙의 정규식
- 커밋 나누기. 다만 인터페이스 변경(4.2)은 contract · 명세 · 통신 규칙을 한 커밋에 담습니다(IR-90).

## 7. 구현 중 바뀐 점

- conftest는 `pytest.exit` 대신 `SystemExit(2)`와 stderr 안내로 멈춥니다(가져오는 중의 `pytest.exit`는 종료 코드 4가 됨).
- `fake_central`은 모르는 id를 `NOT_FOUND`로 거절합니다.
- gitleaks 허용 목록에 시험 코드의 한 글자 가짜 DSN 비밀번호를 넣었습니다.
- `real_*` 시나리오는 가짜 실행에서 뺍니다.
- 4.3의 연결 시험은 `pc/fleet_manager/test/test_report_not_ready_connected.py`로 넣었습니다. 진짜 `CentralNode`가 RUNNING 전에 `NOT_READY`로 답하고, `ReportQueue`가 간격 뒤 다시 보내며, RUNNING 뒤 `accepted=True`로 주문판에서 빠집니다(10회 반복 통과).
- 5의 "시나리오 12개 이전처럼 통과"는 "이 브랜치 전과 같다"는 뜻으로만 성립합니다. 가짜 로봇 시나리오는 이 브랜치 전에도 후에도 모두 실패합니다(전체 가짜 launch에 `/bridge/hello`가 없음). `real_*` 시나리오는 제외했습니다.
- fleet은 `NOT_READY`를 받은 `ReportOrder`마다 처음 한 번만 INFO를 남기고, 거절 사건 글에서 사유가 비면 ` reason=`을 뺍니다.
- contract 번호: 1.2는 GitHub PR #25(`/arm_ship/stand_box`)가 먼저 써서, 이 브랜치를 dev(PR #26 포함) 위로 다시 올리며 **1.3**으로 바꿨습니다. 명세는 v0.4, 통신 규칙은 v1.6이 되었습니다.
