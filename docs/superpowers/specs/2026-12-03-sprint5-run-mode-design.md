# 스프린트 5 #9 서비스 시작 · 정지 (`run_mode` RUN · PAUSE) 설계

- 작성: 2026-12-03 · 상태: **6장 결정 반영(2026-12-03 사용자)**: 1 (가-2), 2 (A) `run_state`, 3 (나) 전용 API, 4 마감 관련은 #12 때 보완(12-04 실물 시험에는 넣지 않음), 5 설계자 제안 수용.
- 로드맵: `reports/스프린트_5회차/주문-운영-로드맵.md` v1.13(PR-2 작업 폴더의 최신본) C 장(D-10 ~ D-12, D-10a, D-11, D-11a), 3장 #9 행, 4장 #9, 7장 #9 행. 관련: #10(모드 게이트), #12(마감)
- 사전 조사: [`docs/superpowers/plans/2026-12-03-sprint5-run-mode.md`](../plans/2026-12-03-sprint5-run-mode.md) "확인 사항"
- 기준 코드: central은 `dev` `0fe72a9`(PR-1 병합)과 같은 `pc/central/`. 브리지 · 웹 · DB의 줄 번호는 PR-2 브랜치 `feat/sprint5-admin-commands` `863b992` 기준이다(#9의 이 부분은 PR-2 뒤에 하므로).
- 브랜치: `feat/sprint5-run-mode`, 최신 `dev`(`0fe72a9`)에서 땄다(2026-12-03 사용자 결정 (가): 12-04 실물 시험에는 넣지 않음. PR-2 병합 뒤 `dev`를 받아 2 ~ 4단계를 잇는다). 나눠 하는 순서는 8장.
- 함께 보는 설계: [#5 관리 명령 설계](2026-12-02-sprint5-admin-commands-design.md) 4.1 · 4.9, [central 재시작 설계](2026-11-28-central-restart-design.md) 6.1 · 6.4, [주문 DB 설계](2026-11-18-order-db-design.md) 4.9 · 4.13

## 1. 왜 하나

관리자가 전체 작업을 시작하거나 멈출 길이 없다(SCR-16, CEN-10, BRG-05).

- central은 주문판에 늘 `RUN`을 싣는다(`pc/central/central/central_node.py:183`).
- `SetRunMode` 타입과 이름은 contract에 있지만 서버가 없다(`contract.yaml:95`).
- 관리자 화면의 버튼은 보이기만 하고 누를 수 없다(`web/static/admin/index.html:20`, 글도 옛 용어 "서비스 일시 정지").
- fleet은 이미 `PAUSE`를 처리한다. 묶인 건은 끝까지 하고 새 일은 막는다(3장).

그래서 #9가 할 일은 네 가지다. central 서버, DB 값, 브리지가 central에 알리는 길, 버튼이다.

D-11은 값을 DB에 두기로 했다. 웹 · 브리지 · central이 모두 다시 켜질 수 있기 때문이다. DB에 값이 없으면 정지(`PAUSE`)다(D-11a).

## 2. 목표 · 목표 아님 · 하면 안 되는 것

목표
- G1. 관리자가 [작업 시작] · [서비스 정지]를 누르면 `run_mode`가 `RUN` ↔ `PAUSE`로 바뀐다.
- G2. 값은 DB에 쓰고 DB에서 읽는다. 기록이 없으면 `PAUSE`다(D-11 · D-11a).
- G3. central이 `/central/set_run_mode` 서버를 열고, 받은 값을 주문판 `run_mode`에 싣는다. `STOP`과 모르는 값은 거절한다(D-10a, 결정).
- G4. central이나 브리지(웹과 한 프로세스)가 다시 켜져도 DB 값으로 돌아온다. 정지 중 central 재시작 시험 S5를 더한다(결정).
- G5. seed와 시험 틀은 `RUN`이다(결정). 기존 시험은 그대로 통과한다.
- G6. 화면에 지금 값과 "central에 반영됐는지"를 보인다.
- G7. 서비스 정지(`PAUSE`) 동안에는 주문을 받지 않고, 고객 화면에 안내 문구("운영 준비 중입니다.")를 띄운다(6장 6번, 2026-12-03 사용자 결정).

목표 아님
- fleet 동작 바꾸기. `PAUSE` 처리는 이미 있다. fleet의 `STOP` 처리 의견(D-10a)은 6회차 팀원 몫이다.
- 팔에 신호 보내기. 서비스 정지 때 팔에는 신호가 없다(Q-05 결정).
- 시험 모드로 바꿀 때 먼저 정지하는 흐름(D-13). 모드 전환 화면은 6회차(D-16)다.
- 마감과 묶는 일. #12 때 보완한다(6장 4번 결정). #9는 마감을 보지 않는다.
- 운영 DB 영속. 5회차 DB는 tmpfs라 다시 만들면 `PAUSE`로 돌아간다. 로드맵이 받아들였다(로드맵 677 ~ 678행).

하면 안 되는 것
- `STOP`을 보내는 길(화면 · API · 브리지 · 대역 모두).
- central이나 브리지가 다시 켜진 뒤 DB와 다른 값으로 배정이 도는 것. 특히 정지 중에 `RUN`으로 돌아가는 것.
- `RUN` 중 central 재시작에서 `PAUSE`가 잠깐 보이는 것. fleet이 작업대 호출을 거뒀다가 다시 내게 된다(4.2). **(설계자 제안: 이것도 막을 대상으로 넣음)**
- 브리지 없는 팀원 실행(가짜 central · 브리지 대역)을 멈추게 하는 것(로드맵 7장 #9 행).

## 3. 지금 있는 것

| 무엇 | 어디 | 상태 |
|---|---|---|
| 주문판 `run_mode` 값 `RUN` · `PAUSE` · `STOP` | `interfaces/fleet_interfaces/msg/OrderBoard.msg` | 있음. `STOP`도 상수로 남아 있음 |
| `SetRunMode.srv`: `string mode` → `bool accepted`, `string reason`. 주석 "mode는 `OrderBoard.MODE_*` 중 하나" | `srv/SetRunMode.srv:1` | 있음. 주석이 `STOP`도 허용하는 것처럼 읽힘(4.7) |
| contract `/central/set_run_mode`, `not_in_fake: true` | `contract.yaml:95` | 있음. contract 1.3 |
| central: 주문판에 `MODE_RUN` 고정 | `central_node.py:182-184` | **#9에서 바꿈** |
| central: `SetRunMode` 서버 | – | **없음** |
| central 단계 `CONNECTING` → `SYNCING` → `RUNNING`. 목록 서비스가 보이고 `/system/mode`를 받으면 SYNCING, 목록을 받으면 RUNNING. RUNNING 전에는 주문판을 내지 않음 | `lifecycle.py:27-41`, `central_node.py:116-137` · `:175-177` | 있음(IR-70) |
| central: 1초마다 `/central/state`(`boot_id`, 단계)와 주문판 다시 발행 | `central_node.py:59` · `:165-167` | 있음 |
| fleet: 주문판 `run_mode`를 받아 교통 · 팔 · 주문 코어에 넘김 | `pc/fleet_core/fleet_core/manager.py:118-128` | 있음 |
| fleet 주문 코어: `PAUSE`면 새 일(작업대 호출 · 묶기 · 빈 바구니)을 막고, 열린 작업대 호출 수를 0으로 맞춤(남는 호출은 `CancelDispatchCmd`로 거둠) | `orchestrator.py:154-160` · `:707-714` | 있음 |
| fleet: `PAUSE` 중에도 묶인 로봇은 진행, 빈 로봇은 대기 자리로 | `manager.py:358-362` | 있음(주석 `:362` 기준. D-12 "출고 뒤 대기 자리로"를 시험으로 확인하지는 못함) |
| fleet: `STOP`을 받으면 교통 목표 · 담던 팔 작업을 취소 | `traffic/zone/calls.py:45-50`, `arm/jobs.py:111-116` | 있음. #9는 `STOP`을 보내지 않으므로 닿지 않음 |
| fleet: 주문판을 받기 전 기본값 `RUN` | `orchestrator.py:138`, `traffic/zone/base.py:50` | 있음. 주문판 전에는 주문도 없어 영향 없음 |
| 브리지: `/central/state` 구독, 1초마다 보기 확인(`LOST`는 3초) | `ros/bridge_node.py:74-79` · `:194-206`, `core/central_watch.py:8` · `:38-47` | 있음 |
| 브리지: `boot_id`가 바뀌면 옛 값을 돌려줌. 브리지가 켜진 뒤 처음 본 `boot_id`는 `None` | `central_watch.py:30-36` | 있음. 보내기에는 "지금 `boot_id`"를 읽는 함수가 따로 필요 |
| 브리지: central 보기(`CONNECTING` · `SYNCING` · `RUNNING` · `LOST`)를 웹 `work_state.central`로 | `main.py:35-39`, `web/app.py:132` · `:187-201`, `core/snapshot.py:63-64` | 있음. `work_state` = `{system_mode, central}` |
| 관리 명령 API(PR-2): `POST /api/admin/commands/{command}`. 명령 표는 `TripCommand` · `RobotCommand`와 `trip_id` · `robot_id`만 앎 | `core/admin_commands.py:13-24` | 있음(PR-2). fleet에 보내는 흐름 |
| 관리 명령 보내기(PR-2): 명령 표의 이름마다 클라이언트를 만들고, `admin_action`의 `SENT` 행을 fleet에 보냄. 창(15 s)이 지나면 결과 모름 + 알림 | `ros/command_sender.py:70-75`, `admin_commands.py:31` · `:174-190` | 있음(PR-2) |
| 계정 확인(`ADMIN` · `DEV`), `Idempotency-Key` 확인, 잠금 대기 503 | `web/app.py:38` · `:58-65`, `admin_commands.py:28` · `:75-80` | 있음(PR-2). #9가 그대로 씀 |
| DB `admin_action.action`에 `SERVICE_PAUSE` · `SERVICE_RESUME`, `result`에 `LOCAL` | `design/db/order_db_extra.sql:56` · `:61` | 있음. 쓰는 코드는 없음 |
| DB `app_setting(key text, value integer)`. key는 두 값, value > 0 | `order_db.sql:156-161`, `order_db_extra.sql:78-80` · `:460` | 있음. `run_mode`(글자)를 넣을 수 없음 |
| DB `run_mode` 자리 | – | **없음** |
| seed: 계정 셋(tester · tester2 · admin) · 상품 다섯 | `pc/service_bridge/service_bridge/tools/seed.py:18-41` | 있음. 시험 DB는 늘 `setup_db`(seed 포함)로 만든다 |
| 브리지 대역(DB 없음): `/system/mode`, `list_board_trips`, `hello`, `report_trip`, `report_command` | `tools/board_trips_stub.py:1-7` | 있음(PR-1). `SetRunMode`는 부르지 않음 |
| 가짜 central(`sim/`): `MODE_RUN` 고정. 가짜 시나리오 11개는 이것을 씀 | `sim/fake_robots/fake_robots/fake_central_node.py:50` · `:201`, `tools/sim/run_scenarios.sh:62-64` | 있음. #9가 고치지 않음 |
| central 재시작 시험 S1 ~ S4(도메인 91 ~ 94, 웹 포트 8090) | `tools/net/test_central_restart.sh:94-167` | 있음. S5 없음 |

## 4. 방법

### 4.1 고른 길

6장 1 ~ 3번은 2026-12-03 사용자 결정이다(권장안 수용).

| 부분 | 고른 길 | 버린 길과 까닭 |
|---|---|---|
| central이 켜질 때 처음 값 (6장 1번) | **결정 (가-2)**: central은 `PAUSE`로 켜진다. 브리지는 새 `boot_id`를 보면 바로 `SetRunMode`를 보낸다. central은 어느 단계에서든 받고, 목록과 작업 모드를 둘 다 받아야 `RUNNING`이 된다 | (가-1) RUNNING 뒤에만 보냄: `RUN` 중 재시작 때 `PAUSE` 주문판이 한 번 나갈 수 있다. (나) `ListOpenTrips` 응답 칸: contract 1.4. (다) 새 조회 서비스: contract 1.4 |
| DB 자리 (6장 2번) | **결정 (A)**: 한 줄짜리 새 표 `run_state` + 누를 때마다 `admin_action` 한 줄 | (B) `app_setting` 넓히기: 정수 칸 · CHECK 두 개를 바꾸고 뜻이 섞인다. (C) 마지막 `admin_action`에서 읽기: 지금 값이 기록 표에 숨는다 |
| 버튼이 부르는 API (6장 3번) | **결정 (나)**: 전용 `POST /api/admin/run_mode`. 계정 · 키 · 503 처리는 PR-2 함수를 그대로 씀 | (가) PR-2 명령 표에 넣기: 보내는 곳(fleet)과 결과 길(`ReportCommand`)이 다르다 |
| `STOP` | central은 `accepted=false`, `reason="INVALID_REQUEST"`로 거절하고 값을 바꾸지 않는다. 웹 API는 400으로 먼저 막는다 | `NOT_IMPLEMENTED`: "아직 처리가 없음"이라 나중에 열 것처럼 읽힌다. D-10a는 쓰지 않기로 정했다 **(설계자 제안, 6장 5번)** |
| 브리지 → central 다시 보내기 | 목표 값이라 `request_id` 없이 같은 값을 다시 보낸다(명세 140행). 2 s 한도, 1초 간격 5번(IR-40). 그래도 안 되면 화면에 "반영 대기"를 두고 10초마다 계속 | 5번 뒤 포기: central이 늦게 돌아오면 DB와 central이 다른 채 남는다 **(설계자 제안)** |
| 병합 단위 | 한 브랜치, PR 하나. central 쪽을 먼저 만들되 `dev`에는 브리지 쪽과 함께 넣는다 | central만 먼저 병합: `dev`의 브리지는 `SetRunMode`를 보내지 않아 실물 · 브리지 실행에서 배정이 멈춘다. 임시로 `RUN` 기본값 스위치를 두면 동작 변경이 두 번이 된다 **(설계자 제안)** |

### 4.2 central (사용자 파일)

`central_node.py`
- `self._run_mode = OrderBoard.MODE_PAUSE`로 켜진다(D-11a와 같은 방향. DB를 모르는 central은 "정지"가 안전한 쪽).
- `/central/set_run_mode` 서버를 연다. 이름은 contract `set_run_mode`에서 읽는다(IR-01).
  - `RUN` · `PAUSE` → 값을 바꾸고 `accepted=true`. 바뀌었고 `RUNNING`이면 바로 주문판을 다시 낸다. 같은 값이 다시 와도 `accepted=true`(목표 값).
  - 그 밖(`STOP` · 빈 값 · 모르는 글) → `accepted=false`, `reason="INVALID_REQUEST"`, 값 그대로, WARN 로그.
  - 단계와 상관없이 받는다. `NOT_READY`로 거절하지 않는다. 작업이 아니라 값이기 때문이다.
- `_publish`는 `MODE_RUN` 대신 `self._run_mode`를 싣는다(`:183`).
- `TODO(Q-24)` 주석(`:109`)은 #10 몫이라 건드리지 않는다.

`lifecycle.py` ((가-2), 6장 1번 결정)
- `SYNCING` → `RUNNING` 조건에 "이번 `boot_id`에서 작업 모드를 한 번 받음"을 더한다. 목록과 모드는 어느 순서로 와도 된다.
- 모드를 기다리는 동안 5초마다 "작업 모드 기다리는 중" 로그를 남긴다(D-14 ① "대기 중임을 알림"과 같은 방식).
- 까닭: 목록 답이 먼저 오면 `PAUSE` 주문판이 한 번 나간다. 그러면 fleet은 열린 작업대 호출을 거둔다(`orchestrator.py:707-714`). 1초 뒤 `RUN`이 오면 다시 부른다. 작업대로 가던 빈 Pode가 되돌아갔다 오는지는 교통 층 코드를 끝까지 따라가지 못해 확인하지 못했다.
- 브리지는 목록 서비스를 여는 쪽과 같은 노드라, 새 의존이 생기지 않는다. 브리지가 모드를 보내지 못하면 central은 `SYNCING`에 머물고 `/central/state`로 보인다. 브리지의 넘기기도 `RUNNING`에서만 돌므로(`central_watch.py:45-47`) 주문은 DB에서 기다린다.

### 4.3 DB ((A), 6장 2번 결정)

```sql
-- order_db.dbml(원본)에 표를 더하고 gen_sql.sh로 order_db.sql을 만든다
CREATE TABLE "run_state" (
  "id" smallint PRIMARY KEY DEFAULT 1,      -- 한 줄만
  "run_mode" text NOT NULL,                 -- RUN · PAUSE
  "updated_at" timestamptz NOT NULL DEFAULT now(),
  "updated_by" bigint                       -- FK → account, 처음 줄은 NULL
);
-- order_db_extra.sql
ALTER TABLE run_state ADD CONSTRAINT ck_run_state_one CHECK (id = 1),
                      ADD CONSTRAINT ck_run_state_mode CHECK (run_mode IN ('RUN', 'PAUSE'));
INSERT INTO run_state (run_mode) VALUES ('PAUSE');   -- D-11a
```

- 처음 줄을 `PAUSE`로 넣는다. 코드도 줄이 없으면 `PAUSE`로 읽는다(두 겹).
- `STOP`은 CHECK가 막는다.
- seed는 `UPDATE run_state SET run_mode = 'RUN'`을 한 줄 더한다(`seed.py`). 시험 DB는 모두 `setup_db`로 만들므로 시험 틀 · `test_central_restart.sh` · 손 시험이 모두 `RUN`이 된다.
- 바꿀 때마다 `admin_action` 한 줄: `action` = `SERVICE_RESUME`(→ RUN) · `SERVICE_PAUSE`(→ PAUSE), `payload` = `{"from", "to", "via": "button"}`, `request_id` = `Idempotency-Key`, `result` = `LOCAL`. **(설계자 제안)**
  - `LOCAL`인 까닭: 이 행은 "누름"의 기록이다. central 반영은 목표 값 맞추기라 행마다 결과를 매기지 않는다. 결과를 `SENT`로 두면 나중 누름에 밀린 행이 영영 `SENT`로 남는다.
  - PR-2의 보내기는 명령 표의 `action`만 읽으므로(`admin_commands.py:174-190`) 이 행을 fleet에 보내지 않는다.
  - `request_id` 칸 설명(`order_db.sql:313` "ROS로 보내지 않는 입력은 NULL")을 고쳐야 한다(4.7).
- 같은 값이어도 `admin_action` 행은 쓴다(`payload`의 `from` = `to`, `run_state`는 그대로). 그래야 그 키가 기록되어, 늦게 다시 온 같은 키 요청이 그 사이 바뀐 값을 되돌리지 못한다. 같은 키로 다시 오면 처음 답을 그대로 돌려주고 아무것도 쓰지 않는다. **(설계자 판단, 2026-12-03 계획 전 검토)**
- `admin_action.request_id`는 표 전체에서 UNIQUE다(`order_db.sql:120`). 같은 키가 다른 `action`(예: PR-2 `FORCE_PARTIAL`)에 이미 쓰였으면 409 `IDEMPOTENCY_CONFLICT`. PR-2 `place_command`의 "같은 키 · 다른 본문" 규칙과 같다.
- 쓰기는 한 트랜잭션: `run_state` 줄을 `FOR UPDATE`로 잠그고 → 같은 키 확인 → 값 · 기록.
- 2단계 권한 표(#13)에 `run_state` 읽기 · 쓰기(브리지 계정)를 더한다(로드맵 447행).

### 4.4 브리지: central에 알리기 (사용자 파일)

새 파일 둘(설계자 제안). PR-2의 `CommandSender`와 같은 모양이다.
- `core/run_mode.py`(ROS 없음): `read_run_mode(conn)`, `set_run_mode(conn, mode, account_id, key)` → `(mode, changed)`.
- `ros/run_mode_sender.py`: `RunModeSender`. 자기 `MutuallyExclusiveCallbackGroup`, 클라이언트 하나(contract `set_run_mode`).

보내는 규칙
- 상태 두 개: `want`(DB 값)와 `acked`(마지막으로 `accepted=true`를 받은 `(boot_id, mode)`).
- 1초마다, 그리고 웹이 깨울 때:
  1. DB에서 `want`를 읽는다(한도 0.2 s). 실패하면 지난 값을 쓴다. 한 번도 못 읽었으면 보내지 않는다.
  2. central 보기가 `LOST`가 아니고 `(지금 boot_id, want) != acked`면 보낸다. 한 번에 하나만.
- `SYNCING` · `CONNECTING`에서도 보낸다(4.2, (가-2)). 그래서 새 central은 첫 주문판부터 DB 값을 싣는다.
- 응답 2 s, 1초 간격 5번(IR-40). 다섯 번 모두 실패하면 WARN 한 줄을 남기고 10초 간격으로 계속한다. `boot_id`나 `want`가 바뀌면 바로 처음부터.
- `accepted=false`면 ERROR 로그를 `(boot_id, want)`마다 한 번 남기고, 30초 간격으로 계속 보낸다. 웹이 RUN · PAUSE만 쓰므로 생기면 버그(예: 옛 central 빌드 · 버전 어긋남)다. 그래도 (가-2)에서는 central이 모드를 못 받으면 `SYNCING`에 머물러 배정이 서므로, 멈추지 않고 천천히 다시 보내 고친 central이 바로 따라오게 한다. 화면은 `run_mode_applied=false`("central 반영 대기"). **(설계자 판단, 2026-12-03 계획 전 검토)**
- `CentralWatch`에 지금 `boot_id`를 읽는 함수를 더한다. `on_state`는 바뀐 때 옛 값만 돌려주고, 처음 본 값은 `None`이기 때문이다(`central_watch.py:30-36`).
- 결과는 콜백 `on_run_mode(run_mode, applied)`로 웹에 넘긴다(`main.py`의 `on_central`과 같은 방식). `applied` = 지금 `boot_id`에 `want`가 반영됨.
- 시작: DB가 준비된 뒤 `CommandSender`와 같은 자리(`bridge_node.py:138-141`).

### 4.5 웹 API · 화면 ((나), 6장 3번 결정)

`POST /api/admin/run_mode` (헤더 `Idempotency-Key`, 본문 `{"account_id": 3, "mode": "PAUSE"}`)
- `ADMIN` · `DEV`만(아니면 403). PR-2 `current_account(…, ADMIN_ROLES)`를 쓴다.
- `mode`가 `RUN` · `PAUSE`가 아니면 400 `BAD_REQUEST`(`STOP` 포함).
- 키가 없거나 UUID가 아니면 400. 같은 키에 다른 본문이면 409 `IDEMPOTENCY_CONFLICT`.
- 잠금 대기 · 풀 부족이면 503 `BUSY`(+ `Retry-After: 1`). 같은 키로 다시 보내면 된다.
- 성공이면 202 `{"run_mode": "PAUSE", "changed": true, "applied": false}`. 브리지 보내기를 깨운다.
- 시험 모드(`TEST`)에서도 받는다. 시험에도 시작 · 정지가 필요하다.
- 주문 접수(`POST /api/orders`)는 `run_mode`가 `PAUSE`면 503 `SERVICE_PAUSED`("운영 준비 중입니다.")로 거절한다(6장 6번 결정). 시험 모드의 503 `MAINTENANCE`(`web/app.py:246-247`)와 같은 자리 · 같은 모양이고, 시험 모드가 먼저다(둘 다면 `MAINTENANCE`). 값은 브리지가 DB에서 읽은 마지막 `want`(4.4)를 쓴다. 읽지 못했으면 `PAUSE`로 본다(D-11a와 같은 방향). **(설계자 제안: 코드 이름 `SERVICE_PAUSED`, 503)**
- 단, 정지 전에 접수된 주문이 같은 `Idempotency-Key`로 다시 오면 정지 중이어도 처음 답(202)을 그대로 돌려준다(같은 키 · 다른 본문이면 409). 새 주문을 받는 것이 아니라 이미 받은 주문의 답을 다시 알려 주는 것이다. 503을 주면 답을 못 받은 고객이 실패로 알고 다시 주문해 같은 주문이 두 번 들어갈 수 있다. **(2026-12-03 사용자 결정 (가))**

고객 화면 안내
- 고객 스냅샷의 `notice`(`core/snapshot.py:58`, 지금은 시험 모드의 `{"kind": "MAINTENANCE", "message": "점검 중"}`)에 정지 때 `{"kind": "SERVICE_PAUSED", "message": "운영 준비 중입니다."}`를 싣는다. 시험 모드가 먼저다.
- 값이 바뀌면 고객 WS에도 알린다: `PAUSE`가 되면 `customer_notice`, `RUN`이 되면 안내를 지운다. 지우는 방법(빈 `customer_notice` 또는 스냅샷 다시 보내기)은 화면 코드(`customer/app.js:106-108`)에 맞춰 계획에서 정한다.
- 고객 화면은 `SERVICE_PAUSED` 응답과 안내를 `words.js`의 말 표에 더해 보인다(`MAINTENANCE`와 같은 자리, `words.js:103-104`). 주문 버튼을 끌지는 `MAINTENANCE` 때와 같게 한다.

WS · 스냅샷
- `work_state`를 `{system_mode, central, run_mode, run_mode_applied}`로 넓힌다(Q-07 남은 것, 6장 5번).
- `run_mode`는 DB 값, `run_mode_applied`는 4.4의 `applied`. 둘 중 하나가 바뀌면 `work_state`를 다시 보낸다(`app.py:187-201`의 central 보기와 같은 길).

관리자 화면(`web/static/admin/`)
- 위쪽 버튼 하나가 지금 값에 따라 글을 바꾼다. `RUN`이면 [서비스 정지], `PAUSE`면 [작업 시작]. SCR-16의 "재시작"은 정지 뒤 [작업 시작]과 같다(`RUN`). **(설계자 제안)**
- [서비스 정지] 확인 창: "Pode에 배정된 운반 건까지 마치고 멈춥니다. 멈춘 동안 새 주문은 받지 않고, 고객 화면에 "운영 준비 중입니다."가 보입니다." [작업 시작]은 확인 없이 보낸다(6장 6번 결정에 맞춤, 2026-12-03).
- 모드 표시 옆에 "서비스 정지" 배지. `run_mode_applied=false`면 "central 반영 대기".
- central 보기가 `LOST`여도 누를 수 있다. 값은 DB에 남고 central이 돌아오면 반영된다.
- 옛 글 "서비스 일시 정지"(`index.html:20`)를 "서비스 정지"로 고친다(로드맵 C "화면 · 도구 코드는 C 구현에서 고친다").
- 스토리보드 도구(`design/storyboard_tools/admin_scenes.py` 등)의 같은 용어는 drawio와 함께 #14로 미룬다. **(설계자 제안. #9 PR을 화면 코드로만 묶기 위함)**

### 4.6 흐름

```
[서비스 정지] 누름
  웹: run_state RUN→PAUSE + admin_action SERVICE_PAUSE(LOCAL) (한 트랜잭션) → 202, 보내기 깨움
  브리지: want=PAUSE ≠ acked → SetRunMode(PAUSE) → central accepted=true → applied=true
  central: 주문판 run_mode=PAUSE 바로 발행(그 뒤 1초마다)
  fleet: 새 일 막음, 묶인 건은 출고까지, 빈 Pode는 대기 자리(D-10 · D-12)
  화면: work_state run_mode=PAUSE, applied=false → true

정지 중 central 재시작 (S5 앞쪽)
  새 central: PAUSE, CONNECTING → (목록 서비스 · /system/mode) SYNCING
  브리지: 새 boot_id 봄 → SetRunMode(PAUSE)    (가-2: 단계와 상관없이)
  central: 목록 + 모드 둘 다 받음 → RUNNING → 첫 주문판부터 PAUSE
  (그동안 fleet은 죽은 central의 마지막 주문판 PAUSE를 쥐고 있음)

작업 중 central 재시작 (S5 뒤쪽)
  위와 같고 브리지가 RUN을 보냄 → 첫 주문판부터 RUN. PAUSE 주문판은 나가지 않음

브리지(웹) 재시작
  central은 가진 값 그대로 주문판을 냄
  새 브리지: DB에서 want 읽음 → 처음 보는 boot_id라 한 번 보냄(같은 값이면 central은 그대로)

DB를 새로 만듦(tmpfs, setup_db 없이)
  run_state 처음 줄 PAUSE → 브리지가 PAUSE를 보냄 → 관리자가 [작업 시작]을 눌러야 배정(D-11a)
```

### 4.7 문서 어긋남 바로잡기 (제안)

| 문서 | 지금 | 바꿀 것 | 언제 |
|---|---|---|---|
| 주문 DB 설계 4.9 (`2026-11-18-order-db-design.md:335`) | "작업 모드(RUN · PAUSE · STOP) … 현재 값은 DB에 두지 않는다" | "작업 모드 현재 값은 `run_state`(새 4.17)에 둔다(D-11, 2026-11-30). 락 현재 값은 두지 않는다." `SERVICE_PAUSE` · `SERVICE_RESUME`의 `LOCAL` · `request_id` 쓰임을 4.9 칸 설명에 더함. 새 절 4.17 `run_state` | DB 단계(8장 2) |
| `order_db.sql:313` · dbml `request_id` 설명 | "ROS로 보내지 않는 입력은 NULL" | "작업 모드 변경도 `Idempotency-Key`를 싣는다(`result=LOCAL`)" | DB 단계 |
| `SetRunMode.srv:1` 주석 | "mode는 `OrderBoard.MODE_*` 중 하나" | "`RUN` · `PAUSE`만. `STOP` · 그 밖은 central이 `accepted=false`, `reason=INVALID_REQUEST`(D-10a)". 주석만 바꾸므로 contract 버전은 그대로 둔다 **(설계자 제안)**. 계획 1단계에서 빌드 전후 타입 해시를 비교한다. 해시가 바뀌면 멈추고 사용자에게 묻는다(contract 버전 올림 · `interfaces/` 공동 담당 알림) | central 단계(8장 1) |
| 인터페이스 명세 140행 · 319행(PR-2 기준) · 사유 표(2.2) | "RUN · PAUSE만", "`SetRunMode.srv`는 0.6 그대로" | `STOP` 거절과 사유를 적음. 사유 표에 `INVALID_REQUEST`를 더함(central `SubmitTrip`이 이미 쓰는데 표에 없음, `board.py:6`. IR-91 "표에 먼저 더하고 쓴다") | 사유 표는 central 단계(8장 1)로 당김, 나머지는 문서 단계(8장 5) |
| 인터페이스 명세 3.1 `customer_notice`(130행), 주문 접수 오류 코드 | `kind`는 `MAINTENANCE`만 | `kind`에 `SERVICE_PAUSED`("운영 준비 중입니다."), 접수 오류 503 `SERVICE_PAUSED`(6장 6번 결정) | central 단계(8장 1)로 당김(IR-91) |
| 인터페이스 명세 3.1 `work_state`(PR-2 127행), 5장 서비스 정지 줄(617행) | 작업 모드 칸 "미정", "지금 central은 `MODE_RUN` 고정" | 4.5의 칸, 고정 문구 지움 | 문서 단계 |
| 통신 규칙 IR-70(120행) | SYNCING → RUNNING은 목록만 | (가-2)면 "작업 모드를 한 번 받음"을 더함 | 문서 단계 |
| 설계 검토 사항 Q-07 "남은 것" | `work_state`의 작업 모드 칸 | 이 칸을 지움(정해지면) | 문서 단계 |
| #5 관리 명령 설계 4.9 (`2026-12-02-sprint5-admin-commands-design.md:312`) | "#9 … 넣을지는 백엔드 검토 목록 F-15(열림)" | F-15는 운영 모드(NORMAL · TEST) 바꾸기 요청이다(`주문_흐름_1차_인터페이스.md:283`, 백엔드 검토 목록 255 · 364행). "#9 서비스 시작 · 정지를 이 API에 넣을지는 #9 설계에서 정한다(SCR-16, 백엔드 검토 목록 8장 496행)"로 고침 | PR-2가 병합 전이면 PR-2에서 한 줄(권장), 뒤면 #9에서 |
| 백엔드 검토 목록 255행 | "F-15 … 이번 주 (2.1 #9)" | 이 "#9"는 그 문서 2.1 표의 9번이다. 로드맵 #9와 헷갈리지 않게 "(2.1 표 9번)"으로 **(설계자 제안. F-15 오인의 원인으로 보임)** | 문서 단계 |
| 로드맵 C 표 · 3장 #9 · 4장 #9 | `central_node.py:180`, 상태 "결정" | `:183`, 상태, 4장 #9의 답(자리 · central에 주는 길) | 문서 단계 |
| `design/db/README.md` | "테이블 16개" | 17개 | DB 단계 |
| 기능 목록 SCR-16 "판단 내용" | "끝내고 멈춤 / 취소하고 바로 멈춤 선택" | 비고(취소하고 멈춤은 제외)와 D-10a에 맞게. 고객 쪽 정지 안내 · 접수 거절도 더함. Google 시트라 사용자에게 수정 요청 | 아무 때나 |
| 기능 목록 SCR-03(주문 화면) · COM-06 비고 | 고객 안내는 "점검 중"만 | 정지 때 "운영 준비 중입니다." · 주문 503 `SERVICE_PAUSED`를 더함(시트 수정 요청). OMS-18은 #12에서 | 아무 때나 |
| `docs/설계/주문_흐름_1차_인터페이스.md:297`, 백엔드 검토 목록 467 · 470행 | 고객 안내는 "점검 중"만 | `SERVICE_PAUSED` 안내를 더함 | 문서 단계 |
| 실행 안내(`docs/1차_연동_실행_안내.html` 등) · 손 시험 절차 | 브리지를 켜면 바로 주문을 넣음 | seed 없이 만든 DB는 `PAUSE`라 "먼저 [작업 시작]"을 적음(D-11a). 시험 DB(`setup_db`)는 seed `RUN`이라 그대로 | 문서 단계 |

## 5. 팀원 파일 협의

#9는 팀원 파일을 고치지 않는다. 그래서 협의 문서는 없다.
- fleet은 이미 `PAUSE`를 처리한다. 바꿀 것이 없다(3장).
- 가짜 central(`sim/`, Pode(AMR) 주행 관제 담당 박정욱 님 파일)은 `MODE_RUN` 고정 그대로 둔다. 가짜 시나리오 11개는 영향을 받지 않는다.
- `bringup/iponic_bringup/launch/pc.launch.py`는 가짜 central만 띄운다. 진짜 central은 따로 켜므로 고치지 않는다.
- fleet의 `STOP` 처리 의견(D-10a)은 6회차 팀원 몫 그대로다. central이 `STOP`을 거절하므로 #9와 엮이지 않는다.

PR 설명에 알릴 것: `SetRunMode.srv` 주석 한 줄(`interfaces/` 공동, git 작성자 박정욱 님), `pc/fleet_manager/test/test_report_not_ready_connected.py`(CODEOWNERS상 fleet 담당 폴더), 4.7의 공동 원본 문서 수정. 협의 문서까지는 필요 없다(해시가 바뀌면 협의 문서를 쓴다).

하나 더: (가-2)라 `pc/fleet_manager/test/test_report_not_ready_connected.py:47-90`의 대역도 `SetRunMode`를 불러야 central이 `RUNNING`이 된다. git 기록상 작성자는 사용자이지만 `fleet_manager` 패키지 안에 있다. 사용자 파일로 보고 고친다(6장 5번 결정).

## 6. 사용자에게 확인할 것

### 1. central이 켜질 때 처음 모드를 받는 길 — 결정(2026-12-03): (가-2)

central은 DB가 없다(IR-55). 그래서 켜질 때 값을 브리지에서 받아야 한다(로드맵 680행).

| 안 | 내용 | 좋은 점 | 나쁜 점 |
|---|---|---|---|
| (가-1) 로드맵 문서의 권장안 | central은 `PAUSE`로 켜진다. 브리지는 central이 `RUNNING`이 된 것을 볼 때마다 `SetRunMode`를 보낸다 | 인터페이스 · central 단계가 그대로. 가장 작다 | `RUN` 중 central이 다시 켜지면 `PAUSE` 주문판이 한 번(최대 1 ~ 2초) 나간다. fleet은 열린 작업대 호출을 거뒀다가 다시 낸다(`orchestrator.py:707-714`). 브리지가 `RUNNING`을 보는 데 1초 주기라 틈이 생긴다 |
| **(가-2) 권장** | (가-1)에 둘을 더한다. ① central은 어느 단계에서든 `SetRunMode`를 받는다. ② 목록과 모드를 둘 다 받아야 `RUNNING`이 된다. 브리지는 새 `boot_id`를 보자마자 보낸다 | 인터페이스 변경 없음. 첫 주문판부터 DB 값. `PAUSE` 깜빡임이 없다 | central 단계 조건이 하나 는다(IR-70 문구 · `lifecycle.py` · 시험). 브리지 대역과 `test_report_not_ready_connected.py`의 대역도 모드를 보내야 한다 |
| (나) | `ListOpenTrips` 응답에 `string run_mode`를 더한다. central은 목록과 함께 받는다 | 목록과 모드가 한 응답이라 순서 문제가 없다. 주문 DB 설계 4.13의 "켜질 때는 `Hello` 응답, 바뀔 때는 서비스"와 같은 모양 | contract 1.4(IR-90). 모두 다시 빌드. fleet용 `list_open_trips`(같은 타입, 아직 부르는 곳 없음)에는 뜻 없는 칸. 브리지 재시작 · DB 재생성 때는 어차피 `SetRunMode`를 다시 보내야 해서 보내기 고리는 그대로 필요 |
| (다) | 마감의 `GetCloseState`처럼 central이 켜질 때 부르는 조회 서비스를 새로 둔다 | 목록 타입을 건드리지 않는다 | contract 1.4, 새 서비스 하나. (나)와 같은 까닭으로 보내기 고리가 그대로 필요 |

**권장: (가-2).** (나) · (다)는 인터페이스를 바꾸고도 브리지의 다시 보내기를 없애지 못한다. (가-1)은 가장 작지만 막아야 할 깜빡임(2장)이 남는다.

### 2. `run_mode`를 DB 어디에 둘지 — 결정(2026-12-03): (A)

| 안 | 내용 | 좋은 점 | 나쁜 점 |
|---|---|---|---|
| **(A) 권장** 새 표 한 줄 | `run_state(id=1, run_mode, updated_at, updated_by)`(4.3). 누를 때마다 `admin_action`에도 한 줄 | 지금 값이 한눈에 보인다. CHECK로 `STOP`을 막는다. 기록과 값이 나뉘어 기록을 지워도 값이 남는다. #12가 반영 시각 칸을 더하기 쉽다(4번) | 표 하나 · dbml · 시험 · 설계 절이 는다. 2단계 권한 표에 한 줄 |
| (B) `app_setting` 넓힘 | key에 `run_mode`를 더한다. value가 정수라 글자 칸을 더하거나 1 · 2로 바꿔 적어야 한다 | 표 수가 그대로 | CHECK 두 개(`order_db_extra.sql:78-80`)와 칸 뜻을 바꾼다. `app_setting`은 관제에 `Hello`로 보낼 운영 설정(주문 DB 설계 4.13)이라 뜻이 섞인다. 바꿀 때 `SETTING_CHANGE`인지 `SERVICE_*`인지 흐려진다 |
| (C) 표를 바꾸지 않음 | 마지막 `SERVICE_PAUSE` · `SERVICE_RESUME` 행으로 읽는다. 없으면 `PAUSE`. 값은 이미 CHECK에 있다(`order_db_extra.sql:56`) | 스키마 변경이 없다 | 지금 값이 기록 표에 숨는다. seed가 `RUN`이 되려면 계정 행을 만들어 기록을 넣어야 한다(`account_id` NOT NULL). 같은 값을 두 번 누르는 규칙 · 정렬 기준(`action_id`)에 기댄다. 기록을 정리하면 값이 바뀐다 |

**권장: (A).** D-11은 "DB에 기록하고 DB에서 읽는다"이다. 값과 기록을 나누는 쪽이 읽고 시험하기 쉽다. 5회차 DB는 매번 SQL로 새로 만들므로 표를 더하는 비용이 작다(로드맵 677행).

### 3. [작업 시작 · 서비스 정지] 버튼의 API — 결정(2026-12-03): (나)

| 안 | 내용 | 좋은 점 | 나쁜 점 |
|---|---|---|---|
| (가) PR-2 관리 명령 API에 넣음 | `POST /api/admin/commands/run_mode`. 명령 표에 한 줄 | 화면이 한 API 모양만 안다. `GET /api/admin/commands/{id}`도 그대로 | PR-2 흐름은 fleet에 보내고 `ReportCommand`로 끝난다. `SetRunMode`는 central에 보내고 결과 보고가 없다. 명령 표 · 보내기 · 결과 쓰기에 central 갈래를 넣어야 한다(`admin_commands.py:13-24`, `command_sender.py:70-75`). 안 넣으면 15초 창이 지나 "결과 모름" 알림(`COMMAND_UNCONFIRMED`)이 뜬다. 목표 값 맞추기(계속 다시 보냄)와 한 번 보내는 명령의 규칙이 섞인다 |
| **(나) 권장** 전용 API | `POST /api/admin/run_mode`(4.5). 계정 · 키 · 503은 PR-2 함수를 그대로 쓴다 | PR-2 흐름을 건드리지 않는다. 결과는 `work_state`의 반영 여부로 늘 보인다(명령 하나의 결과가 아니라 "지금 맞는지") | API 하나가 더 생긴다. 화면에 버튼 처리 갈래가 하나 는다 |

**권장: (나).** 보내는 곳과 끝나는 방식이 다르다. 같은 표에 넣으면 PR-2 코드의 "fleet · `ReportCommand`" 전제를 여러 곳에서 깨야 한다. (참고: PR-2 설계가 이 판단에 단 근거 F-15는 잘못 달렸다. 4.7)

### 4. 5회차 끝 날짜 · 시연 범위 — 결정(2026-12-03): 마감 관련은 #12 때 보완

**결정(2026-12-03, 사용자):** 설계자 제안대로 마감과 관련된 것(마감 중 [작업 시작] 막기, 마감 시작이 정지를 보낼지, `hold_acked_at` 채우기, 화면)은 #12 때 보완한다. #9는 마감을 보지 않고, `set_run_mode`는 #12가 다시 쓸 수 있게 함수 하나로 모은다. 아래는 검토 때의 내용이다.

#12(마감)를 이번 회차에 하는지에 따라 #9 범위가 바뀐다. 로드맵은 "5회차 마감은 서비스 정지와 함께 쓰는 것으로 시험한다"고 적었다(로드맵 672 ~ 673행). 5회차에는 배정 보류(`SetAssignHold`)가 없기 때문이다.

- **#12를 5회차에 하면** #9에 더할 것:
  - 마감 중(`stock_close.status = 'IN_PROGRESS'`) [작업 시작]을 409 `CLOSE_IN_PROGRESS`로 막는다. 조건 한 줄과 시험 하나.
  - 마감 시작이 정지를 스스로 보낼지(#12 계획 "사용자가 정할 것" 2번). 보낸다면 `set_run_mode`를 #12가 같은 함수로 부른다.
  - 실사를 여는 조건(`stock_close.hold_acked_at`, `order_db.sql:133`)을 "central이 `PAUSE`를 반영한 시각"으로 채울지. 채운다면 `run_state`에 `acked_at` 칸을 더하고 4.4의 `applied` 때 쓴다.
  - 화면: 마감 중이면 [작업 시작]을 끄고 까닭을 보인다.
- **#12를 6회차로 넘기면:** #9는 마감을 보지 않는다. #12가 나중에 조건 한 줄을 더한다. 위의 함수 하나로 모으기는 어느 쪽이든 그렇게 만든다 **(설계자 제안)**.
- **12-04(금) 실물 시험에 #9를 넣으면:** 그날 쓰는 DB를 `setup_db`(seed `RUN`)로 만드는지 확인한다. seed 없이 만든 DB는 `PAUSE`로 켜져 [작업 시작]을 눌러야 배정이 된다. 그 전까지 화면이 안 되면, API · S5까지만 하고 버튼은 다음으로 넘기는 안도 있다.

### 5. 작은 확인 — 결정(2026-12-03): 설계자 제안 수용

1. `work_state` 칸 이름 `run_mode` · `run_mode_applied`(Q-07 남은 것. Q-07은 "일부 결정"이라 묻는다).
2. `STOP` 거절 사유 `INVALID_REQUEST`(central이 `SubmitTrip`에 이미 쓰는 값). 사유 표에 함께 올린다.
3. 버튼 하나가 글을 바꾸는 모양, [서비스 정지]만 확인 창.
4. `admin_action` 행을 `result=LOCAL` + `request_id`=키로 쓰기(4.3).
5. `test_report_not_ready_connected.py`를 사용자 파일로 보고 고치기(5장).
6. 4.7의 문서 고치기 목록과 시기.

**수용 범위(2026-12-03 결정의 풀이):** "설계자 제안 수용"은 위 여섯 항목과, 본문에 "(설계자 제안)" · "(설계자 판단)"으로 표시한 것 전부(새 파일 `run_mode.py` · `run_mode_sender.py`, 5번 실패 뒤 10초 간격, `accepted=false` 때 30초 간격, 같은 값도 기록, S6 선택, 스토리보드 용어를 #14로)로 읽었다. 하나라도 아니면 알려 주세요.

### 6. 정지 중 주문 접수 — 결정(2026-12-03, 사용자): 받지 않음 + 안내 문구

**결정:** 서비스 정지 때는 주문을 받지 않고, 안내 문구(예: "운영 준비 중입니다.")를 화면에 표시한다. 아래 표의 (나)이고, 거절 코드는 409가 아니라 503 `SERVICE_PAUSED`다(시험 모드 `MAINTENANCE`와 같은 모양). 설계는 4.5 "고객 화면 안내"와 웹 API 줄. 아래 표는 검토 때의 내용이다.

**마감과의 충돌(→ #12):** 기능 목록 OMS-18은 "마감을 시작하면 배정을 멈추게 하고(접수는 받음)"이다. 5회차 마감을 서비스 정지와 함께 쓰면(로드맵 672 ~ 673행) 마감 중 접수가 막혀 OMS-18과 어긋난다. 6장 4번 결정(마감 관련은 #12 때 보완)에 따라 #12 설계에서 정한다(예: 마감 정지와 서비스 정지를 나누거나 OMS-18을 고침).

초안은 "정지 중에도 접수는 받는다(결정)"로 적었으나, 로드맵 C(D-10 ~ D-12) · 기능 목록(SCR-16 · CEN-10 · BRG-05)에는 이 결정이 없다.

| 안 | 내용 | 좋은 점 | 나쁜 점 |
|---|---|---|---|
| **(가) 받는다 (권장)** | 웹 `POST /api/orders`는 `run_mode`를 보지 않는다. 주문은 DB에서 기다리고, 정지가 풀리면 배정된다 | 고객 화면 · 접수 코드를 바꾸지 않는다. 정지는 "로봇 작업을 멈춤"이라는 D-10 뜻과 맞는다 | 정지가 길면 고객 주문이 오래 기다린다. 화면에 "작업 정지 중" 안내가 없으면 고객이 모른다(안내는 이번 범위 밖) |
| (나) 막는다 | 정지 중이면 접수를 409로 거절한다 | 쌓이는 주문이 없다 | 고객 화면 · 접수 API · 시험이 바뀐다. 마감(#12)의 "접수 받기 · 막기"와 겹친다 |

## 7. 시험

| 무엇 | 시험 | 기대 |
|---|---|---|
| central 단위 | `pc/central/test/test_central_node.py`에 더함 | 켜지면 `PAUSE` · `RUN`/`PAUSE` 받음 → 주문판이 바로 그 값 · 같은 값 다시 와도 `accepted=true` · `STOP` · 빈 값 · 모르는 글은 `accepted=false`, `INVALID_REQUEST`, 값 그대로 · RUNNING 전에도 받음 · (가-2) 목록만 받으면 SYNCING에 머묾, 모드가 먼저 와도 · 나중에 와도 RUNNING |
| central 단계 | `test_lifecycle.py` (가-2) | 목록 · 모드 순서 두 가지, 거절된 목록 뒤 다시 |
| 브리지 대역 | `pc/service_bridge/test/test_board_trips_stub.py` | 대역이 새 `boot_id`를 보면 `SetRunMode(RUN)`을 보냄. `--run-mode PAUSE`면 `PAUSE`. 진짜 central과 함께 RUNNING · 주문판 `RUN` |
| DB | `design/db/tests/test_constraints.py` · `test_schema.py` | 처음 줄 `PAUSE` · `STOP` · 두 번째 줄은 CHECK가 막음 · 표 수 |
| 브리지 core (ROS 없음) | 새 `test_run_mode.py` | 줄 없음 → `PAUSE` · 바꾸면 `run_state` · `admin_action`(`SERVICE_PAUSE`, `LOCAL`, 키) 한 트랜잭션 · 같은 값도 행 하나(`from` = `to`), 값 그대로 · 같은 키 다시 → 처음 답, 값 그대로(그 사이 값이 바뀌었어도) · 같은 키 다른 본문 → 409 · 다른 `action`에 쓰인 키 → 409 · seed 뒤 `RUN` |
| 브리지 보내기 (ROS) | 새 `test_run_mode_sender.py`(가짜 central 서버 · 가짜 `/central/state`) | 새 `boot_id`에 한 번 보냄 · SYNCING에서도 보냄 · `boot_id`가 바뀌면 다시 · DB 값이 바뀌면 다시 · 답 없음 5번 뒤 10초 간격 · `accepted=false`면 ERROR 한 번, 30초 간격으로 계속 · `applied` 콜백 값 · LOST면 보내지 않음 |
| 웹 | `test_web.py`에 더함 | 403(USER) · 400(`STOP`, 키 없음) · 202 본문 · 409 · 503 · 시험 모드도 받음 · 정지 중 `POST /api/orders` → 503 `SERVICE_PAUSED`, `RUN`이면 202 · 시험 모드 + 정지면 `MAINTENANCE` · 고객 스냅샷 `notice`(정지 · 시험 · 둘 다 · 없음) · 정지 ↔ 작업 때 고객 WS 안내 생김 · 지워짐 · 스냅샷 `work_state` 네 칸 |
| 화면 | `web/static/test/admin.test.js` · 고객 화면 시험 | `RUN` → [서비스 정지], `PAUSE` → [작업 시작], 반영 대기 배지, 확인 창 취소면 요청 없음 · 고객: `SERVICE_PAUSED` 안내 "운영 준비 중입니다." 표시 · 지움, 주문 503 `SERVICE_PAUSED`의 말 |
| 한 바퀴 | `test_loop.py` · `test_web_loop.py` | seed `RUN`으로 그대로 통과. 하나 더: `PAUSE`로 두면 central 주문판이 `PAUSE` |
| **S5** | `tools/net/test_central_restart.sh`에 `s5`. 도메인 95 | ① seed `RUN`으로 RUNNING · `/central/orders` `run_mode=RUN` ② 관리자 API로 `PAUSE`(admin 계정 번호는 SQL로 읽음) → 주문판 `PAUSE` ③ central만 끄고 다시 켬 → 새 `boot_id`, RUNNING 뒤 주문판 `PAUSE`, 5초 동안 계속 `PAUSE` ④ API로 `RUN` → 주문판 `RUN` ⑤ central 다시 켬 → RUNNING 뒤 첫 주문판부터 `RUN`(`--once`로 처음 받은 값) |
| S6 (설계자 제안, 선택) | 같은 스크립트, 도메인 96 | 정지 중 브리지만 다시 켬 → central 주문판이 계속 `PAUSE`. 브리지 로그에 보냄 한 번 |
| 기존 | 전체 시험, S1 ~ S4, 가짜 시나리오 11개 | 그대로 통과(시나리오는 가짜 central이라 영향 없음) |

- S5 ③만으로는 (가)에서 늘 통과한다(central이 원래 `PAUSE`로 켜지므로). 그래서 ④ · ⑤로 "브리지가 DB 값을 다시 보냄"을 함께 본다. **(설계자 판단)**
- 도메인 95 · 96: S1 ~ S4가 91 ~ 94, 가짜 시나리오가 기본 81 ~ 91(`run_scenarios.sh:13`, 11개), 브리지 대역 시험이 93 · 94다. 그 밖의 쓰임은 모두 찾아보지 못했다.

## 8. 구현 순서 (계획에서 작업으로 나눔)

PR-2(`feat/sprint5-admin-commands`)와 겹치는 파일: `web/app.py`, `main.py`, `ros/bridge_node.py`, 관리자 화면, `order_db.dbml` · `order_db.sql`, 명세 · 통신 규칙 · 검토 문서. 겹치지 않는 파일: `pc/central/`, `SetRunMode.srv`, `tools/board_trips_stub.py`, `tools/net/test_central_restart.sh`, `core/central_watch.py`(PR-2가 바꾸지 않음).

모두 `feat/sprint5-run-mode` 한 브랜치에서 한다(권장). 브랜치 운영 안내대로 `dev`를 합칠 때는 `git merge origin/dev`(rebase 아님), PR은 Squash.

1. **지금 (6장 1번 결정 뒤, `dev` `0fe72a9`에서 브랜치)**
   - central 서버 · 처음 값 `PAUSE` · 주문판 값 · (가-2) 단계 조건과 단위 시험
   - `SetRunMode.srv` 주석(빌드 전후 타입 해시 비교, 4.7)
   - 인터페이스 명세 사유 표에 `INVALID_REQUEST`, 웹 오류 코드 · `customer_notice` `kind`에 `SERVICE_PAUSED`(IR-91, 코드보다 먼저)
   - 브리지 대역이 `SetRunMode`를 보냄과 시험 (가-1 · 가-2)
   - `test_report_not_ready_connected.py` 대역 (가-2)
   - S5 스크립트 작성. ③은 이때도 통과하지만 ① · ④ · ⑤는 3단계 뒤에 통과한다
   - 이 단계만 `dev`에 넣지 않는다(4.1 병합 단위)
2. **PR-2 병합 뒤 (6장 2번 결정 뒤)**: `git merge origin/dev`. DB 표 · seed `RUN` · DB 시험 · 주문 DB 설계 4.9 · 4.17. PR-3(알림 목록)이 `order_db_extra.sql`을 함께 고치므로 순서를 맞춘다.
3. 브리지 `core/run_mode.py` · `RunModeSender` · `CentralWatch` 지금 `boot_id` · 노드 연결과 시험
4. 웹 API · `work_state` · 관리자 버튼 · 용어, 정지 중 접수 거절 · 고객 안내(6장 6번)와 시험
5. 문서(4.7) · S5 · S6 · 전체 시험 → `dev`로 PR

마감 중 [작업 시작] 막기 등 마감 관련은 #12가 더한다(6장 4번 결정).

## 9. 위험 · 한계

- **(가-2)로 `RUN` 중 central 재시작 때의 `PAUSE` 깜빡임은 막는다.** (가-1)이었다면 작업대로 가던 빈 Pode의 호출이 거둬졌다가 다시 나갔다. 교통 층이 Pode를 실제로 되돌리는지는 확인하지 못했다.
- **seed 없이 만든 DB는 `PAUSE`로 켜진다.** 의도한 동작(D-11a)이지만, 실물 시험에서 "배정이 안 된다"로 보일 수 있다. README와 화면 배지로 알린다.
- **DB를 다시 만들면 값이 `PAUSE`로 돌아간다.** 5회차 tmpfs의 한계로 받아들였다(로드맵 678행).
- **화면의 "반영됨"은 central까지다.** fleet이 실제로 새 일을 막았는지는 로봇 상태로만 보인다. fleet은 central의 LATCHED 주문판을 받으므로 따로 확인하는 길은 만들지 않는다.
- **`STOP`은 타입에 남는다.** 누가 `ros2 topic pub`이나 다른 도구로 `STOP` 주문판을 내면 fleet은 팔 작업을 취소한다(`arm/jobs.py:111-116`). central은 `STOP`을 받지 않지만 주문판을 직접 내는 길은 막지 못한다. D-10a 팀원 의견(6회차)에서 다룬다.
- **브리지가 central에 못 보내는 동안 둘의 값이 다르다.** 화면에 "central 반영 대기"로 보이고 10초마다 다시 보낸다. (가-2)면 새 central은 그동안 `SYNCING`에 머물러 배정 자체가 없다.
- **seed 없이 만든 DB로 브리지를 켜면 [작업 시작]을 누르기 전까지 주문이 모두 503이다.** D-11a(처음 값 `PAUSE`)와 6장 6번이 함께 낳는 동작이다. 시험 DB는 seed가 `RUN`으로 바꾸므로 시험 · 시나리오는 그대로다. 실행 안내에 적는다(4.7).
- **정지가 길면 고객은 주문을 넣을 수 없다.** 6장 6번 결정의 대가다. 안내 문구로 알린다. 마감(#12)의 접수 막기와 같은 자리에서 만나므로 #12가 두 조건을 함께 본다.
- **두 관리자가 동시에 누르면 나중 것이 이긴다.** 줄 잠금으로 순서는 정해지고 기록은 둘 다 남는다.
- **확인하지 못한 것:** `.srv` 주석만 바꿀 때 ROS 타입 해시가 바뀌는지(바뀌면 contract 버전 규칙상 모두 다시 빌드), D-12 "출고 뒤 대기 자리로"가 시험으로 묶여 있는지(코드 주석 `manager.py:362`만 봄), PR-2 · PR-3 병합 시기.
