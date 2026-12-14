# 스프린트 6 C-09a 설계: fleet 사건 알림 받기 최소분 (`ReportEvent`)

- 상태: **2판 (2026-12-10).** 2장은 사용자가 정함(U-04 · ②~⑤, 12-10). "내 판단"으로 적은 것은 고칠 수 있음.
- 1판(12-10): 초안. 2판(12-10): Codex 교차 검토 여덟 지적을 코드로 확인하고 반영(사용자 승인). 1 실패 단계 상한(원래 있던 결함, 대기열 전체), 2 재시도 중 WARN도 버릴 수 있게, 3 이상한 detail도 받기, 4 전송 예외는 그 요청만 실패 — 코드 수정. 5 브리지 응답 예산 · 6 모드 전환 중 Hello 지연 · 7 대기열 판단 기준 — 문서만(8장 · 5장). 8 빠진 시험 — 7장.
- 근거: `reports/스프린트_6회차/주문-운영-로드맵.md` v0.11 3장(3-2 · 3-3) · 4-2 줄 D · 5장 U-04 · U-06 · U-13, 통신 규칙 IR-12 · IR-22 · IR-40 · IR-41 · 토픽 표(기록용 사건), 설계 검토 사항 Q-08(열림, 이 설계는 "받는 길"만 닫음)
- 기준: `origin/dev` `ab63030` (contract 1.7, 인터페이스 명세 v0.16, 통신 규칙 v1.12)
- 브랜치: `feat/sprint6-c09a-report-event`
- 크기: 중간 (fleet 보고 대기열 · fleet 노드 · fleet_core 사건 두 곳 · 브리지 새 서버 · 웹 문구 · 문서). **contract · 메시지 형 변경 없음**
- 줄: D (C-09a → C-08). 병합 순서: #58(C-05) → C-01 ① → **C-09a** → C-01 PR 1 · 3 · 4 (12-10 팀 안내)

## 1. 의도

fleet 사건이 관리자 화면에 오지 않습니다. fleet은 사건을 `/central/events` 토픽(`FleetEvent`)으로만 냅니다. contract에 `/bridge/report_event`(`ReportEvent`) 키는 있지만, 브리지 서버도 fleet 송신도 없습니다. 12-07 시험에서 사람이 가야 했던 `SWAP_FAILED`(R-23)와 12-04 · 12-07 장애의 팔 · Pode 사건이 화면에 없었습니다.

이 설계는 정해 둔 길(IR-12 · 결정 #28: 알림 보고는 `Report*` 서비스, 브리지는 DB에 쓴 뒤 응답)을 놓고, 시험 전에 꼭 보여야 할 사건만 관리자 알림 줄(`alert`)로 띄웁니다. 알림 줄이 생기면 이미 있는 DB 트리거가 WS `alert_raised`를 냅니다(2026-12-03 구현).

**하지 않는 것 (C-09b, 시험 뒤, Q-08 본문):** 알림 닫기 · 묶기 · 해결 조건, 출고 뒤 `LOW_STOCK` 다시 판단(L-02), central의 `ReportEvent` 송신.

## 2. 정한 것 (사용자, 2026-12-10)

| 번호 | 내용 |
|---|---|
| U-04 | 받는 길은 안 2 `ReportEvent`. 시험 전에 함. 화면 방식(쌓기 · 묶기 · 닫기)은 C-09b |
| ② 걸러내기 | fleet은 규칙대로 WARN 이상을 **모두** 보냄. 알림 줄은 브리지가 허용 목록 코드만 만들고, 나머지는 `accepted=true`로 받고 로그에만 남김 |
| ③ 운반 건 연결 | `EventOut`에 `trip_id` 칸(기본 빈 값). 주문을 아는 곳(`RECOGNITION_SHORT` · `FILL_FAILED` · `SWAP_FAILED`)만 채움. 브리지는 trip 표에 없는 값이면 비움(FK) |
| ④ detail 형식 | 브리지는 `{"text": 원문}`으로 감쌈. `RECOGNITION_SHORT`만 주문 코어가 JSON(`need` · `short`)으로 냄 |
| ⑤ 다시 보내기 · 상한 | `ReportTrip` 값을 따름(IR-40 표에 줄 추가). fleet 대기열 상한(200개, 넘으면 아직 안 보낸 오래된 WARN부터 버림). fleet 재시작 때 못 보낸 사건은 잃음(문서에 적음) |

## 3. 접점

### 3-1. 인터페이스 (바꾸지 않음)

`ReportEvent.srv`(contract 1.7) 그대로 씁니다: 요청 `event_id`(UUID) · `level` · `source` · `code` · `robot_id` · `trip_id` · `detail` · `stamp`, 응답 `accepted`. 응답에 결과 칸이 없어 브리지 판정(`APPLIED` · `DUPLICATE` · `SKIPPED`)은 로그에만 남깁니다(`ReportCommand`와 같은 방식).

### 3-2. 알림 코드 (브리지 `core/fleet_events.py` `ALERT_CODES`)

| 코드 | 등급 | 내는 곳 | 왜 띄우나 |
|---|---|---|---|
| `SWAP_FAILED` | ERROR | `arm/jobs.py` 재시도 한도 넘김 | 출고 교환 실패, 사람이 가야 함 (R-23) |
| `FILL_FAILED` | ERROR | `arm/jobs.py` | 담기 실패로 보류 |
| `ROBOT_ISOLATED` | ERROR | `traffic/zone/base.py` | Pode 격리 |
| `ARM_STATE_LOST` | WARN | `arm/jobs.py` | 팔 상태 모름 |
| `COMM_LOST` | WARN | `traffic/zone/health.py` | Pode 상태 보고 끊김. 로드맵 3-2의 "`HEARTBEAT_LOST`"는 사건 코드가 아니라 이동 실패 사유 상수(`traffic/mission.py`)라 이 코드로 바꿈 |
| `ARM_ERROR` | ERROR | `arm/jobs.py` | 팔 고장 |
| `RECOGNITION_SHORT` | WARN | `orders/orchestrator.py` | 인식 부족 (U-13) |
| `ROBOT_MODE_MISMATCH` | WARN | `arm/jobs.py` · `manager.py` | 로봇 모드가 시스템 모드와 다름 (IR-73) |
| `MODE_SWITCH_INCOMPLETE` | WARN | fleet RQ-F7 (C-01 PR 4, 아직 없음) | 모드 전환 덜 끝남. 들어오면 따로 할 일 없이 뜸 |

목록 밖 WARN 이상 사건(지금 약 50가지, `GOAL_RETRY` · `GOAL_NOT_SENT` · `CLEAN_*` · `ROBOT_TIMEOUT` 등)은 재시도 · 청소 경로에서 자주 나서, 닫기 버튼이 없는 지금 화면(열린 알림 최신 100개)을 덮습니다. 그래서 띄우지 않습니다.

### 3-3. fleet_core 입력 · 출력

- `EventOut(level, code, detail, robot="", trip_id="")` — 칸 하나 더함(기본값이라 기존 호출 그대로).
- `RECOGNITION_SHORT`: `detail = json.dumps({"order_id", "need", "short"}, sort_keys=True)`, `trip_id = order_id`(fleet에서 운반 건 번호는 order_id 값, RQ-F1 5단계).
- `FILL_FAILED` · `SWAP_FAILED`: `trip_id = job.order_id`.

## 4. 동작

### 4-1. fleet 보고 대기열 (`fleet_manager/report_queue.py`)

- 새 종류 `EVENT`, 칸은 `event_id`마다 하나. 바꿔 끼우지 않습니다(사건은 하나하나가 따로).
- epoch(Hello 답)를 받은 뒤에만 냅니다(IR-22, F-06). `report_n`은 늘리지 않습니다.
- 답 없음 · 응답 한도 넘김 · `accepted=false`면 같은 `event_id`로 포기 없이 다시 보냅니다. 간격은 다른 보고와 같은 `min(1 * 2**step, 10) * 0.8~1.2`초(IR-40 · IR-41). 간격이 상한(10초)에 닿으면 `step`을 더 올리지 않습니다(Codex 검토 1: 끝없이 올리면 1,024번째 실패에서 `OverflowError`로 노드가 멈춤. C-09a 전부터 운반 건 보고에도 있던 결함이라 대기열 전체에 적용).
- 동시에 답을 기다리는 사건 수는 운반 건 보고(`TRIP` · `ORDER`)와 **따로** 세고, 상한은 같은 `max_in_flight`입니다. 사건이 몰려도 운반 건 보고가 밀리지 않게 하려는 것입니다(내 판단).
- 쌓인 사건이 `max_events`(200)를 넘으면 지금 답을 기다리지 않는 것(한 번도 안 보냄 · 거절돼 다시 보내려고 기다림) 중 오래된 WARN부터, WARN이 없으면 가장 오래된 것부터 버리고 그 `event_id`를 돌려줍니다(노드가 WARN 로그). 답을 기다리는 것만 지킵니다(Codex 검토 2: 거절이 이어지는 WARN 200개가 새 ERROR를 밀어내지 않게).
- 빈 `event_id`는 넣지 않습니다(노드가 늘 UUID를 만들므로 생기지 않음).

### 4-2. fleet 노드 (`fleet_manager_node.py`)

- 클라이언트 `EVENT: /bridge/report_event`를 보고 클라이언트 묶음에 더합니다.
- `_dispatch`의 `EventOut` 갈래: 토픽 발행 · 로그는 그대로 두고, 등급이 WARN · ERROR면 `_queue_event`가 `EventReport(uuid4, level, robot or "fleet_manager", code, robot, trip_id, detail, now)`를 대기열에 넣습니다. INFO는 토픽에만 냅니다.
- 답 처리: `accepted`만 봅니다.
- 보내기(`_flush_reports`)에서 요청 하나의 `call_async`가 예외를 내면 그 요청만 답 없음으로 대기열에 넘기고(다시 보냄) 같은 틱의 나머지 보고는 계속 보냅니다(Codex 검토 4, 모든 보고 종류에 적용).

### 4-3. 브리지 (`core/fleet_events.py`, `ros/bridge_node.py` · `ros/convert.py`)

1. 등급이 WARN · ERROR가 아니거나 코드가 3-2 목록 밖이면 INFO 로그 뒤 `accepted=true`(`SKIPPED`). DB를 읽지 않습니다.
2. 한 트랜잭션(`run_tx_guarded`, 응답 예산 안):
   - `trip_id`가 있으면 `SELECT order_id FROM trip WHERE trip_id = …`. 있으면 `alert.trip_id` · `order_id`를 채우고, 없으면 둘 다 비우고 `detail.fleet_trip_id`에 남깁니다(`alert.trip_id`는 trip을 참조하므로 그대로 넣으면 INSERT 실패 → 끝없는 재전송).
   - `detail`이 JSON 객체면(앞뒤 공백 허용) 그대로, 아니면 `{"text": 원문}`. `stamp`를 `detail.stamp`에 더합니다.
   - `message`(NOT NULL): `RECOGNITION_SHORT`이고 `need` · `short`가 객체면 "필요 A=2, 모자람 A=1", 그 밖은 원문(비면 코드). 꼴이 어긋나도 예외 없이 원문으로 쓰고 받습니다(Codex 검토 3: 예외로 `accepted=false`가 되면 fleet이 끝없이 다시 보냄).
   - `INSERT INTO alert … ON CONFLICT (event_id) DO NOTHING`. 넣은 줄이 없으면 `DUPLICATE`, 있으면 `APPLIED`. 둘 다 `accepted=true`.
   - `event_id`가 비면 NULL로 넣어 알림은 띄웁니다(UNIQUE는 NULL끼리 겹치지 않음). WARN 로그.
3. DB 오류는 `accepted=false`(`DB_ERROR`). fleet이 같은 `event_id`로 다시 보냅니다.
4. 서버는 DB 연결 뒤 다른 `Report*` 서버와 같이 엽니다(각자 MutuallyExclusive 그룹).

### 4-4. 웹 (`common/words.js`)

`ALERT_CODE_TEXT`에 3-2의 9개 문구를 더합니다. 알림 목록 · WS `alert_raised` 처리는 이미 있어 고치지 않습니다.

## 5. C-01 복구 설계와 맞물리는 곳

`docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md`(초안, 다른 브랜치)에 반영을 요청한 것입니다.

| | 내용 |
|---|---|
| 대기열 비었는지 | C-01 5-6의 3번(모드 전환 전 "보고 대기열이 비어 있는지")은 사건(`EVENT`)을 세지 않아야 합니다. 사건을 세면 사건 하나로 전환이 막히고, 그때 내는 `MODE_SWITCH_INCOMPLETE`가 다시 대기열에 들어가 스스로 막습니다. 관리 명령 결과(`COMMAND`)를 셀지는 C-01이 정합니다(C-01 구현 계획은 `TRIP` · `ORDER`만, Codex 검토 7). 판단 함수는 대기열에 두는 것을 제안합니다(C-01 PR 4에서 더함). |
| 전환 실패 알림 지연 | 모드 전환은 epoch를 비우고 새 Hello를 합니다. Hello가 늦으면 IR-22(epoch 전에는 `Report*`를 보내지 않음) 때문에 `MODE_SWITCH_INCOMPLETE` 알림도 늦게 뜹니다. IR-22는 그대로 지키고, 30초 시점에 화면에 알리는 일은 C-15의 브리지 쪽 전환 감시가 맡습니다(Codex 검토 6). 통합 시험에서 이 지연을 확인합니다. |
| 대기열 유지 | 모드 전환 리셋 뒤 새 Hello에서도 대기열 객체는 그대로 둡니다. 사건은 epoch와 상관없어 그대로 보냅니다. |
| C-01 4-4 | `MODE_SWITCH_INCOMPLETE`는 C-09a가 들어가면 자동으로 알림이 됩니다. `MODE_SWITCHED`(INFO)는 가지 않습니다. |
| U-06 | 재시작 뒤 바구니 확인 대기 Pode는 알림이 아니라 로봇 카드(`fault_reason=BASKET_CHECK`)로 봅니다. C-09a는 따로 사건을 만들지 않습니다. 로드맵 U-06을 고칩니다. |

## 6. 고칠 문서 (같은 PR)

- contract는 고치지 않습니다(사용자 12-10, 커밋 전 검토). `reason_codes.event` 주석의 "기존 fleet 사건 코드는 C-09a"에 해당하는 7개(`SWAP_FAILED` · `FILL_FAILED` · `ROBOT_ISOLATED` · `ARM_STATE_LOST` · `COMM_LOST` · `ARM_ERROR` · `ROBOT_MODE_MISMATCH`)는 다음에 contract 판을 올릴 때 함께 넣고 주석을 고칩니다. 그때까지 목록의 기준은 명세 2.2와 브리지 `ALERT_CODES`입니다. 다음 판에서 고칠 것(예상, 칸 · 타입 그대로라 다시 빌드 없음):
  - `reason_codes.event`에 위 7개를 더하고, 주석을 "알림으로 띄우는 코드: 이 7개와 `RECOGNITION_SHORT` · `MODE_SWITCH_INCOMPLETE`(브리지 `ALERT_CODES`)"로 바꿈.
  - `ReportEvent.srv` 주석: 머리("fleet은 WARN 이상을 모두 보내고, 알림 줄은 브리지가 정한 코드만"), `trip_id`(주문을 아는 사건만, 모르는 건이면 브리지가 비우고 `detail.fleet_trip_id`에 남김), `detail`(보통 글, `RECOGNITION_SHORT`만 JSON), `accepted`(false는 DB 오류뿐, 같은 `event_id`로 다시 보냄). 명세 4장 블록도 같게.
  - 바꾸지 않음: `FleetEvent.msg`에 `trip_id` 칸을 더하지 않음, `report_event`의 `not_in_fake: true` 그대로(가짜 실행은 브리지 대역 `board_trips_stub.py`가 받음).

- 통신 규칙: IR-40 표에 `ReportEvent` 줄(`ReportTrip` 값을 따름, Hello 뒤에만, 동시 한도는 따로, 상한 200, 포기하지 않음). IR-73의 "`ReportEvent` → 알림 줄 처리는 아직 없음"을 고침. 판 올림.
- 인터페이스 명세: 사건 코드 표에 알림으로 띄우는 9개와 `RECOGNITION_SHORT` detail 꼴(JSON). 판 올림.
- 설계 검토 사항 Q-08: "받는 길(`ReportEvent`)과 시험 전 띄울 코드는 C-09a로 정함(12-10), 화면 방식은 열림".
- 로드맵(6회차, 다른 브랜치 문서): U-04 정함, 3장 · 4-2 · 8장의 "한 줄" · "914행" · `HEARTBEAT_LOST` 정정, U-06.

## 7. 시험

| 곳 | 시험 |
|---|---|
| `test_report_queue.py` | epoch 전 안 나감 · 넣은 그대로 나감, 사건마다 칸, false · 답 없음이면 같은 사건 다시, 동시 한도 따로, `report_n` 안 늘림, 상한에서 오래된 WARN부터 · ERROR는 남김 · WARN 없으면 가장 오래된 것, 보내는 중인 것은 안 버림, 빈 `event_id`, (2판) 1,100번 실패해도 멈추지 않고 10초 간격 유지, 한도 넘긴 뒤 늦은 답은 무시하고 같은 UUID로 다시, 재시도 중인 WARN이 가득해도 새 ERROR는 남음 |
| `test_report_flush.py` | WARN · ERROR는 토픽 + 브리지(칸 일곱 개 · UUID), INFO는 토픽만, 거절 뒤 같은 `event_id`로 다시, (2판) 전송 예외는 그 요청만 실패 · 같은 틱의 운반 건 보고는 나감 |
| `test_arm_jobs.py` · `test_orders_resume_fill.py` | `SWAP_FAILED` · `FILL_FAILED`의 `trip_id`, `RECOGNITION_SHORT` JSON · `trip_id` |
| `test_fleet_events.py` (DB) | 알림 줄 + `alert_raised`, 같은 `event_id` 한 번, 목록 밖 · INFO는 `SKIPPED`, 아는 trip이면 주문 연결, 모르는 trip은 detail에만, JSON detail, 빈 `event_id`, 빈 detail, 9개 코드 모두, DB 오류는 false, (2판) 꼴이 어긋난 JSON도 받음, 앞 공백 JSON. 커밋 실패 때 `alert` · `alert_raised`가 함께 되돌려지는 것은 기존 `run_tx_guarded` 시험이 다룸 |
| `test_convert.py` · `test_bridge_node.py` | 칸 옮기기, 실제 서비스로 두 번 불러도 알림 하나, DB 전에는 서버 없음 |
| `words.test.js` | 문구 |

시험 결과(12-10, 2판 반영 뒤, 기준 `ab63030`): fleet_core 2220(xfail 5) · fleet_manager 386 · service_bridge 560 · 웹 141 모두 통과.

시험 결과(12-10, `dev` `d5016dd`(#62 C-01 ①까지) 병합 뒤): fleet_core 2303(xfail 5) · fleet_manager 407 · service_bridge 638(대역 `report_event` 시험 포함) · 웹 147 모두 통과. 대역(`board_trips_stub.py`)에 `report_event`(늘 accepted)를 더함. 없으면 대역으로 돌릴 때 fleet 사건이 상한 200까지 쌓였다가 버린다는 WARN만 남음.

## 8. 알려진 위험

- fleet을 다시 켜면 보내지 못한 사건은 잃습니다(대기열이 메모리에만 있음). 토픽과 fleet 로그에는 남습니다.
- 브리지가 오래 꺼져 있으면 사건 200개가 넘어 일부 WARN을 버립니다(로그는 남음).
- 같은 일이 반복되면(예: `COMM_LOST`가 끊김 · 복구를 되풀이) 알림 줄이 여러 개 생깁니다. 묶기는 C-09b입니다.
- 브리지 응답 예산(2.5초)은 풀에서 연결을 얻고 SQL을 실행하는 동안에는 걸리지 않고, 잠금 오류 뒤 다시 할지 판단할 때만 씁니다. 사건 서버는 요청을 하나씩 처리하므로 DB가 느려지면 뒤 요청이 fleet의 3초 한도를 넘겨 다시 오게 됩니다. 다른 `Report*` 서버도 같은 방식이고 사건 INSERT는 몇 ms라 이번에는 고치지 않습니다(Codex 검토 5). 사건은 같은 `event_id`로 다시 와도 알림이 하나라 결과는 같습니다.
- `jobs.py` · `commands.py`(fleet_core 공용) · `fleet_manager_node.py`는 박정욱 님 파일이라 리뷰를 받습니다.
- C-01 ①과 `bridge_node.py` 서버 목록에서, C-01 PR 1 · 3과 `report_queue.py` · 노드 답 처리에서 겹칩니다. 병합 순서(머리)를 따릅니다.
