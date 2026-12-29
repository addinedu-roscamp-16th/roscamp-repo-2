# 스프린트 5 — 관리 명령 API · 브리지 → fleet 호출 · 관리자 버튼 설계 (#5 웹 · 브리지 쪽)

- 날짜: 2026-12-02 · 상태: 사용자 결정 반영 (구현 전)
- 결정 기록: 2026-12-02 사용자 결정 Q1 ~ Q9 반영 (7장). 범위에 관리자 알림 목록(보기만) · 보류 사유 표시가 더해졌다.
- 작성: 주문·운영 관제 담당 (AI 작성, 사용자 승인 대상)
- 브랜치: `feat/sprint5-order-manage` (설계만. 코드 · 시험 · SQL은 바꾸지 않음)
- 근거: [주문·운영 로드맵](../../../reports/스프린트_5회차/주문-운영-로드맵.md) v1.7 — B절 "흐름과 지금 상태" ③ ~ ⑦, D-05b, D-05f · D-05f-1 ~ 5, 구현 가이드 3장 #5 행, 4장 #5 행, 7장, 8장 L-01
- 함께 보는 설계: [#4 · #6 설계](2026-12-02-sprint5-operator-abort-ship-stock-design.md), [`ReportCommand` 받는 쪽 설계](2026-11-27-report-command-receiver-design.md), [주문 접수 API · WS 설계](2026-11-25-order-intake-api-ws-design.md)
- 담는 결정: D-05b, D-05f(스크립트가 같은 API를 씀), D-05f-4(`admin_action`으로 구분), Q-07(`command_result`, 2026-11-27 칸). 더해진 결정: SB-17(확정), Q-07 중 `alert_raised` · `alert_resolved` 칸, 순서(#4 · #6 → #5 → #7, 7장)

## 1. 왜 · 목표 · 하지 않을 것 · 실패로 보는 것

**왜**
- HELD(`ARM_FAULT` · `FLEET_RESTART`) 운반 건을 끝낼 입력이 없다(이 중 `FLEET_RESTART`는 이번 범위 밖, 로드맵 #16. 7장 Q9). 지금은 fleet · DB를 다시 켜야 시험을 이어 간다(로드맵 "B의 목적").
- 설계된 길(웹 → `admin_action` → `/fleet/force_partial` → `ReportCommand`)에서 웹 · 브리지 쪽이 모두 비어 있다.
  - 웹에 `POST /api/admin/commands/{command}`가 없다(`web/app.py`).
  - 브리지에 `TripCommand` · `RobotCommand` 클라이언트가 없다(`ros/bridge_node.py`).
  - 관리자 화면에 버튼이 없다(`static/admin/`).
- 결과를 받는 쪽(`/bridge/report_command`, `core/commands.py`)은 이미 있다.

**목표**
- G1. 관리자가 HELD 카드의 [일부 출고 강제 처리]를 누르면 `admin_action` 행이 먼저 커밋되고, 202와 `request_id`를 받는다.
- G2. 브리지가 그 행을 보고 `/fleet/force_partial`을 IR-40 한도로 부른다. 같은 명령은 같은 `request_id`로만 다시 보낸다.
- G3. 결과가 `command_result` 사건으로 관리자 화면에 보인다. 이번(#5)에는 fleet 거절 · 보내지 못함 · 결과 모름 · "fleet이 받음"까지다. "처리됨"(`ReportCommand` 끝 상태)은 fleet 송신이 #7에 들어간 뒤에 온다(7장 Q2).
- G4. 같은 API를 #7 스크립트도 쓴다(D-05f). #5가 #7보다 먼저 끝나므로 스크립트는 이 API를 그대로 쓴다. 스크립트는 WS 없이도 결과를 읽을 수 있다.
- G5. 명령 종류를 표 한 줄로 늘릴 수 있다. 이번에 여는 종류는 `force_partial` · `fault_resolved`(4.9).
- G6. 관리자 화면에 열린 알림 목록이 보인다(보기만). 결과 모름도 여기에 오른다. 이번에 생긴 `NEGATIVE_STOCK` · `STOCK_SHIP_FAILED` · `LATE_REPORT`도 보인다(로드맵 L-02이 풀림).
- G7. HELD 카드에 보류 사유("보류 · 팔 장애")가 보인다.

**하지 않을 것**
- 표(테이블) 정의 변경. `admin_action`은 그대로 쓴다(3.3 안 A). 바꾸는 SQL은 `fn_notify_change` 트리거 함수뿐이다(4.10). #4 · #6의 SQL 변경은 이미 커밋돼 있어 겹치지 않는다.
- 재고 빼기. 강제 처리로 생긴 PARTIAL도 fleet `ReportTrip` → `apply_report` → #6 함수로 빠진다(4.8).
- 고객 알림 "일부 출고"(`customer_notice` `kind`, Q-07 남은 것).
- 로봇 화면(SCR-20) · 간편 처리 패널(SCR-21).
- 알림 닫기(해결 처리). 관리 명령이 하나 더 필요하다. 이번은 보기만.
- fleet `ReportCommand` 송신(`TODO(TT-27)`). #7에서 한다(7장 Q2).

**실패로 보는 것 (돌아가도 틀린 것)**
- `admin_action` 행이 없는데 fleet에 명령이 가는 것. 결과가 `NOT_FOUND` 늦은 결과 알림이 된다(D-05f "버린 안").
- 같은 클릭 · 같은 키가 fleet에서 두 번 실행되는 것.
- 사람이 누른 명령이 몇 분 뒤에 실행되는 것(브리지가 오래 다시 보냄).
- 끝 상태가 두 번 바뀌는 것(IR-62).
- 결과를 모르는데 화면에 "성공" 또는 "실패"로 보이는 것.
- 결과 모름이 카드에만 있고 알림 목록에 없는 것(다른 화면을 연 관리자가 놓침).
- 고객 화면에 보류 사유나 관리자 알림이 새는 것.

## 2. 제약 (인용)

- 관리 명령은 두 단계다: fleet 자기 판단의 곧바른 응답 + `ReportCommand` 최종 결과. 로봇에 보내지 않는 명령(`TripCommand` 6개)도 처리 직후 `ReportCommand`를 한 번 보낸다(IR-60, 명세 3.3).
- 시간 초과는 실패가 아니라 "결과 모름"이다(IR-62).
- 같은 `request_id`는 한 번만 반영하고 같은 답을 준다(IR-20).
- 브리지 → fleet 요청: 2초 한도, 1초 ±20% 간격, 첫 요청 포함 5번. 서비스 준비 대기는 세지 않음(IR-40 · IR-41, SB 4.3 표). 값은 임시(Q-09).
- `call_async`, 콜백 그룹 나눔, 콜백 안에서 기다리지 않음, 타이머 안에서는 `service_is_ready`만(IR-30 · IR-31 · IR-32, SB 5.2 ⑤).
- 웹: `Idempotency-Key` 필수, 같은 키면 같은 `request_id`, 202 뒤 결과는 WS 사건, HTTP 한도 2초(IR-50). 웹은 ROS를 부르지 않고 작업 목록에 넣기만 한다(SB 4.1, README).
- 경로: `POST /api/admin/commands/{command}`, `{command}`는 명세 3.3 서비스 이름 끝(명세 3.1). 로드맵 B ③의 `/api/admin/commands`는 줄여 쓴 것으로 읽는다(8장에서 고침).
- `command_result` `data` = `{request_id, command, target, result, reason, detail}`, `final_result`를 쓴 때만(명세 3.1, Q-07 2026-11-27).
- `admin_action`: `account_id` NOT NULL, `request_id` UNIQUE, `result` ∈ `SENT · ACCEPTED · REJECTED · LOCAL`, `final_result` ∈ `ACCEPTED · REJECTED · UNCONFIRMED · TIMEOUT`, `action`은 CHECK 목록(`order_db.sql:110`, `order_db_extra.sql:48-62`, 주문 DB 설계 4.9).
- `command`(서비스 이름 끝)를 `admin_action.action`으로 바꾸는 대응표는 웹 쪽 몫(명세 3.3).
- D-05e: 시험(`TEST`) 모드에서도 똑같이 받는다. 주문 접수와 달리 503을 내지 않는다.
- D-05f-4: `TripCommand`에 사유 칸이 없다. 스크립트가 보낸 것은 `admin_action`으로 구분한다.
- Q-25 2단계: 관리자 풀은 관리 명령 API가 들어온 뒤 나눈다. 지금은 웹 풀을 쓴다.
- 파일 담당: `pc/service_bridge/` · `report_queue.py` · `orchestrator.py`는 주문·운영 관제 담당, `fleet_manager_node.py` 대부분은 fleet(Pode(AMR) 주행 관제) 담당(로드맵 7장).

### 2.1 지금 코드에서 확인한 것 (2026-12-02)

| 사실 | 위치 | 뜻 |
|---|---|---|
| fleet `TripCommand` 서버 6개가 열려 있다 | `fleet_manager_node.py:99` · `:279` | 브리지가 부를 곳은 있다 |
| `force_partial`은 `manager.on_trip_command` → 주문 쪽에 처리기가 없어 `NOT_IMPLEMENTED` | `pc/fleet_core/fleet_core/manager.py:329-335` | #5 전반은 늘 거절이 보인다 |
| fleet이 `request_id`별 첫 답을 기억한다(256건 · 600 s) | `fleet_manager/admin.py` `RequestCache` · `_once` | SB-17의 fleet 쪽은 이미 있다 |
| **fleet은 `ReportCommand`를 브리지에 보내지 않는다.** 메모리 `deque`에만 쌓는다 | `fleet_manager_node.py:922-928` `TODO(TT-27)` | 끝 상태 `ACCEPTED`가 화면에 오지 않는다. #7에서 더한다(7장 Q2). 그때까지 화면은 "fleet이 받음"까지 |
| `force_ship`은 `order_id`를 받고 주문 쪽이 `NOT_IMPLEMENTED` | `pc/fleet_core/fleet_core/manager.py:316`, `pc/fleet_core/fleet_core/orders/orchestrator.py:409` 근처 | 이번 범위 밖(4.9) |
| `admin_action.action` CHECK에 `resume_held` · `requeue_trip` 값이 없다 | `order_db_extra.sql:48-58` | 그 둘은 DDL 없이 못 연다 |
| 관리자 화면은 계정을 모른다(`accountId: null`) | `pc/service_bridge/service_bridge/web/static/admin/app.js` | `account_id`를 받을 길이 필요(4.1) |
| `trip_changed`에 HELD 사유가 없다 | `order_db_extra.sql:427-432` | `hold_reason`을 더한다(4.10, 7장 Q5) |
| alert 사건은 `{id, status}`만 싣고, 브리지는 alert 사건을 WS로 보내지 않는다. 알림 칸은 고정 문구 | `fn_notify_change`(`order_db_extra.sql` 409-450), `web/app.py:160` `TODO(Q-07)`, `static/admin/` | 알림 칸을 4.10대로 채운다(7장 Q4) |

## 3. 짓는 방법 (검토한 안)

### 3.1 브리지 → fleet 호출: 동기냐 비동기냐

| 안 | 내용 | 판단 |
|---|---|---|
| **A (권장) 202 먼저, DB outbox** | HTTP는 `admin_action`(`result=SENT`)만 커밋하고 202. 브리지의 보내는 타이머가 `SENT` 행을 읽어 fleet을 부른다. 깨우기는 `Dispatcher.wake`처럼 guard condition | IR-50 2초 · "웹은 ROS를 부르지 않음"을 지킴. 행이 먼저 있어 `ReportCommand`가 `NOT_FOUND`가 되지 않음. 브리지가 다시 켜져도 남은 행을 이어 감. 이미 있는 `Dispatcher` 틀(SB-04 `trip_dispatch`와 같은 생각)을 그대로 씀 |
| B HTTP가 fleet 응답까지 기다림 | 요청 스레드가 ROS 응답(최대 약 14초)을 기다린 뒤 답 | IR-50 2초를 넘김. 웹이 ROS를 직접 기다림. 버림 |
| C 202 먼저, 메모리 큐 | outbox 없이 웹 → 노드 큐로 넘김 | 단순하지만 브리지가 죽으면 보냈는지 모름. 행은 `SENT`로 영원히 남음. 버림 |

### 3.2 API를 어디에 두나

| 안 | 내용 | 판단 |
|---|---|---|
| **A (권장)** | `web/app.py`에 경로 둘, DB 판단은 새 `core/admin_commands.py`, ROS 호출은 새 `ros/command_sender.py` | 지금 나눔(core = 판단 · pytest, ros = 어댑터, web = REST)을 따름. G2에서 풀만 바꾸면 됨 |
| B | 명령마다 경로 함수(`/force_partial` 따로) | 종류가 늘 때 같은 코드가 되풀이됨 |
| C | `admin_action`을 central을 거쳐 보냄 | 관리 명령은 브리지 → fleet(IR-56, 명세 3.3). 버림 |

### 3.3 같은 클릭 거르기 (`Idempotency-Key` → `request_id`)

| 안 | 내용 | 판단 |
|---|---|---|
| **A (결정)** | 화면 · 스크립트가 만든 `Idempotency-Key`(UUID)를 그대로 `request_id`로 쓴다. `admin_action.request_id UNIQUE`가 거른다 | DDL 변경 없음. "같은 키 → 같은 `request_id`"가 저절로 맞음. UUID가 아니면 400 |
| B | `admin_action`에 `idem_key` 칸을 더하고 `request_id`는 서버가 만듦 | `orders.idem_key`와 같은 모양이지만 DDL · DBML · 설계 4.9 · G2 권한표를 함께 고침 |
| C | `payload` jsonb에 키를 넣고 식 인덱스 | B와 같은 DDL 부담, 읽기 어려움 |

같은 키에 다른 본문(명령 · 대상 · 계정이 다름)은 409 `IDEMPOTENCY_CONFLICT`(접수 API와 같은 말, `intake.py:158`).

## 4. 설계

### 4.1 API

**`POST /api/admin/commands/{command}`** (202)

```
POST /api/admin/commands/force_partial
Idempotency-Key: 6f1c2a0e-...   (UUID, 필수. request_id가 됨)
{ "account_id": 3, "trip_id": "T-20261202-0003-1",
  "via": "button",              (button · script. 없으면 button. D-05f-4)
  "confirm": { ... } }          (선택. #7이 형식을 정함(로드맵 4장 #7). 그대로 payload에 저장)
```

- 대상 칸은 명령 표가 정한다: `TripCommand`는 `trip_id`, `RobotCommand`는 `robot_id`. `mark_missing`은 `resume_fill`을 열 때 더한다.
- 답(202): `{"request_id", "command", "target", "result", "reason", "final_result"}`. 처음에는 `result="SENT"`, 나머지는 빈 값. 같은 키로 다시 오면 그 행의 지금 값을 같은 모양으로 준다(아무것도 쓰지 않고 깨우지도 않음).
- 웹이 하는 판단은 모양 · 권한 · 존재까지다. 운반 건 상태(HELD인지)는 보지 않는다. 판단은 fleet 몫이다(IR-60). D-05f-1처럼 HELD가 아닌 건도 fleet이 받을 수 있기 때문이다.

| 오류 | 코드 |
|---|---|
| 키 없음 · UUID 아님 · 본문 모양 틀림 · 대상 칸 빠짐 | 400 `BAD_REQUEST` |
| 열지 않은 명령 이름 | 404 `UNKNOWN_COMMAND` |
| 계정 없음 | 404 `UNKNOWN_ACCOUNT` |
| 계정이 `ADMIN` · `DEV`가 아님 | 403 `NOT_ADMIN` |
| 운반 건 없음 | 404 `UNKNOWN_TRIP` |
| 로봇 대상 명령(`fault_resolved`)의 대상이 팔 이름이 아님 | 404 `UNKNOWN_ROBOT` (contract `instances`의 `arm_left` · `arm_right`, `arm_ship`이면 그것까지. `admin_action.robot_id` · `alert.robot_id`에는 FK가 없어 DB가 막아 주지 않으므로 웹이 거른다) |
| 같은 키 · 다른 본문 | 409 `IDEMPOTENCY_CONFLICT` |
| 잠금 · 풀 대기 초과 | 503 `BUSY` + `Retry-After: 1` (같은 키로 다시) |

- 계정: 관리자 화면도 고객 화면처럼 주소에 `?account=<id>`를 받는다. 역할 확인은 `current_account` 한 곳을 넓혀서 한다(인증을 붙일 때 이 함수만 바꿈). `seed`에 `admin` 계정이 이미 있다.

**`GET /api/admin/commands/{request_id}`** (200, 새로 더함)
- 답: POST 답과 같은 칸 + `trip_status`(대상이 운반 건이면 지금 상태). 없으면 404.
- 쓰는 곳: #7 스크립트(WS 없이 결과 확인), 화면을 다시 열었을 때 한 건 확인. fleet `ReportCommand` 송신이 없어도 스크립트가 "PARTIAL 됨"을 볼 수 있다.

**명령 표 (코드 한 곳, `core/admin_commands.py`)**

| `command` | 서비스 타입 | 대상 칸 | `admin_action.action` | 이번에 열기 |
|---|---|---|---|---|
| `force_partial` | `TripCommand` | `trip_id` | `FORCE_PARTIAL` | 연다 |
| `fault_resolved` | `RobotCommand` | `robot_id` | `FAULT_RESOLVED` | 연다(7장 Q3) |
| 그 밖 | | | | 열지 않음 → 404 |

- 서비스 이름은 `contract.name(command)`로 읽는다(IR-01). contract 키와 `command`가 같다.
- `admin_action`에 쓰는 칸: `account_id`, `action`, `trip_id`(그리고 그 건의 `order_id`), `robot_id`(`RobotCommand`면 대상, `TripCommand`면 그 건의 로봇), `request_id`(= 키), `result='SENT'`, `payload={"via", "confirm"}`.

### 4.2 `admin_action` 한살이 (누가 · 언제 · 무엇을)

| 때 | 쓰는 쪽 | `result` | `final_result` | `command_result` 사건 |
|---|---|---|---|---|
| ① HTTP 접수 | 웹 | `SENT` | NULL | 없음 |
| ② fleet 응답 `accepted=true` | 브리지 보내기 | `ACCEPTED` | 그대로 | 없음 |
| ③ fleet 응답 `accepted=false` | 브리지 보내기 | `REJECTED`, `result_detail=reason` | NULL · `UNCONFIRMED`일 때만 `REJECTED` | 썼으면 냄 |
| ④ 한 번 이상 보냈는데 5번 모두 응답 없음 | 브리지 보내기 | `SENT` 그대로 | NULL일 때만 `UNCONFIRMED` | 썼으면 냄 + `alert` 열기(`COMMAND_UNCONFIRMED`) |
| ⑤ 보내기 창(15 s) 안에 서비스가 한 번도 준비되지 않음(이 브리지 프로세스가 그 행을 한 번도 보내지 않았음을 **메모리로 아는** 경우만) | 브리지 보내기 | `SENT` 그대로 | NULL일 때만 `REJECTED` | 썼으면 냄 |
| ⑥ `ReportCommand` | 브리지 서버(있음) | — | `commands.py` 4.2 표 그대로 | 썼으면 냄 |
| ⑦ 브리지가 다시 켜짐, 창이 지난 `SENT` 행 (보냈는지 기록이 없으므로 보냈을 수도 있다고 봄) | 브리지 보내기 | `SENT` 그대로 | NULL일 때만 `UNCONFIRMED` | 썼으면 냄 + `alert` 열기(`COMMAND_UNCONFIRMED`) |

"보냈는지"는 브리지 메모리에만 둔다(표를 바꾸지 않음). 모르면 늘 `UNCONFIRMED`로 본다: fleet이 실행했을 수 있는데 "거절"로 보여 사람이 다시 누르면 두 번 실행될 수 있기 때문이다. ③의 "`UNCONFIRMED`일 때도 `REJECTED`로 바꿈"은 결과 모름 뒤에 fleet의 늦은 거절 응답이 온 경우다(더 정확한 값으로 고침, 한 번).

- ③ · ④ · ⑤ · ⑦은 브리지가 `final_result`를 직접 쓰는 경우다. 명세 3.1 `command_result` 줄에 "이 세 경우(fleet 거절 · 결과 모름 · 보내지 못함)는 브리지가 씀"을 적는다(7장 Q4).
  - ③은 fleet이 곧 보낼 `ReportCommand` `REJECTED`와 같은 값이다. 나중에 오면 `DUPLICATE`가 된다.
  - ④ · ⑦은 "결과 모름"이다. 늦은 `ReportCommand` 끝 상태가 오면 `UNCONFIRMED` → 끝 상태로 한 번 바뀐다(기존 규칙).
  - ⑤는 보내지 않은 것이 확실하다. 관리자가 새 키로 다시 누르면 된다.
  - ④ · ⑤ · ⑦의 `reason`은 비우고 `detail`에 까닭("fleet 응답 없음 5번", "fleet 서비스 없음, 보내지 않음", "브리지 재시작")을 쓴다. 새 사유 코드를 만들지 않는다(IR-05).
  - 결과 모름(④ · ⑦)은 `final_result`를 쓰는 같은 트랜잭션에서 `alert` 행도 연다: `code=COMMAND_UNCONFIRMED`, `level=WARN`, `source=service_bridge`, `event_id=request_id`(같은 번호는 한 번만, 그래서 `request_id`마다 하나), `trip_id` · `robot_id` · `message` · `detail`(명령 · 대상 · 까닭). `code`는 `order_db.sql` `alert.code` 주석의 "웹 코드" 목록에 더한다(8장). 늦은 `ReportCommand`로 끝 상태가 바뀌어도 알림은 그대로 연다(닫기는 이번 범위 밖, 한계로 적음).
  - ③ · ⑤는 알림을 열지 않는다. 결과가 분명해서 카드에만 "거절"로 보인다.
- 모든 쓰기는 `request_id`로 `FOR UPDATE` 잠근 뒤 판단한다. `commands._apply`와 같은 순서다. 그래서 ⑥이 ②보다 먼저 와도 맞는다(아래 4.6 "순서 뒤바뀜").
- `final_result`를 쓰는 트랜잭션에서만 `ws_event`에 `command_result`를 넣는다. 이미 있는 `commands.py`의 쓰기 함수를 같이 쓴다(한 곳).

### 4.3 브리지 → fleet 호출 (`ros/command_sender.py`)

- 모양은 `ros/dispatcher.py`를 따른다: 자기 MutuallyExclusive 그룹, 1초 타이머 + guard condition(웹 접수 뒤 `wake`), 상태는 `_tick` 안에서만 바꿈, done 콜백은 깨우기만 함.
- 클라이언트는 명령마다 하나를 켜질 때 만든다(호출마다 만들지 않음, SB 4.1).
- 한 번 확인(`_tick`):
  1. 응답 온 것 처리(②③) → 한도(2 s) 넘긴 것은 `remove_pending_request` 뒤 다음 시도 시각을 1초 ±20%로.
  2. DB에서 `result='SENT' AND final_result IS NULL AND created_at > now() - 15 s`인 행을 `created_at` 순으로 읽는다(짧은 읽기 트랜잭션, 커밋 뒤 `call_async`, IR-31).
  3. `service_is_ready()`가 거짓이면 그 행은 시도로 세지 않는다.
  4. 같은 행은 한 번에 하나만 보낸다. 동시에 보내는 행은 4개까지(IR-41).
  5. 5번을 다 썼거나 창(15 s)이 지나면 ④ 또는 ⑤로 끝낸다.
- 창 15 s: 2 s × 5번 + 간격 약 4 s ≈ 14 s(SB 4.1 "최대 약 14초")에 여유를 둔 값이다. 사람이 누른 명령이 늦게 실행되지 않게 하는 상한이다. Q-09의 임시 값으로 둔다.
- 다시 보낼 때는 같은 `request_id`. fleet이 같은 답을 준다(`RequestCache`, 600 s).
- 켜질 때(`_probe_db` 뒤, `Dispatcher.start`와 같은 자리): ⑦ 쓸기 한 번 → 창 안의 `SENT` 행은 이어서 보낸다.
- DB를 쓰는 콜백이 하나 늘어난다. 지금 실행기 스레드 4 = 풀 4(`main.py`)다. 풀 대기 한도를 `Dispatcher`처럼 짧게(0.2 s) 두고, 늘릴지는 만드는 사람이 시험으로 본다.
- 웹 → 노드 깨우기: `create_app`에 `wake_dispatch`처럼 `wake_commands`를 하나 더 넘긴다(`main.build`).

### 4.4 결과가 화면 · 스크립트로 가는 길

```
[버튼] ─POST→ 웹: admin_action(SENT) 커밋 → 202 {request_id}
                     └ wake → 브리지 보내기 → /fleet/force_partial
                                    ├ 응답 거절 → final REJECTED ─┐
                                    ├ 응답 없음 → final UNCONFIRMED ┤
                                    └ 응답 받음 → result ACCEPTED   │
fleet ─ReportCommand→ 브리지 서버 → final (4.2 ⑥, fleet 송신은 #7) ───┤
                                  ws_event command_result → LISTEN → /ws/admin
fleet ─ReportTrip(PARTIAL / CANCELLED / RECEIVED)→ apply_report → trip_changed (+ #6 재고)
스크립트: GET /api/admin/commands/{request_id} (admin_action + trip_status)
```

- `command_result`는 `events.route`가 이미 관리자에게만 보낸다. 바꿀 것 없음.
- 결과 모름은 `alert_raised`도 관리자에게 간다(4.10).
- 운반 건 상태 변화는 `trip_changed`로 따로 온다. 화면은 둘을 따로 반영한다.
- #5만 들어간 동안(fleet 송신 없음)은 `ACCEPTED`가 `result`에만 남고 `final_result`는 비어 있다. 화면은 "fleet이 받음 · 결과 기다림"에 머문다. 운반 건 카드는 `trip_changed`로 바뀐다. "처리됨"은 #7 뒤에 온다.
- 주문 쪽 처리기가 없던 때의 모습: 누르면 ③ `REJECTED / NOT_IMPLEMENTED`가 바로 보인다.

### 4.5 관리자 화면 (`static/admin/`)

카드(조치 필요 칸, 상태 `HELD`):

```
┌ 주문 처리 보류 ───────────────────┐
│ T-20261202-0003-1                 │
│ pode2 · 멘토스 ×2 · 마이구미 ×1    │
│ [일부 출고 강제 처리]              │
│ ↳ 보내는 중… / fleet 받음 · 결과 기다림 / 처리됨 / 거절: 상태가 맞지 않음(ORDER_STATE) / 결과 모름 (확인 필요) │
└───────────────────────────────────┘
```

- 카드 제목 옆에 보류 사유를 화면 말로 보인다("보류 · 팔 장애"). 사유 말은 `common/words.js` 표에 둔다(4.10).

결과는 두 층으로 보인다.

| 결과 | 카드 · 버튼 자리 | 알림 목록 |
|---|---|---|
| 처리됨 (#7 뒤) | "처리됨" | 없음 |
| fleet 거절 · 보내지 못함 | "거절: <사유 말>" | 없음 |
| 결과 모름(응답 없음 · 재시작) | "결과 모름 (확인 필요)" | 있음(`COMMAND_UNCONFIRMED`) |

- "처리됨"은 fleet 송신이 들어간 #7 뒤에만 나온다. 그 전에는 "fleet이 받음 · 결과 기다림"이 마지막 모습이다.

확인 창:

```
일부 출고 강제 처리
운반 건 T-20261202-0003-1 · pode2 · 주문 처리 보류
- 담은 것만 실은 채 출고합니다. 담은 것이 없으면 주문을 취소합니다. 교환 중이던 건은 개수와 상관없이 일부 출고로 끝납니다. (2026-12-05 Q-27로 바꿈, 그 전은 "접수됨으로 되돌립니다")
- 되돌릴 수 없습니다.
- 처리 뒤 양팔 앱을 다시 켜기 전에는 [복구]를 누르지 마세요. (L-01)
☐ 팔이 멈췄고 작업 구역이 비었음을 확인했습니다
                                   [취소]  [보내기]
```

- 확인 칸을 체크해야 [보내기]가 켜진다(스토리보드 "확인 창 · 현장 확인 체크").
- 키는 확인 창을 열 때 하나 만든다. [보내기]를 다시 눌러도(같은 창) 같은 키다. 창을 닫았다 열면 새 키다.
  - `crypto.randomUUID()`는 보안 맥락(https · localhost)에서만 있다. `http://<PC 주소>:8000`으로 열면 없으므로 `crypto.getRandomValues`로 만든 UUID v4를 쓴다.
- 결과를 기다리는 동안 그 운반 건의 버튼은 꺼진다. `command_result`가 오거나 30 s가 지나면 다시 켠다. 30 s 뒤에도 사건이 없으면 화면이 GET으로 한 번 확인한다: `ACCEPTED` + 끝 상태 없음이면 "fleet이 받음 · 결과 기다림"(#7 전의 정상 모습), `SENT`로 남았으면 "결과 모름 (확인 필요)".
- 팔 카드(`fsm_state` `ERROR`)의 [장애 처리 완료]도 같은 틀이다(7장 Q3).
- 알림 칸: 열린 알림 목록을 최근 순으로 보인다. 보기만(닫기 없음). 스냅샷으로 처음 채우고 `alert_raised` · `alert_resolved`로 더하고 뺀다(4.10).
- 상태 계산은 `state.js`의 순수 함수로 두고(`commands` 칸, `command_result` 반영, 버튼 보이기 판단, `alerts` 목록, `hold_reason` 말), `test/admin.test.js`에 시험을 더한다. 거절 사유 말은 `common/words.js` 한 표에 둔다.
- 가짜 데이터 장면(`?demo=`)에 HELD 카드(보류 사유 포함)와 버튼 흐름, 알림 목록을 더한다(이름은 만드는 사람 판단).
- 화면을 다시 열면 기다리던 명령 표시는 사라진다. 스냅샷에 명령 목록을 싣는 것은 이번에 하지 않는다(필요하면 GET으로 한 건 확인).

### 4.6 오류 · 경계 경우

| 경우 | 동작 |
|---|---|
| fleet이 꺼져 있음 | 서비스 준비 안 됨 → 세지 않음 → 15 s 뒤 ⑤ `REJECTED`("보내지 않음"). 화면 "fleet 연결 안 됨" |
| fleet이 받고 응답이 사라짐 | 같은 번호로 다시 → fleet 캐시가 같은 답 |
| 5번 모두 응답 없음 | ④ `UNCONFIRMED`. 다시 보내지 않음. fleet이 실제로 처리했으면 뒤에 오는 `ReportCommand` · `trip_changed`로 맞춰짐 |
| 오늘 주문 쪽 없음 | ③ `REJECTED / NOT_IMPLEMENTED` |
| 두 번 누름(같은 창) | 같은 키 → 같은 행 → 202 같은 답, fleet에는 한 번 |
| 두 관리자가 같은 건을 따로 누름 | 키가 달라 행 둘. fleet이 첫 것만 받고 둘째는 `ORDER_STATE`(주문 쪽 판단) |
| 순서 뒤바뀜: `ReportCommand`가 ② 응답보다 먼저 옴 | 행이 ①에서 이미 있으므로 ⑥이 `final_result`를 씀. ②는 `result`만 바꾸고 `final_result`는 건드리지 않음 |
| 늦은 `ReportCommand`(끝 상태 뒤 다른 끝 상태) | 기존 `LATE_COMMAND_RESULT` 알림(`FINAL_ALREADY`) |
| fleet 재시작으로 캐시가 사라진 뒤 같은 번호 | 알려진 한계(SB-17). 창(15 s) 안에서만 다시 보내므로 드묾. 다시 실행돼도 운반 건이 이미 끝났으면 `ORDER_STATE` 거절 |
| 결과 모름 알림이 열린 뒤 늦은 `ReportCommand`로 끝 상태가 옴 | 카드는 "처리됨"이 되지만 알림은 열린 채 남음(닫기 없음). 한계로 적음 |
| 브리지 재시작 | ⑦ 쓸기, 창 안의 행은 이어 보냄 |
| 시험 모드 | 그대로 받음(D-05e) |
| 스크립트가 fleet을 직접 부름(D-05f에서 버린 길) | 행이 없어 `LATE_COMMAND_RESULT` `NOT_FOUND`(지금 동작, D-05f) |
| L-01: 강제 처리 뒤 앱에 담기 목표가 남음 | 막지 않음(5회차 한계). 확인 창 문구로 알리고 [복구] 버튼은 이번에 만들지 않음(4.9) |

### 4.7 주문 코어 처리기 `on_trip_command("force_partial")` (#5 범위, S6)

로드맵 3장 #5 행에 들어 있는 일이라 #5에서 만든다(#4 주문 코어 커밋 뒤라는 의존은 충족됨, `orchestrator.py`는 주문·운영 관제 담당 파일). 아래 규칙은 결정 D-05f-1 · 2 · 5 그대로이고, 코드 모양은 구현 계획에서 정한다.

- 담은 수: HELD면 주문 코어가 이미 가진 담은 수(`placed`, HELD 때 진행분을 더해 둠). 담는 중 · 팔 상태 모름이면 fleet이 마지막으로 받은 진행 보고 `placed_total`. 나머지는 못 담음(D-05f-2 · D-05a). 그 담기 목표는 팔 쪽이 버리게 한다(지금 `ArmDropCmd` 길).
- 끝내기: 담은 수 ≥ 1이면 #4와 같은 출고 흐름(팔 초기화 → 출고대 → 교환)으로 PARTIAL. 0개면 아래 끝 보고대로.

- 부르는 길: `TripCommand` → `fleet_manager_node._on_trip_command("force_partial")` → `manager.on_trip_command` → `orchestrator.on_trip_command("force_partial", trip_id, {})` → `(accepted, reason, detail)`. `manager`가 이미 이 이름을 찾는다(`getattr`).
- 응답은 곧바로(IR-60). 팔 · Pode 동작을 기다리지 않는다.
- 받는 경우: HELD(`ARM_FAULT`, D-05b), 담는 중이면서 팔 상태 모름(D-05f-1). (2026-12-02 사용자 결정: `FLEET_RESTART` 보류는 받지 않음, #16. 7장 Q9.)
- 거절: 모르는 운반 건 `NOT_FOUND`, 그 밖의 상태 `ORDER_STATE`. 두 값 모두 사유 코드 표에 있다.
- 끝 보고(`ReportTrip`): 담은 수 ≥ 1 → `PARTIAL / FORCED_PARTIAL`(D-05f-4), 0개 · 담는 중 → `CANCELLED / OPERATOR_ABORT`, 0개 · HELD → ~~`RECEIVED`(지금 되돌림 규칙, D-05f-5)~~ **`CANCELLED / OPERATOR_ABORT`(설계 검토 사항 Q-27, 2026-12-05: 되돌리면 같은 Pode에 바로 다시 묶여 팔이 곧장 움직임, 12-04 연동 시험 R-2)**.
- `ReportCommand`는 `AdminCommands.local`이 처리 직후 한 번 낸다(이미 있음). 브리지까지 가는 송신은 #7에서 더한다(7장 Q2).
- 경계(7장 Q7): 운반 중 Pode 장애 HELD(`ROBOT_FAULT`)에 오면 `ORDER_STATE`로 거절. 팔 상태가 보이는 담는 중이면 거절(앱 `OPERATOR_ABORT` 길). 모두 HELD 카드에 버튼이 보이므로 이 거절이 화면에 "거절: 상태가 맞지 않음"으로 나온다.

### 4.8 재고 (#6)와의 관계

- #5는 운반 건 끝 상태를 직접 쓰지 않는다. PARTIAL · CANCELLED · RECEIVED는 모두 fleet `ReportTrip`으로 오고, `apply_report`가 SHIPPED · PARTIAL일 때 #6 함수를 부른다(#6 설계 6.1).
- 그래서 #5에서 #6 재고 함수를 따로 부를 일은 없다. #6 설계 2장의 "강제 출고 계열의 재고 빼기는 #5가 이 설계의 함수를 다시 쓴다"는 고친다(8장).
- 웹이 끝 상태를 직접 쓰는 기능(수동 출고 P-12, 늦은 보고 확인 뒤 차감)이 생기면 그때 같은 함수를 부른다. 5회차에는 없다.
- `status_history.actor`는 `apply_report`가 쓰는 `SYSTEM` 그대로다. 관리자 처리 여부는 `admin_action`(같은 `trip_id`)으로 본다.

### 4.9 이번에 여는 명령 (결정, 7장 Q3)

| 명령 | 제안 | 까닭 |
|---|---|---|
| `force_partial` | 연다 | D-05b · D-05f |
| `fault_resolved` [장애 처리 완료] | 연다 (결정) | 로드맵 B "할 일"의 관리자 화면 줄, 스토리보드 4번 흐름. fleet 쪽 처리 · `RobotCalls`가 이미 있음. API 표에 한 줄 |
| `resume_arm` [복구] | 열지 않음 | L-01: 강제 처리 뒤 [복구]가 앱의 남은 목표를 다시 돌릴 수 있음 |
| `force_ship` | 열지 않음 | 주문 쪽 `NOT_IMPLEMENTED`, 대상이 `order_id`. 6회차 |
| `resume_fill` · `return_to_shelf` | 열지 않음 | 결정 없음, 주문 쪽 처리 없음 |
| `resume_held` · `requeue_trip` | 열지 않음 | Q-04 열림, `action` CHECK에 값 없음 |
| `set_lock` · `confirm_clear` · `reinstate` · `charge_end` · `force_input` | 열지 않음 | 로봇 화면(SCR-20) · 시험 화면(SCR-17, 6회차) |

F-15는 운영 모드(NORMAL · TEST) 바꾸기 요청이다(`주문_흐름_1차_인터페이스.md:283`). `#9`의 서비스 시작 · 정지를 이 API에 넣을지는 #9 설계에서 정한다(SCR-16, 백엔드 검토 목록 8장). 이 설계는 정하지 않는다. API가 명령 표 방식이라 어느 쪽이든 붙일 수 있다.

### 4.10 알림 목록과 보류 사유 (Q-07 남은 부분 중 alert 칸)

DB 트리거 `fn_notify_change`(`design/db/order_db_extra.sql` 409-450)를 고친다. 표 정의는 바꾸지 않는다. 함수가 바뀌므로 개발 DB를 다시 만든다.

| 사건 | 언제 | `data` 칸 |
|---|---|---|
| `alert_raised` | `alert` 행이 새로 생길 때(INSERT. 알림은 늘 `OPEN`으로 생긴다 — `status` 기본값 `'OPEN'`. `ws_event.type`에는 CHECK가 없어 새 type을 따로 등록할 것 없음) | `{alert_id, level, code, message, order_id, trip_id, robot_id, product_id, detail, created_at}` |
| `alert_resolved` | `alert.status`가 `RESOLVED`로 바뀔 때 | `{alert_id, code, resolved_at}` |
| `trip_changed` (칸 추가) | 지금과 같음 | 기존 칸 + `hold_reason`: 상태가 `HELD`일 때 그 운반 건의 마지막 `status_history.reason`, 아니면 null |

- 지금 alert 가지는 `{id, status}`만 싣는다. 이 칸으로 바꾼다.
- 브리지: `events.route` · hub가 `alert_raised` · `alert_resolved`를 관리자 WS에만 보낸다(`web/app.py:160` `TODO(Q-07)`를 푼다).
- 관리자 스냅샷: 열린 알림 목록(`alerts`, 최근 순, 한도는 만드는 사람이 정함)과, 운반 건 목록에 `hold_reason`을 싣는다. 새로 고침 뒤에도 보인다.
- 고객 WS · 고객 스냅샷에는 `hold_reason`도 알림도 싣지 않는다. 고객 말로 바꾸는 길에서 `hold_reason`을 뺀다. 시험으로 확인한다(6장).
- 화면: 카드에 "보류 · 팔 장애"처럼 `common/words.js` 사유 말 표로 보인다. 알림 칸은 열린 알림 목록(최근 순, 보기만).
- 알림 닫기는 관리 명령이 하나 더 필요해서 이번 범위 밖이다.
- 이로써 이번에 생긴 `NEGATIVE_STOCK` · `STOCK_SHIP_FAILED` · `LATE_REPORT`가 화면에 보인다(로드맵 L-02).
- `customer_notice`의 `kind`(Q-07 남은 것)는 이번에도 정하지 않는다.

## 5. 레이어 나누기

순서는 #4 · #6 → #5 → #7이다(7장 Q1). #4 · #6은 같은 브랜치에서 구현이 거의 끝났고, 주문 코어 처리기(S6)가 기다리던 #4 주문 코어 커밋도 들어와 있다.

| 조각 | 내용 | 파일 | 의존 |
|---|---|---|---|
| S1 DB 판단 | 접수 · 같은 키 · 409 · 역할 · ②~⑦ 쓰기 · 결과 모름 알림 열기 · GET 읽기 | `core/admin_commands.py`(새), `core/commands.py`(쓰기 함수 나눠 씀) | 없음 |
| S2 웹 경로 | POST · GET, 명령 표, `?account=` 역할 확인 | `web/app.py`, `main.py` | S1 |
| S3 보내기 | outbox 타이머, `TripCommand` · `RobotCommand` 클라이언트 | `ros/command_sender.py`(새), `ros/bridge_node.py` | S1 |
| S4 fleet `ReportCommand` 송신 | `TODO(TT-27)` 채우기 | `report_queue.py`(+ 종류), `fleet_manager_node.py` `report_command` | **#7로 옮김** (7장 Q2) |
| S5 화면(명령) | 버튼 · 확인 창 · 결과 표시 · 장면 · 시험 | `static/admin/*`, `static/common/words.js`, `static/test/*` | S2의 응답 모양 |
| S6 주문 코어 처리기 | `on_trip_command("force_partial")` | `orchestrator.py` | **#5 범위**(로드맵 3장 #5 행 "주문 코어 `on_trip_command(\"force_partial\")`"). 처리 규칙은 결정 D-05f-1 · 2 · 5와 7장 Q7을 그대로 따른다(담는 중 · 팔 상태 모름이면 받음, 담은 수는 마지막 진행 보고 `placed_total`, 0개면 담는 중은 `CANCELLED / OPERATOR_ABORT` · HELD는 접수됨으로 되돌림, Pode 장애 HELD는 `ORDER_STATE` 거절). 세부는 구현 계획에서. #4 커밋 의존은 충족됨 |
| S7 `fault_resolved` 열기 | 명령 표 한 줄 + 팔 카드 버튼 | S1 · S5 | S1 · S5 |
| S9 DB 트리거 · WS · 스냅샷 | `fn_notify_change`의 alert · trip 가지(4.10), hub · route의 관리자 알림 보내기, 관리자 스냅샷 `alerts` · `hold_reason`, 고객 쪽에서 `hold_reason` 빼기 | `design/db/order_db_extra.sql`, `web/` · `core/events.py` 등 | 없음 |
| S10 화면(알림 · 보류 사유) | 알림 칸(열린 목록, 최근 순), 카드 보류 사유 말, 장면 · 시험 | `static/admin/*`, `static/common/words.js` | S9의 칸 모양 |
| S8 문서 | 8장 | | |

- 서로 독립인 것: S9 · S10은 S1 ~ S5 · S7(명령 쪽)과 서로 독립이고, fleet 쪽에도 의존하지 않는다. S9 안에서 트리거와 브리지 보내기는 칸 모양(4.10)만 맞추면 따로 할 수 있다. S10은 가짜 데이터(`?demo=`)로 S9 없이 만들 수 있다.
- 이어지는 것: S1 → S2 → S3. S5는 S2의 응답 모양만 맞추면 따로. S10은 S9의 칸 모양만 맞추면 따로. S9 · S10과 명령 쪽이 만나는 곳은 한 곳이다: S1이 여는 `COMMAND_UNCONFIRMED` 알림이 S9 · S10으로 화면에 오른다.
- S9는 SQL을 바꾸므로 개발 DB를 다시 만든다. 시험 DB 틀(`sb_tmpl`)도 새로 만들어진다.
- S1 ~ S3만 들어가도 오늘의 fleet과 끝까지 돈다(주문 쪽 처리기가 없으면 ③ `NOT_IMPLEMENTED`가 화면에 보임).
- S6이 들어가면 "HELD → 버튼 → PARTIAL"이 된다. S4가 #7에서 들어오기 전에는 `admin_action.final_result`가 비어 있고 화면은 "fleet이 받음 · 결과 기다림"에 머문다. 운반 건 카드는 `trip_changed`로 바뀐다.
- #7 스크립트는 #5의 POST · GET을 그대로 쓴다. 명령 표 방식이라 #7이 #5 코드를 고치지 않는다.

## 6. 시험 계획

시험 DB: `IFP_PG_DSN`(예: `service=ifp_test_admin`). `conftest.py`가 틀 DB `sb_tmpl`을 지우고 다시 만들므로, **같은 DB를 쓰는 다른 브리지 시험과 동시에 돌리지 않는다.**

**S1 core (PostgreSQL)**
- 접수: 행 하나 · `result=SENT` · `payload.via`. 같은 키 다시 → 같은 답, 행 하나. 같은 키 다른 대상 → 409. UUID 아님 → 400. `USER` 계정 → 403. 없는 운반 건 → 404.
- ② 받음: `result`만 바뀜, 사건 없음. ③ 거절: `final_result=REJECTED` + 사건 하나, 알림 없음. ③ 뒤 같은 `ReportCommand` → `DUPLICATE`, 사건 더 없음.
- 순서 뒤바뀜: ⑥ 먼저 `ACCEPTED` → ② 받음이 `final_result`를 바꾸지 않음.
- ③: `final_result`가 `UNCONFIRMED`인 행에 늦은 fleet 거절 응답 → `REJECTED`로 한 번 바뀜(알림은 그대로 열림). 이미 `REJECTED`면 그대로.
- `fault_resolved` 대상이 팔 이름이 아님 → 404 `UNKNOWN_ROBOT`, 행 없음.
- ⑤는 이 프로세스가 한 번도 보내지 않은 행만, 브리지를 다시 켠 뒤 창이 지난 행은 ⑦(`UNCONFIRMED`).
- ④ · ⑤ · ⑦: `final_result`가 NULL일 때만 씀. ④ 뒤 늦은 `ReportCommand` `ACCEPTED` → 바뀜(한 번).
- ④ · ⑦은 `COMMAND_UNCONFIRMED` 알림이 `request_id`당 하나(같은 번호 두 번 처리해도 하나). ⑤는 알림 없음.
- GET: 행 + `trip_status`.

**S2 웹 (TestClient + PostgreSQL, `test_web.py` 방식)**
- 202 모양, 같은 키 다시 → 같은 `request_id`, 깨우기는 처음에만. 키 없음 400. 시험 모드에서도 202. 503 `BUSY` 대응.

**S3 노드 (rclpy, `test_dispatcher_node.py` 방식, 가짜 `TripCommand` 서버)**
- 받음 · 거절(`NOT_IMPLEMENTED`) 각각 DB에 맞게 남음.
- 응답 없는 서버: 같은 `request_id`로 5번, 그 뒤 `UNCONFIRMED` + 알림 하나, 더 보내지 않음.
- 서버 없음: 세지 않고 15 s 뒤 `REJECTED`(시험에서는 창을 짧게 매개변수로).
- 켜질 때 남은 `SENT` 행: 창 안이면 보냄, 지났으면 `UNCONFIRMED` + 알림.

**S9 트리거 · WS · 스냅샷 (PostgreSQL + TestClient)**
- 트리거 `trip_changed`: `HELD`일 때만 `hold_reason`이 있고(마지막 `status_history.reason`), 다른 상태는 null. HELD에서 풀리면 null.
- 트리거 `alert_raised`: 칸 `{alert_id, level, code, message, order_id, trip_id, robot_id, product_id, detail, created_at}`가 모두 있음. `alert_resolved`: `{alert_id, code, resolved_at}`, `status`가 `RESOLVED`로 바뀔 때만(다른 갱신에는 없음).
- WS 길: 관리자 WS는 `alert_raised` · `alert_resolved`를 받는다. 고객 WS는 알림을 받지 않고, 고객 `trip_changed`에 `hold_reason`이 없다.
- 스냅샷: 관리자 스냅샷에 열린 알림 목록(최근 순, 닫힌 것 없음)과 운반 건의 `hold_reason`이 있다. 고객 스냅샷에는 둘 다 없다.

**S5 · S10 화면**
- `admin.test.js`: HELD에만 버튼, 기다리는 동안 꺼짐, `command_result` 반영, 30 s 뒤 GET 확인(`ACCEPTED` → "fleet이 받음 · 결과 기다림", `SENT` → "결과 모름"), 거절 사유 말.
- 알림 목록: `alert_raised`로 최근 순 위에 더함, `alert_resolved`로 뺌, 스냅샷으로 처음 채움.
- 보류 사유 말: `hold_reason`별 카드 문구(`words.js` 표). 모르는 값은 기본 말.
- 결과 모름이 카드("결과 모름 (확인 필요)")와 알림 목록에 둘 다 나옴. 거절은 카드에만, 알림 목록에는 안 나옴.
- `run_headless.sh`로 실패 0.

**끝에서 끝 (손 확인)**
- 주의: 브리지 `mode:=TEST`면 주문 접수가 503이라 웹으로 주문을 넣을 수 없다. 이 시험은 `mode:=NORMAL` + 따로 만든 시험 DB로 한다(로드맵 6장 "시험 DB는 운영 DB와 따로").
- 구성: 브리지 · `pc/central` · fleet + 가짜 로봇(`fake_central:=false`), 가짜 작업대 고장(`scenario.faults` `arm_fail`)으로 HELD(`ARM_FAULT`)를 만든다.
- S1 ~ S3만(처리기 전): 버튼 → "거절: 처리 없음(NOT_IMPLEMENTED)".
- S6 뒤 (로드맵 #5 시험): HELD → 버튼 → PARTIAL(재고 빠짐, #6). HELD 0개 → 취소(Q-27, 2026-12-05, 그 전은 접수됨). 담는 중 · 팔 상태 모름 → 받음(버튼이 없으므로 `POST`를 직접, 또는 #7 스크립트). 이때 화면은 "fleet이 받음 · 결과 기다림"까지, `admin_action.result=ACCEPTED` · `final_result` 비어 있음이 기대값이다.
- #7(S4) 뒤: 화면이 "처리됨"까지 감. `admin_action.final_result=ACCEPTED`. (#5 시험에서는 기대하지 않는다.)
- 결과 모름 확인: fleet 서비스를 응답하지 않게 두면 카드에 "결과 모름 (확인 필요)", 알림 목록에 `COMMAND_UNCONFIRMED`.
- 완료 조건(로드맵 구현 가이드 1장): 브리지 · fleet `pytest`, 가짜 시나리오가 이전처럼 통과(브리지와 함께).

## 7. 사용자 결정 (2026-12-02)

**Q1. 순서**
- 결정: 로드맵 순서는 #4 · #6 → #5 → #7. #5가 #7보다 먼저 끝나므로 #7 스크립트는 D-05f 그대로 #5의 관리 API를 쓴다. 나눠서 옮길 조각은 없다(해당 없음). #4 · #6은 같은 브랜치에서 구현이 거의 끝났고, 주문 코어 처리기(S6)가 기다리던 #4 주문 코어 커밋 의존은 충족됐다.
- 까닭: D-05f와 맞고, #7이 커지지 않는다.
- 버린 안: 스크립트가 `/fleet/force_partial`을 직접 부름(D-05f에서 이미 버림: 늦은 `NOT_FOUND`, 기록 없음). #5 뒤쪽을 #7로 당기는 나누기.

**Q2. fleet `ReportCommand` 송신(`TODO(TT-27)`)**
- 결정: #7에서 `report_queue`에 명령 결과를 더한다(Hello 뒤에만, 포기 없이 다시 보냄, IR-22 · IR-40). `fleet_manager_node.py`는 fleet(Pode(AMR) 주행 관제) 담당에게 알리고 검토를 받는다.
- 한계: #5만 들어간 동안 화면은 "fleet이 받음"까지만 보이고 "처리됨"은 #7 뒤에 온다. 완료 기준 · 시험 기대(6장)를 이에 맞췄다.
- 까닭: IR-60이 정한 길이고, `report_queue.py`와 fleet 파일을 #7에서 한 번에 다루는 것이 안전하다.
- 버린 안: 브리지가 `accepted=true`를 끝 상태로도 씀(끝 상태를 쓰는 곳이 둘이 되고 `RobotCommand`에 맞지 않음). 6회차로 미룸.

**Q3. 이번에 여는 명령**
- 결정: `force_partial` · `fault_resolved`. [복구](`resume_arm`)는 L-01 때문에 열지 않는다.
- 까닭: `fault_resolved`는 fleet 쪽이 있고 스토리보드 4번 흐름에 필요하다.
- 버린 안: `force_partial`만. `resume_arm`까지.

**Q4. 브리지가 `final_result`를 직접 쓰는 경우(4.2 ③ ④ ⑤ ⑦)**
- 결정: fleet 거절은 `REJECTED`, 응답 없음 · 재시작은 `UNCONFIRMED`, 보내지 못함은 `REJECTED`. 새 사유 코드 없이 `detail`만. 명세 3.1 `command_result` 줄에 "이 세 경우는 브리지가 씀" 한 줄을 더한다.
- 화면은 두 층(4.5 표). 결과 모름만 알림 목록에도 오른다: 브리지가 `alert` 행을 연다(`COMMAND_UNCONFIRMED`, `event_id=request_id`로 `request_id`마다 하나).
- 까닭: 이미 있는 사건 · 상태 규칙(`UNCONFIRMED` → 끝 상태 한 번)에 들어맞고, 결과 모름은 다른 화면을 연 관리자도 놓치면 안 된다.
- 버린 안: 새 WS 사건 `command_ack`. 브리지가 쓰지 않고 화면이 30 s 뒤 스스로 "결과 모름"으로 둠. 새 사유 코드(`FLEET_NO_ANSWER`).
- **범위에 더해진 것 — 관리자 화면 알림 목록(보기만):** 알림 칸 · WS · 스냅샷은 4.10. 알림 닫기는 이번 범위 밖(관리 명령이 하나 더 필요). Q-07의 남은 부분 중 `alert_raised` · `alert_resolved` 칸이 이로써 정해진다. 로드맵 L-02(알림이 화면에 안 보임)가 풀린다.

**Q5. 버튼을 보일 보류 카드**
- 결정: 모든 HELD 카드에 버튼을 보이고, 받을지는 fleet이 판단한다. 더해서 카드에 보류 사유를 보인다: `trip_changed`에 `hold_reason`(HELD일 때 마지막 `status_history.reason`, 아니면 null), 관리자 스냅샷 운반 건에도 같은 칸, 카드에 "보류 · 팔 장애"(`words.js` 사유 말 표). 고객 WS · 스냅샷에는 싣지 않는다(시험으로 확인).
- 까닭: 판단은 fleet 몫(IR-60)이고, 사유가 보이면 관리자가 거절 이유를 짐작할 수 있다. #4 · #6의 SQL 변경은 이미 커밋돼 겹치지 않으므로, 트리거를 이번에 고쳐도 된다. 개발 DB를 다시 만들어야 한다.
- 버린 안: 사유로 버튼 보임을 가름(fleet 판단과 이중이 됨). 사유 표시를 다음으로 미룸.

**Q6. SB-17 (관리 명령 `request_id` 결과 캐시)**
- 결정: 확정. fleet 메모리 캐시(`fleet_manager/admin.py` `RequestCache`, 256건 · 600 s) + DB `admin_action.request_id` UNIQUE + 브리지 보내기 창 15 s. fleet이 다시 켜지면 캐시가 사라지는 빈틈은 한계로 적는다(4.6). 서비스 브리지 기술 조사 7장 SB-17을 "결정"으로 바꾼다(8장).
- 까닭: 창이 짧고, 끝난 운반 건에 다시 오면 주문 쪽이 `ORDER_STATE`로 거절한다.
- 버린 안: fleet 캐시를 파일 등에 남김(fleet 담당 파일이 커짐).

**Q7. 주문 코어 처리기 경계**
- 결정: 운반 중 Pode 장애 `ROBOT_FAULT` HELD에 `force_partial`이 오면 `ORDER_STATE` 거절. 팔 상태가 보이는 담는 중이면 거절(앱 `OPERATOR_ABORT` 길).
- 까닭: 앞의 것은 Pode가 움직일 수 없고 스토리보드상 [강제 출고 처리] 대상이다. 뒤의 것은 D-05f-1을 "그때는 받지 않음"으로 읽는다.

**Q8. 작은 확인**
- 결정(권장대로): `Idempotency-Key`를 그대로 `request_id`로(3.3 A, DDL 없음). 관리자 `?account=` + `ADMIN` · `DEV`만. 보내기 창 15 s · 화면 기다림 30 s(Q-09 임시 값). `GET /api/admin/commands/{request_id}` 추가.
- 버린 안: `idem_key` 칸 추가(3.3 B) · `payload` 식 인덱스(3.3 C).

**Q9. `FLEET_RESTART` 보류는 #5에서 받지 않음**
- 결정: `force_partial` 처리기는 `HELD(FLEET_RESTART)`를 받지 않는다. 다시 켜진 fleet은 그 건의 담은 수 · 로봇을 몰라 `ORDER_STATE` · `NOT_FOUND`로 답한다. 실제 처리는 로드맵 #16 "fleet 재시작 복구"에서 한다: fleet이 켜질 때(Hello 뒤) 브리지의 `list_board_trips`(`ListOpenTrips`, `OpenTrip`에 status · reason · robot_id · placed · missing이 이미 있어 메시지 변경은 없을 것으로 봄)로 HELD(`FLEET_RESTART` · `ARM_FAULT`) 건을 읽어 다시 묶지 않고 보류로 되살린다. #15와 함께 설계하고, fleet_manager_node.py에 클라이언트가 필요해 Pode(AMR) 주행 관제 담당(박정욱 님)과 협의한다. Q-04는 열림으로 두고 #16에서 푼다.
- 까닭: 관리 명령 PR이 contract · 팀원 파일에 걸려 늦어지지 않게 하고, 보류 되살리기는 재시작 복구 한 곳에서 풀기 위해.
- 버린 안: 브리지가 DB에 담은 수로 직접 끝냄(그 건이 central 주문판에 남아 fleet이 다시 묶어 결과가 갈림). #5에서 보류 되살리기(contract · 팀원 파일을 건드려 #5가 늦어짐).

## 8. 다른 문서 고칠 것

- **인터페이스 명세 3.1:** 관리 명령 줄에 본문 칸 · 오류 · GET 줄. `command_result` 줄에 "fleet 거절 · 결과 모름 · 보내지 못함 세 경우는 브리지가 씀"(Q4). `trip_changed`에 `hold_reason`(HELD일 때만, 고객 WS에는 없음). 새 사건 `alert_raised` `{alert_id, level, code, message, order_id, trip_id, robot_id, product_id, detail, created_at}` · `alert_resolved` `{alert_id, code, resolved_at}`(관리자 WS만). 관리자 스냅샷에 `alerts` · 운반 건 `hold_reason`.
- **설계 검토 사항 Q-07:** 남은 것 중 alert 칸을 결정으로 옮김(2026-12-02). `customer_notice`의 `kind`는 여전히 남음.
- **로드맵:** 순서를 #4 · #6 → #5 → #7로(3장 #5 · #7 행). B "흐름과 지금 상태" ③ 경로를 `/api/admin/commands/{command}`로. ⑥에 "fleet `ReportCommand` 송신은 #7(`TODO(TT-27)`), 그때까지 화면은 fleet이 받음까지". 4장 #5 행에 이 설계의 답. 7장 #7 행에 S4가 팀원 파일(`fleet_manager_node.py`)을 건드림. **8장 L-02**(알림이 화면에 안 보임)를 "#5로 풀림"으로 고침. 8장 L-01은 강제 처리 뒤에도 생길 수 있음(확인 창 문구로만 알림)을 덧붙임.
- **#4 · #6 설계(2026-12-02) 2장:** "강제 출고 계열의 재고 빼기는 #5가 이 설계의 함수를 다시 쓴다" → "#5는 `ReportTrip` 경로로 같은 함수를 지나므로 따로 부르지 않는다".
- **서비스 브리지 기술 조사 7.2 SB-17 · 백엔드 검토 목록 SB-17 줄:** "제안"을 "결정"(2026-12-02, Q6)으로.
- **주문 DB 설계 4.9 · `order_db.sql` `alert.code` 주석:** `request_id` = `Idempotency-Key`, `payload`의 `via` · `confirm`, 브리지가 쓰는 `final_result`(Q4). 웹 코드 목록에 `COMMAND_UNCONFIRMED` 더함. `ws_event.type` 주석에 `alert_raised` · `alert_resolved`.
- **통신 규칙 IR-61 · 설계 검토 사항:** D-05f-1 예외(팔 상태 모름일 때 로봇의 마지막 판단 없이 처리)를 IR-93 절차로 적음. 로드맵 검토 결과 2장의 남은 일과 같다.
- **`pc/service_bridge/README.md`:** 관리 명령 경로, 보내기 타이머, 관리자 화면 `?account=`, 알림 사건.
- **기능 목록(Google 시트, 사용자에게 요청):** 관리자 알림 목록(SCR-08 · 10 범위)이 이번에 보기만 들어감을 알림. 그 밖에는 고칠 것 없음. SCR-12 · CEN-09는 이미 D-05f를 반영함.
