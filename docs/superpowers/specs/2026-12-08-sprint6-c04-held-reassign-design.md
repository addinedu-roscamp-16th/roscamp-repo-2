# 스프린트 6 C-04 설계: H-6 반영 · 재배정 대기 · HELD 사유 검사 · U-02 전환

- 상태: **승인 (2026-12-08 사용자, 8장 검토 의견을 9장대로 반영한 뒤).** 2장 · 9장은 사용자가 정함. "내 판단"으로 적은 것은 고칠 수 있음.
- 근거: `reports/스프린트_6회차/주문-운영-로드맵.md` v0.6 2장 · 4-2 줄 B · 5장 U-02 · U-03, `docs/설계/설계_검토_사항.md` Q-27(바뀐 결정 · 다시 고칠 곳), fleet 개발 요청 8판 4장 · 6장 시험 표, Phody H-6
- 기준: `feat/sprint6-order-manage` `9eea0be` (contract 1.7, 인터페이스 명세 v0.11)
- 크기: 중간 (주문 코어 · 브리지 · DB 한 줄 · 개발자 스크립트 · 웹 문구 · 문서). 메시지 형 변경 없음
- 줄: B (C-04 → C-03 → C-07). 이 PR이 줄 B의 첫 PR입니다.

## 1. 의도

12-07에 H-6을 정했습니다. 관리자가 팔 장애 보류 0개를 끝내도 주문을 취소하지 않습니다. Pode만 풀고, 주문은 로봇 없는 담기 일시 중지로 둡니다. 이 상태가 **재배정 대기**입니다. 12-08 U-02에서 취소는 개발자 강제 종료만 하도록 정했습니다.

지금 코드는 둘 다 맞지 않습니다.
- 주문 코어는 관리자 버튼 0개를 모두 취소(`aborted`)로 끝냅니다.
- 브리지는 보고의 상태 쌍만 봅니다. 그래서 사유 없는 HELD → CANCELLED는 통과하고, H-6 보고(HELD → FILLING_PAUSE)는 버립니다.

이 PR은 다음을 맞춥니다.
1. 관리자 버튼 0개는 재배정 대기로 갑니다.
2. 개발자 강제 종료(`/fleet/abort_trip`)는 0개면 취소하고, 1개 이상이면 `OPERATOR_ABORT` 일부 출고로 끝냅니다.
3. 브리지는 HELD에서 나가는 두 길을 사유 · 로봇 조건으로 검사합니다.

C-03은 다음 날 이 위에 올라갑니다. 인식 부족 0개도 재배정 대기로 보내고, [담기 재개] · [보충 불가]로 나오는 길을 만듭니다. Phody RQ-H6(`short_no_pick`)은 C-03 뒤에 켭니다.

## 2. 정한 것 (2026-12-08 사용자)

| 물음 | 안 | 고른 것 · 까닭 |
|---|---|---|
| U-03 사유 검사 위치 | 안 1: `transitions.py`에 판정 함수 하나, 브리지와 대역이 함께 부름 / 안 2: `reports.py`에만 조건문 | **안 1.** 대역 `board_trips_stub.py`의 "진짜 브리지는 거절" 경고가 실제와 같아짐. SB-03(확정 항목)을 바꾸는 것도 승인 |
| `abort_trip` 1개 이상의 끝 보고 사유 | 가: `OPERATOR_ABORT` / 나: `FORCED_PARTIAL`(명세 문구 "force_partial과 같음") | **가.** 개발자 종료가 앱이든 스크립트든 같은 사유. 기록에서 관리자 처리와 나뉨 |
| 재배정 대기를 어느 PR에서 만드나 | 1: C-04에서 상태 자체를 만들고 관리자 0개가 들어감, C-03은 인식 부족 진입 · 나오는 길 / 2: C-04는 취소 유지, C-03에서 전부 | **1.** 재배정 대기를 한 번만 만듦. C-04 병합 ~ C-03 병합 사이(하루)에는 관리자 0개 건이 [담기 재개]로 나올 길이 없음(개발자 강제 종료로는 끝낼 수 있음, 다음 줄). 둘 다 12-11 시험 전에 들어감 |
| `abort_trip`이 재배정 대기 건도 받나 | 받음: 재배정 대기 목록에서 찾아 취소 / 받지 않음: `FORCE_NOT_HELD` | **받음.** 시험 중 막힌 건을 개발자가 언제든 정리함. U-02(취소는 개발자 강제 종료만)와 맞음 |

## 3. 목표 · 하지 않는 것 · 실패로 보는 것

**목표**
- 관리자 버튼 0개(4-1 표의 `force_partial` 두 길)는 재배정 대기로 끝나고 주문은 살아 있습니다. `/fleet/force_ship`의 0개는 거절해 확인 창이 있는 `force_partial`로 모읍니다(9장 P1-3).
- `/fleet/abort_trip`이 처리됩니다. `abort_trip.py`는 이 명령을 보냅니다.
- 브리지는 HELD → FILLING_PAUSE(로봇 빈 값만)를 받습니다. HELD → CANCELLED는 `OPERATOR_ABORT`만 받습니다.
- 같은 상태(FILLING_PAUSE)에서 `robot_id`가 빈 값인 보고도 DB 로봇 연결을 지웁니다. C-03의 인식 부족 0개가 이 길을 씁니다.

**하지 않는 것**
- `hello.py`: 재시작 뒤 재배정 대기를 유지하는 일. 다음 주, 줄 A RQ-F1과 짝입니다. 그때까지 fleet을 다시 켜면 재배정 대기 건이 다시 묶일 수 있습니다. 4차 시험에서 fleet 재시작은 뺍니다(fleet 개발 요청 4장).
  - **사용 조건 (9장 P1-2):** RQ-F1이 들어오기 전에는 재배정 대기 건이 남은 채 fleet을 다시 켜지 않습니다. 다시 켜야 하면 먼저 재배정 대기 건을 `abort_trip`으로 모두 끝냅니다. 이 절차를 C-20 확인 목록과 운영 안내에 넣습니다.
- 인식 부족 0개 진입, [담기 재개] · [보충 불가], 재배정 대기 화면 표시: C-03.
- `/fleet/manual_ship`: C-05 · RQ-F8.
- `.srv` · `.msg`, contract: 바꾸지 않습니다. 명세 4.4 머리 주석과 `.srv` 주석 차이는 `.srv`를 건드리는 PR에서 맞춥니다.
- 웹에 [개발자 강제 종료] 버튼을 만드는 일. `abort_trip`은 스크립트로만 보냅니다.

**실패로 보는 것**
- 재배정 대기 주문이 같은 Pode나 다른 Pode에 곧바로 다시 묶여 팔이 움직임. 12-04 R-2가 다시 나는 것입니다.
- 개발자 강제 종료가 경고 없이 재배정 대기가 됨. 스크립트 전환이 주문 코어보다 늦을 때 생깁니다.
- 브리지가 정상 보고를 거절함. 앱 `OPERATOR_ABORT` 취소(FILLING → CANCELLED), 결품 0개 취소(`NOTHING_TO_FILL`), FLEET_RESTART 보류 뒤 이어서 진행 같은 보고입니다.

## 4. 설계

### 4-1. 주문 코어 (`pc/fleet_core/fleet_core/orders/orchestrator.py`)

관리자 · 개발자 명령의 결과는 다음과 같습니다.

| 들어오는 길 | 대상 상태 | 담은 것 0개 | 1개 이상 |
|---|---|---|---|
| `force_partial` | 팔 장애 보류 · 담는 중 | **재배정 대기** (지금: 취소) | 일부 출고 `FORCED_PARTIAL` (그대로) |
| `force_partial` | 팔 상태 모름 담기 | **재배정 대기** (지금: 취소) | 일부 출고 `FORCED_PARTIAL` (그대로) |
| `force_partial` | 팔 장애 보류 · 교환 중 | 해당 없음 (바구니가 이미 출고대에 있음) | 일부 출고 `FORCED_PARTIAL` (그대로) |
| `/fleet/force_ship` (`on_force_ship`) | 팔 장애 보류 · 담는 중 | **거절** `FORCE_NOT_HELD` (지금: 취소). 보류는 그대로 둠. 0개는 확인 창이 있는 `force_partial`로 처리(9장 P1-3) | 출고 (그대로) |
| `abort_trip` (새로) | `force_partial`과 같은 세 상태 | 취소 `OPERATOR_ABORT` | 일부 출고 `OPERATOR_ABORT` (2장 "가") |
| `abort_trip` (새로) | 재배정 대기 (로봇 없음) | 취소 `OPERATOR_ABORT`. 재배정 대기 목록에서 빼고 끝 보고(`ReportOrderCmd`, CANCELED). 로봇이 없으므로 `ArmResetCmd` · `ReleaseCmd`는 내지 않음 | 해당 없음 (재배정 대기는 늘 0개) |
| 앱 `OPERATOR_ABORT` 결과 | 담는 중 | 취소 `OPERATOR_ABORT` (그대로) | 일부 출고 `OPERATOR_ABORT` (그대로) |

- `on_trip_command`는 `force_partial`과 `abort_trip`을 받습니다. 그 밖의 명령은 지금처럼 `FORCE_NOT_IMPLEMENTED`입니다. 거절 코드(`FORCE_NOT_HELD` · `FORCE_UNKNOWN_ORDER`)와 FLEET_RESTART 보류 거절은 두 명령이 같습니다.
- `abort_trip`은 끝에 `forced` 대신 `aborted` 표시를 씁니다. 그러면 기존 `_report_final`이 `end_reason=OPERATOR_ABORT`를 붙입니다. 교환 중 경우도 `aborted`입니다.
- **재배정 대기로 보내기**(새 내부 처리 하나). 순서는 지금 0개 취소 길(`_finish_fill`의 CANCELED 갈래)과 같습니다. 끝 보고 대신 상태 보고를 냅니다.
  1. `ArmResetCmd(robot)`.
  2. 운반 건 상태 보고 `FILLING_PAUSE`, `robot_id` 빈 값. 이 보고는 끝 보고가 아니라 진행 보고(`ReportTripCmd`) 길로 나갑니다. 사유는 아래 "내 판단"을 봅니다. `placed`는 담은 수 그대로(0), `missing`은 빈 값입니다. `qty_missing`은 [보충 불가] 때만 씁니다(U-13, 2026-12-08 정함). 앞선 HELD 보고가 실은 전량 못 담음은 이 보고로 0이 됩니다.
  3. 주문을 로봇에서 떼어 **재배정 대기 목록**에 넣습니다. 보류 목록(`_holds`)에서는 빼고, 최종 집합(`_final`)에는 넣지 않습니다(끝나지 않은 주문).
     - **주의:** 재배정 대기 주문은 central 주문판에 그대로 남습니다. central은 끝 상태 보고에서만 주문판에서 빼고(`pc/central/central/board.py`), `ReportTripCmd`는 브리지로만 갑니다. 그래서 로봇에서 떼기만 하면 `_waiting_orders()`가 다음 틱에 그 건을 대기 주문으로 세어 풀려난 Pode에 다시 묶습니다(R-2). `_waiting_orders()`에서 `_holds`처럼 **재배정 대기 목록을 명시적으로 뺍니다.**
  4. 로봇 stage · held를 비우고 `ReleaseCmd(robot)`. Pode는 빈 바구니를 실은 채 보통 흐름으로 돌아갑니다.
- C-03이 쓸 수 있게 재배정 대기 목록에서 주문을 찾는 함수와 꺼내는 함수를 둡니다. C-04는 넣기만 합니다.
- 재배정 대기 목록은 메모리에만 있습니다. fleet을 다시 켜면 사라지고, 되살리기는 RQ-F1(다음 주)이 합니다.

**내 판단 (고칠 수 있음): 재배정 대기 보고의 사유**
- 원래 보류 사유인 `ARM_FAULT`를 그대로 싣습니다. 팔 상태 모름 길도 `ARM_FAULT`입니다.
- 새 코드는 만들지 않습니다. 재배정 대기는 "`FILLING_PAUSE` + `robot_id` 빈 값"으로 가립니다(fleet 개발 요청 RQ-F1 4번 · Phody 7-3과 같은 정의).
- C-03의 인식 부족 0개는 `RECOGNITION_ERROR`를 싣습니다. 화면은 사유로 "왜 기다리는지"를 보여 줄 수 있습니다.
- 기존 `REASSIGN`은 DB 설계에서 "→ 접수됨 되돌림"이라는 뜻이라 쓰지 않습니다.

### 4-2. 브리지 판정 (`pc/service_bridge/service_bridge/core/transitions.py`)

- 전이 표 `HELD`에 `FILLING_PAUSE`를 더합니다.
- 새 함수를 둡니다: `rejection(prev: str, new: str, reason: str, robot_id: str) -> str`.
  - 허용이면 `""`, 거절이면 `"NOT_ALLOWED"`를 돌려줍니다.
  - 규칙은 순서대로 셋입니다.
    1. `is_allowed(prev, new)`가 거짓이면 거절합니다.
    2. `prev == "HELD"`이고 `new == "CANCELLED"`이면 `reason == "OPERATOR_ABORT"`일 때만 받습니다.
    3. `prev == "HELD"`이고 `new == "FILLING_PAUSE"`이면 `robot_id == ""`일 때만 받습니다.
- `is_allowed`는 남깁니다. 이 PR 뒤에는 `rejection`의 1단계와 `test_transitions.py`가 씁니다(지금 쓰는 곳은 `reports.py` · `board_trips_stub.py` · 시험 셋).
- 주석 "HELD → CANCELLED: 보류 · 0개 일부 출고 강제 처리는 취소로 끝남(Q-27, 2026-12-05)"을 U-02 기준으로 고칩니다.

### 4-3. 브리지 보고 반영 (`core/reports.py`)

- 5단계 `is_allowed(cur, rep.status)`를 `rejection(cur, rep.status, rep.reason, rep.robot_id)`로 바꿉니다. 거절 처리는 지금처럼 `_late(..., "NOT_ALLOWED")`입니다. 응답은 `accepted=true`, `LATE_REPORT`, 알림입니다(IR-24 그대로).
- 같은 상태 보고 갈래에 한 가지를 더합니다. `rep.status == cur == "FILLING_PAUSE"`이고 `rep.robot_id == ""`이며 DB `robot_id`가 있으면, 번호 · 수량과 함께 `trip.robot_id = NULL`을 씁니다. 이력은 쓰지 않습니다. 다른 상태의 같은 상태 보고는 지금처럼 `robot_id`를 건드리지 않습니다.
- 주문 요약(`order_summary`)은 고치지 않습니다. FILLING_PAUSE는 로봇이 있든 없든 같은 주문 상태입니다.

### 4-4. 시험용 대역 (`pc/service_bridge/service_bridge/tools/board_trips_stub.py`)

- `rejection_note(prev, new, trip_id)`가 `rejection(prev, new, reason, robot_id)`를 부르게 합니다. `_on_report_trip`이 `request.reason` · `request.robot_id`를 넘깁니다. 경고 문구에 사유를 붙입니다.

### 4-5. 관리 명령 · DB · 스크립트

- 브리지 `core/admin_commands.py` `COMMANDS`에 `"abort_trip": CommandSpec("TripCommand", "trip_id", "ABORT_TRIP")`를 더합니다. contract 대조 시험이 이 이름을 확인합니다.
- `design/db/order_db_extra.sql` `ck_admin_action_action`의 주문 조치에 `'ABORT_TRIP'`을 더합니다. 이미 있는 DB에 적용하는 방법은 `design/db/README.md`의 기존 절차를 따릅니다. 절차가 없으면 계획에서 정합니다.
- `pc/service_bridge/service_bridge/tools/abort_trip.py`는 `/api/admin/commands/abort_trip`으로 보냅니다. 본문 · 다시 보내기 · 결과 읽기는 그대로입니다. 스크립트 시험의 주소 기대값도 고칩니다.
- 같은 스크립트의 후보 목록(`candidates()`)에 "로봇 없는 담기 일시 중지(재배정 대기)" 건을 더하고, 목록에 그렇게 표시합니다. 지금은 FILLING · HELD와 팔이 이어진 건만 보입니다.
- **결과 확인 (9장 P1-1):** `abort_trip.py`는 `final_result=ACCEPTED` 뒤에도 DB 운반 건 상태(`GET /api/admin/commands/{request_id}`의 `trip_status`)가 끝(`CANCELLED` · `PARTIAL`)이 될 때까지 기다립니다. 기다리는 한도 안에 바뀌지 않으면 "fleet은 받았으나 DB에 반영되지 않음, 알림(`LATE_REPORT`) 확인"과 종료 코드 3을 냅니다. (구현 확인 2026-12-08, 최종 검토: 1개 이상은 HELD → `TRANSPORTING` → 교환 끝 뒤 `PARTIAL`이라 끝까지 기다리면 정상도 3이 되기 쉬움. 그래서 `TRANSPORTING`도 DB 반영으로 보고 0을 냄. 그 밖의 상태(`HELD` · `FILLING` · `FILLING_PAUSE`)로 한도가 지나면 3이고, 안내에 "교환 중이던 건은 교환이 끝날 때까지 HELD일 수 있음"을 함께 적음)
- **순서 (로드맵 2-2 "U-02 전환 순서"):** 스크립트 전환과 주문 코어 변경은 같은 PR에 넣습니다. 커밋을 나눈다면 스크립트 · `COMMANDS` · CHECK가 주문 코어보다 먼저입니다.
- **배포 순서 (9장 P1-4): DB → 브리지(스크립트 포함) → fleet.**
  1. DB: 지우지 않고 CHECK만 바꿉니다(`ALTER TABLE admin_action DROP CONSTRAINT ck_admin_action_action, ADD CONSTRAINT ck_admin_action_action CHECK (...)`, 한 트랜잭션). 기존 줄은 모두 새 조건을 지킵니다. 정확한 SQL은 계획에 넣고, PR 설명에 적습니다.
  2. 브리지 · 스크립트: 스크립트는 브리지 꾸러미(`service_bridge/tools`)라 함께 바뀝니다. fleet이 옛 판인 동안 `abort_trip`은 `NOT_IMPLEMENTED`로 거절되어 아무 일도 일어나지 않고 화면 · 스크립트에 보입니다. `force_partial`은 옛 동작(0개 취소) 그대로입니다.
  3. fleet: 새 판이 되면 모두 새 동작입니다.
  - 위험한 조합(새 fleet + 옛 스크립트)은 이 순서로는 생기지 않습니다. fleet 실행 PC가 다를 수 있으므로, 이 순서를 PR 설명과 12-09 알림 글에 적습니다.
- 누가 보낼 수 있나: 관리 명령 API 권한(`ADMIN` · `DEV`)을 그대로 씁니다. 화면 버튼은 없습니다(**내 판단**. TEST 모드 · DEV 전용으로 막을지는 정하지 않았고, 이 PR에서는 막지 않음).

### 4-6. 웹 문구 (`pc/service_bridge/service_bridge/web/static/common/words.js`)

- `CONFIRM_TEXT.force_partial` 첫 줄의 "담은 것이 없으면 주문을 취소합니다"를 재배정 대기 문구로 바꿉니다. 예: "담은 것이 없으면 주문은 재배정 대기로 남고 Pode는 풀립니다".
- H-6은 "관리자가 바구니 빔 · 쥔 상품 정리를 확인한다"고 했습니다. 그래서 확인 상자 문구(`check`)에 "바구니가 비었고 팔이 쥔 상품이 없음"을 더합니다. 팔 장애 · 팔 상태 모름 두 길이 같은 확인 창을 씁니다(9장 P1-3). (구현 확인 2026-12-08: 화면 버튼은 DB가 HELD일 때만 나와 팔 상태 모름(DB FILLING) 길은 화면 버튼이 없음. 개발자 경로는 `abort_trip`. 화면 경로는 C-03에서 다룸) 정확한 문구는 계획에서 정하고 사용자가 봅니다.
- 확인 상자를 체크하지 않으면 보낼 수 없어야 합니다. 지금 화면이 이미 그렇게 막는지 확인하고, 막지 않으면 막습니다. 웹 시험에 넣습니다.
- 웹 시험(`pc/service_bridge/service_bridge/web/static/test/admin.test.js`)의 문구 기대값도 고칩니다.

### 4-7. 문서

| 문서 | 고칠 것 |
|---|---|
| `docs/설계/서비스_브리지_기술_조사.md` 7장 SB-03 | HELD → FILLING_PAUSE(로봇 빈 값만), HELD → CANCELLED는 `OPERATOR_ABORT`만. 판정 함수 위치. "확정 항목 변경 (2026-12-08 사용자, U-03)". 판 올림 · 변경 이력 |
| `docs/superpowers/specs/2026-11-18-order-db-design.md` | 5절 허용 전이 표 HELD 줄, 259행 HELD 설명(관리자 0개 = 재배정 대기), `trip.reason` 설명의 `OPERATOR_ABORT`, 4.9 관리 조치에 `ABORT_TRIP` |
| `pc/fleet_core/fleet_core/orders/pseudocode.md` | 관리자 0개 → 재배정 대기, `abort_trip` |
| `docs/설계/인터페이스_명세.md` | 3.1 "지금 받는 명령"에 `abort_trip`. 3.3 `abort_trip` 줄의 "지금 `NOT_IMPLEMENTED` · 스크립트는 `force_partial`" 꼬리를 지우고 1개 이상 사유를 `OPERATOR_ABORT`로. 4.4 `TripCommand` 설명의 "1개 이상이면 force_partial과 같음"을 "일부 출고, 사유 `OPERATOR_ABORT`"로 |
| `docs/설계/설계_검토_사항.md` Q-27 | "다시 고칠 곳 (U-02)" 줄을 "고친 곳"으로 옮김(이 PR 커밋). 기능 목록 시트는 사용자 몫으로 남김 |
| `docs/설계/통신_규칙.md` | 규칙 변경 없음. IR-24는 그대로 |

## 5. 시험

**주문 코어** (`pc/fleet_core/test/`)
- 4-1 표의 각 줄. 특히 다음을 봅니다.
  - 관리자 0개 두 길(`force_partial` 팔 장애 · 팔 상태 모름): 재배정 대기 보고(`FILLING_PAUSE`, `robot_id` 빈 값, `ARM_FAULT`), `ReleaseCmd`, `ReportOrderCmd` 없음.
  - `force_ship` 담는 중 0개: 거절(`FORCE_NOT_HELD`), 보류 · 로봇 연결 그대로, 출력 없음. 1개 이상은 지금처럼 출고.
  - 이어지는 배정 단계에서 그 주문이 어느 Pode에도 묶이지 않음(central 주문판에 남아 있는 채로). R-2가 다시 나지 않는지 보는 시험입니다.
- `abort_trip` 0개 → CANCELED(`OPERATOR_ABORT`). 1개 이상 → PARTIAL(`OPERATOR_ABORT`). 교환 중 → PARTIAL(`OPERATOR_ABORT`).
- `abort_trip`이 FLEET_RESTART 보류 · 모르는 건을 `force_partial`과 같은 코드로 거절함.
- `abort_trip`이 재배정 대기 건을 CANCELED(`OPERATOR_ABORT`)로 끝내고, 팔 · Pode 명령은 내지 않으며, 그 주문이 재배정 대기 목록에서 빠짐. `force_partial`은 재배정 대기 건을 지금처럼 `FORCE_NOT_HELD`로 거절함.
- 앱 `OPERATOR_ABORT` 결과 시험은 그대로 통과해야 합니다.

**fleet 노드** (`pc/fleet_manager/test/test_node_admin.py`)
- `T-abort_trip`은 모르는 건이라 처리 뒤에도 `REJECTED`일 수 있습니다(거절 코드만 `NOT_IMPLEMENTED`에서 모르는 건 코드로 바뀜). 시험이 거절 코드를 보면 기대값을 고치고, 박정욱 님 파일이라 리뷰를 부탁합니다. 고칠 것이 없으면 이 파일은 건드리지 않습니다.

**브리지** (`pc/service_bridge/test/`, DB 필요)
- `rejection` 단위 시험:
  - HELD → CANCELLED: `OPERATOR_ABORT`는 받음, 빈 사유 · `NOTHING_TO_FILL`은 거절.
  - HELD → FILLING_PAUSE: 로봇 빈 값은 받음, 로봇이 있으면 거절.
  - FILLING → CANCELLED(`OPERATOR_ABORT` · `NOTHING_TO_FILL`)은 받음.
  - HELD → ASSIGNED · FILLING · TRANSPORTING(이어서 진행)은 받음.
- `reports.py` 반영:
  - HELD → FILLING_PAUSE(로봇 빈 값)면 DB 로봇 연결이 지워짐.
  - FILLING → FILLING_PAUSE(로봇 빈 값, 팔 상태 모름 길)면 로봇 연결이 지워짐(지금도 허용 · 상태가 바뀌는 갈래에서 지움, 확인용).
  - 사유 없는 HELD → CANCELLED는 `LATE_REPORT(NOT_ALLOWED)` · 알림.
  - FILLING_PAUSE → FILLING_PAUSE(로봇 빈 값)면 로봇 연결이 지워지고 이력은 늘지 않음.
  - `FLEET_RESTART` 보류 뒤 `OPERATOR_ABORT` 취소가 반영됨.
- 관리 명령: `abort_trip` 받음 · `admin_action.action = 'ABORT_TRIP'`, 같은 키 두 번이면 한 번만 반영.
- CHECK 바꾸는 SQL(4-5)을 옛 CHECK가 걸린 DB에 적용해도 기존 줄이 남고 `ABORT_TRIP`이 들어감.
- 대역: `rejection_note`가 사유 없는 HELD → CANCELLED에 경고를 냄.

**스크립트 · 웹**
- `abort_trip.py` 시험의 주소 기대값, 후보 목록에 재배정 대기 건이 나옴.
- `abort_trip.py`: `ACCEPTED` 뒤 `trip_status`가 끝이거나 `TRANSPORTING`이 되면 종료 코드 0, 한도 안에 끝이 되지 않으면 종료 코드 3과 "DB에 반영되지 않음" 안내(9장 P1-1).
- `admin.test.js`: 확인 창 문구, 확인 상자를 체크하지 않으면 보내지 않음.

**하지 않는 시험**
- fleet 재시작 뒤 재배정 대기 유지: 다음 주 RQ-F1.
- [담기 재개]로 다시 배정: C-03.

## 6. 담당자 · 알릴 것

- **신초희 님 (Phody):** 관리자 0개 처리 뒤 팔에 가는 명령은 지금과 같은 `ArmResetCmd`입니다. 달라지는 것은 주문이 취소되지 않고 재배정 대기로 남는 것, 그리고 [복구] 안내(L-01)가 그대로라는 것입니다. RQ-H6은 C-03 뒤에 켭니다.
- **박정욱 님 (fleet):** fleet 노드 코드는 바꾸지 않습니다(`abort_trip`은 이미 `TRIP_COMMANDS`에 있음). `test_node_admin.py`의 기대값만 바뀌니 리뷰를 부탁합니다. Pode는 `ReleaseCmd`로 풀립니다. 빈 바구니 Pode가 보통 흐름으로 돌아가는지는 가짜 fleet 시나리오로 함께 확인합니다.
- **사용자:** 기능 목록 시트 CEN-09 · PHD-09 · SCR-12(Q-27).

## 7. 구현자에게 맡기는 것

- 재배정 대기 목록의 자료 구조와 이름, 찾기 · 꺼내기 함수 이름. C-03 계획이 이 이름을 씁니다.
- `rejection`의 거절 코드를 문자열로 둘지 상수로 둘지.
- DB 기존 인스턴스에 CHECK를 바꿔 적용하는 방법(4-5).
- 웹 확인 창의 정확한 문구(사용자 확인).

## 8. 검토 의견

2026-12-08 · 기준 코드 `9eea0be`. 관리자 처리와 개발자 강제 종료를 분리하는 방향은 U-02와 일치합니다. 아래 항목은 구현 승인 전 보완 의견입니다.

### 구현 승인 전 보완

1. **[P1] 브리지의 취소 반영을 확인한 뒤 central과 스크립트에서 종료를 처리합니다.** 브리지가 보고를 반영하지 않아도 `LATE_REPORT`와 `accepted=true`를 함께 반환합니다. 현재 fleet은 이 사유를 버리고 취소 보고를 central로 넘깁니다. C-04에서 이 응답을 구분하거나, 이를 처리하는 변경을 배포 선행조건으로 둡니다. 스크립트는 `ReportCommand=ACCEPTED`와 DB의 `CANCELLED` 반영을 구분합니다. [fleet 응답 처리](../../../pc/fleet_manager/fleet_manager/fleet_manager_node.py#L814) · [보고 대기열](../../../pc/fleet_manager/fleet_manager/report_queue.py#L166) · [스크립트 결과 판정](../../../pc/service_bridge/service_bridge/tools/abort_trip.py#L179)
2. **[P1] RQ-F1이 들어오기 전의 재시작 후 배정 조건을 정합니다.** fleet이 꺼지면 메모리의 재배정 대기 목록이 사라집니다. 현재 `Hello`는 로봇 연결이 비어 있는 `FILLING_PAUSE`도 재시작 보류로 바꾸고, central 주문판에는 운반 건 상태가 없습니다. RQ-F1을 기능 활성화 조건으로 두거나, 그전에는 재배정 대기 건을 확인할 때까지 재시작 후 배정을 막는 절차를 명시합니다. [브리지 Hello](../../../pc/service_bridge/service_bridge/core/hello.py#L78) · [central 주문판 발행](../../../pc/central/central/central_node.py#L215)
3. **[P1] 관리자 0개 처리 세 경로에 빈 바구니와 쥔 상품 정리 확인을 적용합니다.** 현재 설계는 `force_partial` 확인 창에 빈 바구니 문구를 추가합니다. 별도 `/fleet/force_ship` 경로에서도 누가 두 조건을 확인하는지 정합니다. 팔 상태 모름 경로의 0개는 마지막 진행 보고의 값이므로, 실제 바구니와 쥐고 있던 상품을 확인하기 전에는 Pode를 풀지 않는 조건과 시험을 추가합니다. [U-02 결정](../../../reports/스프린트_6회차/주문-운영-로드맵.md#L292) · [force_ship 서비스 경로](../../../pc/fleet_manager/fleet_manager/fleet_manager_node.py#L710)
4. **[P1] 같은 PR에 넣는 조건을 실제 배포 순서로 구체화합니다.** 구버전 스크립트와 새 fleet을 함께 쓰면 취소 대신 재배정 대기가 되고, 새 스크립트와 구버전 fleet을 함께 쓰면 `NOT_IMPLEMENTED`를 받습니다. 기존 DB에서는 `ABORT_TRIP`을 허용하는 CHECK를 먼저 적용해야 합니다. 기존 데이터 보존 여부, DB 변경, 브리지·fleet·스크립트의 전환 시점과 버전이 섞여 있는 동안 명령을 차단하는 방법을 적습니다. [DB 적용 안내](../../../design/db/README.md#L18)

### C-03 연동 보완

- **[P2] 같은 상태에서 로봇 연결을 해제해도 열린 화면을 갱신합니다.** `FILLING_PAUSE` 상태를 유지하며 `robot_id`만 비우면 현재 DB 트리거는 `trip_changed`를 발행하지 않습니다. C-03에서 재배정 대기 표시나 버튼을 `robot_id`로 구분한다면, 연결 해제 사건을 보내거나 스냅샷을 다시 읽는 경로와 화면 시험을 명시합니다. [DB 이벤트 트리거](../../../design/db/order_db_extra.sql#L419)

검토 때 기준 코드의 관련 단위 시험 152개가 통과했습니다. `LATE_REPORT` 뒤 central 취소 보고가 생성되는 동작은 별도로 재현했으며, DB 통합 동작은 SQL과 코드로 대조했습니다.

## 9. 검토 반영 (2026-12-08 사용자 결정)

8장 의견을 코드에서 확인했습니다(모두 맞음). 사용자가 아래 제안대로 정했고, 본문 3 · 4 · 5장에 반영했습니다.

| 의견 | 확인 | 정한 것 | 반영 |
|---|---|---|---|
| P1-1 브리지 취소 거절 뒤 central 처리 | fleet은 `accepted=true`면 결과가 `LATE_REPORT`여도 끝을 central에 알림(`report_queue.py` `answer`). DB는 HELD, central · fleet은 끝. C-04 뒤에는 사유 없는 HELD → CANCELLED를 내는 곳이 없어 버그 · 판 섞임에서만 남 | **알아내는 장치만 C-04에 넣음.** 스크립트가 DB 반영까지 확인, 브리지 시험에 거절 → 알림. fleet이 `LATE_REPORT`면 central에 알리지 않게 바꾸는 일은 하지 않음(주문이 central 주문판에 남아 재시작 때 다시 묶이는 더 나쁜 결과) | 4-5 결과 확인, 5장. 알려진 한계는 아래 |
| P1-2 RQ-F1 전 재시작 | `Hello`가 로봇 없는 FILLING_PAUSE를 재시작 보류로 바꿈, 주문판에 상태 칸 없음 | **재시작 전 절차로 막음.** 재배정 대기 건을 `abort_trip`으로 끝낸 뒤 fleet 재시작. C-20 확인 목록 · 운영 안내에 넣음. 코드로 막기는 RQ-F1 · `hello.py`(다음 주) | 3장 사용 조건 |
| P1-3 관리자 0개의 바구니 · 쥔 상품 확인 | `/fleet/force_ship`은 웹 · 브리지 경로가 없어 `ros2 service call`로만 부름. 팔 상태 모름 0개는 마지막 진행 값 | **`force_partial` 확인 창 하나로 모음.** 확인 상자에 "바구니가 비었고 팔이 쥔 상품이 없음", 체크 없이 못 보냄. `force_ship` 담는 중 0개는 거절(`FORCE_NOT_HELD`) | 3장 목표, 4-1 표, 4-6, 5장 |
| P1-4 배포 순서 · 판 섞임 | 스크립트는 브리지 꾸러미라 브리지와 함께 바뀜 | **DB → 브리지(스크립트 포함) → fleet.** DB는 CHECK만 바꿈(데이터 보존). 브리지만 새 판인 동안 `abort_trip`은 `NOT_IMPLEMENTED`로 보이게 거절 | 4-5 배포 순서, 5장 |
| P2 같은 상태에서 로봇 연결만 지울 때 화면 | 트리거는 상태가 바뀔 때만 `trip_changed`. C-04의 HELD → FILLING_PAUSE는 상태가 바뀌어 갱신됨 | **C-03에서 함.** 트리거가 `OLD.robot_id IS DISTINCT FROM NEW.robot_id`에도 사건을 내게 하고 화면 시험을 넣음 | 아래 C-03 연동 |

**알려진 한계 (P1-1)**
- 브리지가 끝 보고를 `LATE_REPORT`로 거절해도 fleet은 central에 끝을 알립니다. 이때 DB 운반 건은 HELD로 남고, 주문 코어는 그 주문을 모르므로 `abort_trip`으로도 끝낼 수 없습니다. 관리자는 `LATE_REPORT` 알림으로 알게 됩니다. 이것은 C-04에서 생긴 문제가 아니라 IR-24(늦은 보고는 받고 알림) 전반의 성질입니다. 정리 방법(DB 손 정리 절차 또는 브리지 복구 명령)은 따로 정합니다. 설계 검토 사항에 열린 항목으로 올리는 것은 C-04 PR에서 합니다.

**C-03 연동**
- 같은 상태(FILLING_PAUSE)에서 `robot_id`만 비우는 보고(인식 부족 0개)는 지금 트리거로는 화면 사건이 나지 않습니다. C-03에서 `order_db_extra.sql` `fn_notify_change`의 운반 건 조건에 `robot_id` 변화를 더하고, 재배정 대기 표시 · 버튼 화면 시험을 함께 넣습니다.
- C-03은 C-04의 재배정 대기 목록 찾기 · 꺼내기 함수(7장, 이름은 C-04 계획에서 정함)를 씁니다.

