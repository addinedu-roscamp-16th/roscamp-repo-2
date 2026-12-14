# C-01 fleet 재시작 복구 ② ~ ⑤ + C-02 고장 입력 — 설계

- 1판(2026-12-10): 사용자와 정한 범위 · 방식(A안)으로 씀. "제안"이라 적은 것은 이 문서를 쓰며 내가 정한 것이고, 사용자 승인 때 함께 확인받음.
- 2판(2026-12-10): Codex 교차 검토 여섯 지적을 코드로 확인하고 반영(사용자 승인, F-22는 뺌). 1 접수됨 건의 뺀 수 이어 가기, 2 로봇에서 떨어진 보류(수량 기록)로 `ROBOT_FAULT` 강제 출고, 3 `uncertain`을 담은 수에 셈, 4 브리지 `revived` 칸, 5 F-20 원문대로 판정용 주문판, 6 확인 대기 Pode의 [다시 투입] 길 분리.
- 3판(2026-12-10): 커밋 전 점검 뒤 사용자 결정 두 가지. 5-2의 6번(되살린 보류는 `LATE_REPORT`에 풀지 않음)을 확정하고 Q-29에 한 줄 적음(정리 방법은 계속 열림). fleet 개발 요청 16판은 PR 3 전에 씀(6장).
- 4판(2026-12-10): 사용자 진행 순서 안내 반영. C-09a(fleet 사건 알림, `feat/sprint6-c09a-report-event`)가 ① 바로 뒤 · PR 1 앞에 병합(6장). 모드 전환 전 보고 대기열 판단에서 사건은 뺌(5-6의 3번). `MODE_SWITCH_INCOMPLETE`는 C-09a로 관리자 알림도 뜸(4-4). 바구니 확인 대기는 알림이 아니라 로봇 카드 표시(4-3).
- 5판(2026-12-10): 구현 계획 네 개를 쓰며 코드와 맞춤. 재시도 간격은 `report_queue`의 식(이미 ±20%, 상한 10초)을 그대로 씀(5-5의 2번). PR 3은 `base.py` 대신 `robots.py` · `views.py`를 고침(6장). `BasketChecked`는 `FleetManager` 공개 입력이 아니라 기록되는 `reinstate` 안에서 주문 코어에 넘김(4-1). 사용자 결정 넷: 되살린 보류가 남은 격리 Pode의 [다시 투입]도 `ORDER_STATE`(5-5의 6번), 모드 전환이 대기열 때문에 멈추면 대기열이 빌 때 한 번 이어서 함(5-6의 3번), C-15 전 진짜 central과의 모드 전환은 `MODE_SWITCH_INCOMPLETE`로 끝나도 그대로 둠(8장), 대역은 목록 파일이 없으면 주문판을 열린 건으로 돌려줌(5-6의 7번).
- 6판(2026-12-10, ④ 줄기): PR 2 구현 중 9장 "`held_from`을 스냅샷 SQL · 뷰" 질문을 DB 함수 `trip_event_data`로 닫음.
- 6판 보완(2026-12-11, ④ 줄기): 5-1 표의 `TRANSPORTING` 줄을 담은 수로 나눔(0이면 [접수됨으로 되돌림]). 주문 코어가 담은 것 0의 출고를 거절하는 동작에 화면을 맞춤. 새 판 번호는 ⑤ 줄기의 7판과 겹치지 않게 붙이지 않음.
- 6판(2026-12-11): PR 4 최종 리뷰 I1 반영. 모드 전환 리셋(5-2의 3번)이 팔 작업도 버림(교환 중은 둠). 안 버리면 팔 고장 보류 · 담는 중 · 일시 중지였던 Pode가 새 모드에서 담기를 다시 못 묻고 멈춤. 5-6의 4번에 알려진 한계 한 줄: 5초 안에 두 번 바뀌면 앞 전환의 central 순환이 새 전환 판정에 쓰일 수 있음(거르는 안은 앞 전환이 실패한 뒤 다시 전환하면 새 전환을 멈추게 해 넣지 않음).
- 7판(2026-12-11): 사용자 결정 셋. ① `MODE_SWITCHED`는 `/central/events`가 아니라 `ReportEvent`로도 보내 브리지 C-15가 끝을 판정함(`/central/events`는 기록용, 명세 3.5 · IR-11 · IR-55와 어긋나지 않게). ② 복구가 막혀 배정이 닫힌 채 남으면(주문 코어의 목록 거절 · `INVALID_REQUEST`) `RECOVERY_BLOCKED`(ERROR) 알림을 복구 한 번에 한 번. ③ `ReportEvent.source`는 코드 값(`fleet_manager` · 로봇 이름)을 그대로 두고 `.srv` 주석을 맞춤. 셋 다 contract 1.9에 함께 올림
- 5판 보완(2026-12-11, ③ 줄기): 4-3에 "확인 대기 · 복구 중 Pode는 그 자리에 둠"(F-37, 메모리 상태 점검 A). 판 번호는 다른 줄기와 겹치지 않게 붙이지 않음.
- 브랜치: `feat/sprint6-c01-recovery` (`feat/sprint6-c01-bridge` 795e25b 위, 그 안에 C-05 PR #58 커밋 포함)
- 앞 묶음: [C-01 ① 브리지 설계](2026-12-10-sprint6-c01-bridge-design.md) (`list_open_trips` · `Hello` 상태별 처리 · `STALE_EPOCH` · 대역)
- 근거: fleet 개발 요청 15판(RQ-F1 · RQ-F7 · 4장), 로드맵 C-01 · C-02 · 4-3, 설계 검토 사항 Q-04 · Q-17 · Q-27, 5회차 로드맵 8장 L-08

## 1. 왜 하나

fleet만 다시 켜면 주문판의 주문을 새 주문처럼 다시 묶습니다(`orchestrator._waiting_orders`). 보류 · 재배정 대기 기록은 메모리에만 있어 사라지고, 옛 Pode 바구니의 상품은 세지 않습니다. ① 브리지가 DB 쪽(배정됨 → 접수됨, 진행 건 → `HELD(FLEET_RESTART)`, 목록 서버)을 끝냈으므로, 이제 fleet · 주문 코어 · 관리자 화면이 그 결과를 받아 **다시 묶지 않고 되살리고, 관리자가 버튼으로 끝내게** 합니다. 모드 전환(TEST ↔ REAL)도 같은 길(리셋 → 목록 → 되살리기)을 씁니다. C-02는 같은 주문 코어 함수(`on_force_ship` · `on_trip_command` · `on_robot_isolated`)를 고치므로 함께 설계합니다.

**성공:** 시험 중 fleet을 다시 켜거나 모드를 바꿔도 DB를 새로 만들지 않고 이어 갈 수 있다. 로드맵 4-4-2의 "재시작하면 DB를 새로 만든다" 규칙을 지울 수 있다. L-05 풀림.

## 2. 범위

| 묶음 | 내용 | 담당 |
|---|---|---|
| ② 주문 코어 | 배정 열림 입력, 되살리기 입력(F-1 판정 포함), 리셋 입력, 되살린 보류의 버튼 처리(`force_ship` · `requeue_trip` · `force_partial`), 복구 중 `NOT_READY`, 되살린 보류 조회, `LATE_REPORT` 받은 되살린 보류 유지 | 주문·운영 관제 |
| C-02 | `on_robot_isolated` 본문, `ROBOT_FAULT` 보류 `force_ship`, 격리 · 치움 두 번 처리 막기, L-08(보류 중 사유 바뀜 기록) | 주문·운영 관제 |
| ③ fleet RQ-F1 | 켜질 때 배정 닫기, `list_open_trips` 호출 · 재시도, 판정용 주문판 고르기, `OpenTrip` 변환, 바구니 확인 대기(F-18) · [다시 투입] 넓히기, 복구 대기 로그 | 주문·운영 관제 구현, 박정욱 님 리뷰 |
| ④ 관리자 화면 · 명령 | `force_ship` · `requeue_trip` · `reinstate` 명령 열기, 보류 사유 · 직전 상태로 버튼 가르기, 확인 대기 Pode 표시 | 주문·운영 관제 |
| ⑤ fleet RQ-F7 | 모드 바뀜 감지 → 리셋 → 새 `Hello` → RQ-F1 길 재사용, `/central/state` 맞추기, `MODE_SWITCHED` · `MODE_SWITCH_INCOMPLETE` 사건, 대역 모드 옵션 | 주문·운영 관제 구현, 박정욱 님 리뷰 |

**하지 않는 것:** Q-29(끝 보고 `LATE_REPORT` 정리, 따로 설계), C-09a 알림(U-04), C-15 브리지 · central 쪽(모드 바꾸기 요청 · 조건 확인 · central SYNCING 재진입 · "전환 완료" 판정), 화면의 [모드 바꾸기] 버튼, C-06, C-07, C-10, C-21.

**하면 안 되는 것(실패로 봄):** 기록 · 재생(`_input`)을 거치지 않는 새 입력. 복구가 끝나기 전에 배정이 열림. 되살린 보류가 다른 Pode에 다시 묶임. contract 칸 · 타입 변경.

## 3. 방식 (사용자가 A안을 고름, 12-10)

| 안 | 내용 | 판단 |
|---|---|---|
| **A. 접점 먼저, 묶음별 PR** | 이 문서에서 입력 이름 · 꼴(4장)을 고정하고, PR 1 주문 코어(② + C-02) · PR 2 브리지 · 웹(④, PR 1과 나란히) · PR 3 fleet 노드(③) · PR 4 RQ-F7(⑤) 순서로 올림 | **고름.** 리뷰가 작게 나뉘고 두 줄이 나란히 감. 끝에서 끝까지 장면은 PR 3 뒤에 봄 |
| B. 장면 단위 위아래 | "운반 중 보류 → [강제 출고 처리]"를 코어 · 노드 · 화면까지 한 번에, 다음 장면으로 | 같은 파일을 PR마다 다시 고치고 접점이 계속 바뀜 |
| C. 한 PR | 전부 한 번에 | 리뷰가 너무 큼 |

## 4. 접점 (모든 PR이 따름)

### 4-1. 주문 코어 입력 (`fleet_core/common/commands.py`, 모두 `manager.py` `_input`을 거쳐 기록 · 재생)

| 입력 | 꼴 | 주문 코어 함수 |
|---|---|---|
| `DispatchGate` | `reasons: frozenset[str]` — 이름은 `"mode"` · `"recovery"` · `"mode_switch"` | `on_dispatch_gate(reasons)` |
| `RecoverTrips` | `board_ids: frozenset[str]`, `trips: tuple[OpenTripIn, ...]` | `on_recover(board_ids, trips)` |
| `OpenTripIn` | `trip_id, status, reason, robot_id, items: dict[str,int], placed: dict[str,int], missing: dict[str,int]` (`adapters.from_order_items`로 바꿈) | — |
| `ResetOrders` | 칸 없음 | `on_reset()` |
| `BasketChecked` | `robot: str`, `basket: str` | `on_basket_checked(robot, basket)` (5-5의 6번). 따로 기록하는 공개 입력은 두지 않고, 이미 기록되는 `FleetManager.reinstate`의 확인 대기 길 안에서 부름(재생 때 두 번 들어가지 않게) |

- 이미 있는 `manager.set_dispatch_gate(reasons)`는 교통 층에 넘기던 것을 그대로 하고, 같은 값을 `DispatchGate`로 주문 코어에도 넘깁니다. 주문 코어 기본값은 빈 집합(열림, F-10).
- 조회(입력 아님, 기록하지 않음): `orchestrator.has_revived_hold(robot: str) -> bool`. `manager._reinstate_problem`이 부릅니다.

### 4-2. 거절 사유

새 사유 이름을 만들지 않습니다. 주문 코어가 쓰는 값은 기존 `FORCE_*` 상수와 contract 사유 표의 `NOT_READY` · `ORDER_STATE` · `NOT_FOUND`입니다.
- 복구 중(`DispatchGate`에 `recovery` 또는 `mode_switch`가 있음)에 온 관리 명령: `NOT_READY` (Q-17 결정).
- 되살린 보류에 맞지 않는 명령(예: 담은 것 1개 이상인데 `requeue_trip`): `ORDER_STATE`.
- 브리지는 보류 직전 상태로 버튼을 가르고 접수 때 먼저 거절합니다(5-4). 주문 코어는 직전 상태를 모르므로 담은 수만 봅니다. 두 곳의 규칙은 5-1 표 하나에서 나옵니다.

### 4-3. Pode 바구니 확인 대기 표시 (사용자 정함 12-10)

- fleet은 확인 대기 Pode의 `RobotStatus.fault_reason`을 `BASKET_CHECK`로 냅니다. `fault` 칸은 건드리지 않습니다. 격리(`OUT_OF_SERVICE`) · `ERROR`와 겹치면 고장 사유를 보이고 확인 대기는 가려집니다(어차피 둘 다 [다시 투입]으로 풀림).
- 브리지 · 웹은 이 값을 보고 로봇 카드에 "바구니 확인 대기"와 [다시 투입] 버튼을 보입니다. 관리자 알림(C-09a)으로는 띄우지 않습니다(사용자 12-10, 로드맵 U-06을 이에 맞춤).
- **확인 대기 Pode와 복구 중 Pode는 그 자리에 둡니다 (2026-12-11 보완, F-37).** 배정이 닫힌 동안(재시작 · 모드 전환 복구)과 확인 대기 중에는 교통 층이 대기 자리 밖 Pode를 다음 목적지로 돌리지 않습니다(`calls.py` `tick_pick`의 `_redirect`). 이미 가던 길은 그대로이고, [다시 투입]으로 풀리면 전처럼 대기 자리로 갑니다. 고치기 전에는 재시작한 fleet이 작업대 · 출고대의 Pode를 `IDLE`로 보고 곧바로 대기 자리로 보내, 팔 · 사람 곁에서 Pode가 떠났습니다(12-11 메모리 상태 점검 A).
- **contract는 자주 바꾸지 않습니다 (사용자 요청 12-10).** 새 이름 `BASKET_CHECK`는 contract 사유 표의 새 묶음 `robot_status: [BASKET_CHECK]`(`RobotStatus.fault_reason`, 기존 `robot_state`는 `RobotState.detail`용)에 넣되, 판을 따로 올리지 않고 아직 `dev`에 들어가지 않은 **1.8에 함께 넣습니다**(① 브랜치 `feat/sprint6-c01-bridge`에 커밋 하나 더함). 칸 · 타입은 그대로라 다시 빌드할 필요가 없습니다.
- 이 설계의 PR 1 ~ 4는 contract를 더 바꾸지 않습니다. 구현 중 새 이름이 필요해지면 PR을 내기 전에 모아 사용자에게 묻습니다.

### 4-4. 사건

`MODE_SWITCHED` · `MODE_SWITCH_INCOMPLETE`는 이미 있는 `/central/events`(`FleetEvent`)로 냅니다. (7판, 사용자 결정 2026-12-11) `MODE_SWITCHED`(INFO)는 `ReportEvent`로도 보냅니다: `/central/events`는 기록용이라(명세 3.5, IR-11 · IR-55) 브리지 C-15가 끝 판정에 쓸 수 없기 때문입니다. 아래 "이 설계가 따로 부르지 않음"은 1 ~ 6판 내용입니다. 1 ~ 6판: 이 설계가 `/bridge/report_event`를 따로 부르지는 않습니다. 다만 C-09a가 먼저 들어가면 fleet이 WARN 이상 사건을 모두 `ReportEvent`로 브리지에 보내므로 `MODE_SWITCH_INCOMPLETE`(WARN)는 관리자 알림으로도 뜹니다(C-09a 알림 코드 9개에 포함, 이 설계가 따로 할 일 없음). 브리지가 이를 읽어 "전환 완료"로 판정하는 일은 C-15입니다.

## 5. 동작

### 5-1. 로봇에서 떨어진 보류의 버튼 (F-14 ② · ③, Q-04, 제안 2)

**로봇에서 떨어진 보류 (제안, Codex 검토 2 반영):** 주문이 Pode의 기록(`rec.order`)에 묶여 있지 않은 보류입니다. 둘이 있습니다.
- **되살린 보류:** 재시작 · 모드 전환 뒤 `on_recover`가 목록으로 만든 것(사유와 상관없음. 재시작 전에 `ARM_FAULT` · `ROBOT_FAULT`였던 것도 포함).
- **치움 · 격리 보류:** `on_robot_removed` · `on_robot_isolated`가 담은 것이 있는 주문을 Pode에서 떼며 만든 `ROBOT_FAULT` 보류(orchestrator.py:704-725, 의사코드 5장).

둘 다 `_holds`에 **품목별 주문 수 · 담은 수 · 뺀 수**를 함께 담은 기록(`_DetachedHold`, 이름은 빌더 판단)을 둡니다. 지금은 로봇과 사유만 남아(`_holds[oid] = (robot, reason)`) 떼어 낸 뒤에는 수량으로 끝 보고를 만들 수 없습니다. 이 보류의 버튼은 아래 표를 씁니다.

| 보류 직전 상태 (`held_from`) | 담은 수 + `uncertain` | 화면 버튼 | fleet 명령 | 결과 |
|---|---|---|---|---|
| `TRANSPORTING` | 1 이상 | [강제 출고 처리] | `force_ship(trip_id)` | 끝 보고(담은 수 = 주문 수면 SHIPPED, 아니면 PARTIAL), 원래 Pode 확인 대기는 그대로 |
| 같음 | 0 | [접수됨으로 되돌림] | `requeue_trip(trip_id)` | 아래 줄과 같음. 주문 코어는 담은 것 0의 `force_ship`을 `ORDER_STATE`로 거절함(2026-12-11 ④ 보완: 처음에는 "상관없음"이라 화면이 받히지 않는 버튼만 보였음) |
| 그 밖(`FILLING` · `FILLING_PAUSE` · `ASSIGNED`처럼 중간 상태를 건너뛴 보고 · 이력 없음) | 0 | [접수됨으로 되돌림] | `requeue_trip(trip_id)` | RECEIVED(로봇 비움, 뺀 수는 `_carry_missing`으로 이어 감) 보고, 다시 배정. H-6(0개 = 재배정 대기)의 예외 |
| 같음 | 1 이상 | [일부 출고 강제 처리] | `force_partial(trip_id)` | PARTIAL |

- 치움 · 격리 보류는 Pode가 실물 바구니를 들고 있으므로 직전 상태와 상관없이 [강제 출고 처리]도 받습니다(C-02, 바구니 복구 순서는 RQ-F3 문서 ① ~ ④). 다만 담은 수(+ `uncertain`)가 0이면 주문 코어가 거절합니다. 브리지는 `uncertain`을 몰라, 담은 수 0인 치움 · 격리 보류에는 [강제 출고 처리]와 [접수됨으로 되돌림]을 함께 보이고 둘 중 받히는 쪽이 처리됩니다(운반 중이던 건은 `uncertain`이 없어 위 표대로 하나만).
- **보고만 냅니다 (제안).** 주문 코어는 Pode나 팔을 움직이지 않고(`_finish_fill` · `_start_outbound`를 부르지 않음) 끝 보고 또는 RECEIVED 보고만 냅니다. 떼어 낸 뒤에는 바구니 · 팔 상태를 모르고 `_RobotRecord` 기본값이 `basket=EMPTY`라, 지금 길을 타면 실물이 엉뚱하게 움직입니다. 바구니의 실물 처리는 관리자가 하고, Pode는 확인 대기(되살린 보류) 또는 격리(치움 · 격리 보류)로 남아 [다시 투입]으로 풉니다.
- **로봇에 묶인 보류**(재시작 없이 생긴 `ARM_FAULT` 등)는 지금 규칙 그대로입니다(`rec.held`와 `stage in (FILLING, SWAPPING)`, orchestrator.py:486-494 · :531-549).
- **되살린 보류인지 가르기 (Codex 검토 4 반영):** 브리지와 주문 코어가 따로 가르고 서로 확인합니다.
  - 브리지: HELD 건의 보고 번호 `(report_epoch, report_n)`이 지금 세대보다 작거나, Hello가 둔 `(E, 0)`에서 새 보고가 없으면 되살린 보류입니다. 스냅샷 · `trip_changed`에 `revived` 칸을 더합니다(웹 칸, contract 변경 없음).
  - 주문 코어: 자기 `_revived`로 다시 확인하고, 맞지 않는 명령은 `ORDER_STATE`로 거절합니다.
- `force_ship`의 대상은 `trip_id`입니다. 주문 코어는 `order_id == trip_id`로 다룹니다(RQ-F1 5단계). fleet 노드 `adapters.force_ship_args`는 이미 `trip_id`를 넘깁니다.
- **풀리는 때 (제안):** 명령이 낸 보고의 답이 `APPLIED` 또는 `DUPLICATE`면 보류를 풉니다(`DUPLICATE`는 답을 잃고 다시 보낸 경우). `requeue_trip`의 RECEIVED 보고도 이 승인을 받도록 `report_queue.take_applied`를 넓힙니다(지금은 끝 보고만, report_queue.py:196-198). `LATE_REPORT`면 5-2의 6번.
- **`uncertain` (Codex 검토 3 반영, F-22는 범위 밖):** "담은 수"는 늘 담은 수 + `FillBasket` 결과의 `uncertain`(쥐고 있던 상품, "비어 있지 않으면 반드시 보류")으로 셉니다. 지금 주문 코어는 이 칸을 쓰지 않습니다. 늦게 온 `placed_confirmed`(F-22, 제안)는 이번에 다루지 않습니다(8장).

### 5-2. 주문 코어 (② + C-02, PR 1)

1. **배정 열림:** `reasons`가 비어 있지 않으면 `_match_calls`가 `DispatchCmd`를 내지 않고 `_waiting_orders`가 묶지 않습니다. 열리는 순간 한 번 다시 계산합니다.
2. **되살리기 `on_recover(board_ids, trips)`:**
   - `HELD` 건은 사유와 상관없이 로봇에서 떨어진 보류(5-1)로 `_holds`에 품목별 수량과 함께 넣고 `_revived`에 표시합니다. Pode 기록(`rec.order`)에는 묶지 않습니다(원래 `robot_id`는 기록과 확인 대기 대상에만 씀).
   - `FILLING_PAUSE`이고 `robot_id == ""`이면 `_parked`로 되살립니다.
   - **`RECEIVED` 건(Codex 검토 1 반영):** `missing`이 있으면 `_carry_missing[trip_id]`에 넣습니다. [보충 불가]로 확정한 뺀 수와, Hello가 배정됨에서 되돌린 건의 뺀 수를 다음 배정 보고까지 이어 가기 위해서입니다(`_bind`, orchestrator.py:1001). 없으면 아무것도 하지 않습니다(주문판으로 다시 묶임).
   - 그 밖의 상태는 무시하고 WARN 한 줄(브리지 Hello가 이미 바꿔 놓았어야 함).
   - **F-1 판정:** `board_ids`에 있고 `trips`에 없는 id는 `_final`에 넣어 다시 묶지 않습니다. `board_ids`에 없는 id는 아무것도 하지 않습니다(판정용 주문판 뒤에 처음 보이면 새 주문).
   - 되살린 보류 · 재배정 대기의 수명은 `on_order_board`의 정리와 떼어 놓습니다. 지금 `on_order_board`는 주문판에 없는 id를 `_holds` · `_parked`에서 지우므로(orchestrator.py:211-212), 되살린 것(`_revived`)은 이 정리에서 빼도록 고칩니다. 푸는 때는 5-1 "풀리는 때".
3. **리셋 `on_reset()`:** `_holds` · `_revived` · `_parked` · `_final` · `_last_final` · `_carry_missing` · 묶음(`_robots`의 주문)을 비웁니다. Pode 기록 자체는 둡니다. 옛 DB의 값은 새 DB의 목록으로 다시 채웁니다. 팔 작업도 버립니다: 담기를 묻는 중 · 일시 중지 · [복구] 대기면 목표를 취소(`ArmDropCmd`, 늦은 결과는 버림)하고, 그 Pode와 보류 · 담는 중이던 Pode의 팔 막힘 · 재시도 수 · 교환 고장 표시(`swap_failed`)를 지웁니다(`ArmResetCmd`, [강제 출고]의 교환 고장 갈래와 같음). 교환 중인 Pode는 그 결과를 기다리도록 둡니다(6판).
4. **버튼:** 5-1 표대로 `on_force_ship` · `on_trip_command`를 넓힙니다. `requeue_trip` 처리기를 새로 만듭니다(지금 `FORCE_NOT_IMPLEMENTED`).
5. **복구 중 거절:** `on_force_ship` · `on_trip_command` · `on_manual_ship`은 복구 중이면 `NOT_READY`.
6. **`LATE_REPORT`:** 되살린 보류에 대한 버튼 보고가 `LATE_REPORT`(`STALE_EPOCH` 포함)로 돌아오면 보류를 풀지 않고(`_final`에 넣지 않음) 그대로 둡니다. 로드맵 C-01의 "report_queue `LATE_REPORT` 보류 유지"를 이 뜻으로 정합니다(사용자 확정 12-10, Q-29에 한 줄). 관리자는 브리지 `LATE_REPORT` 알림을 보고 처리하며, 그 정리 방법은 Q-29(이번 범위 밖)입니다. C-05 수동 출고가 `LATE_REPORT`를 승인으로 보는 갈래(orchestrator.py:793)는 그대로 두고, 되살린 보류만 따로 가릅니다. 끝 보고의 central 미전송(C-05)도 그대로.
7. **C-02 격리 `on_robot_isolated(robot, reason)`:** 의사코드 5장(pseudocode.md:140-154)대로 채웁니다. 기다리던 채우기 결과 · 교환 답 · 결과를 잃은 작업은 **기다린 뒤** 격리 뒤 판단을 하고 `basket`을 `NONE`으로 둡니다(그 사이 격리 표시와 늦은 결과 처리를 더함). 판단은 묶인 주문이 담은 것이 있으면(담은 수 + `uncertain` > 0) 로봇에서 떨어진 `ROBOT_FAULT` 보류(5-1, `ReportOrderCmd` HELD), 없으면 `ORDER_REQUEUED`로 접수됨에 돌려 다시 배정. 이미 보류인 주문이면 사유만 `ROBOT_FAULT`로 바꿔 보고합니다(브리지는 HELD → HELD 사유 바뀜을 이미 이력에 남김, reports.py:110-135).
8. **C-02 두 번 처리 막기:** `on_robot_removed`와 `on_robot_isolated`는 `rec.order is None`이면 주문을 다시 처리하지 않습니다(교통 층은 F-4로 이미 막음).
9. **C-02 `force_ship`:** 치움 · 격리로 생긴 `ROBOT_FAULT` 보류도 받습니다. `FORCE_ROBOT_FAULT` 거절만 지우면 바로 다음 검사(묶인 주문과 `FILLING` · `SWAPPING`, orchestrator.py:487-490)에서 막히므로, 로봇에서 떨어진 보류는 5-1의 보고만 내는 길로 보냅니다. 치움(`on_robot_removed`)도 같은 기록을 남기도록 고칩니다.
10. `orders/pseudocode.md`를 같은 PR에서 고칩니다.

### 5-3. 브리지 (PR 1 · PR 2)

- **L-08 (PR 1):** 이력 줄은 이미 남습니다(`core/reports.py:110-135`, C-03 R5). 남은 것은 사유만 바뀐 HELD → HELD에도 `trip_changed`가 나가 화면 사유가 바뀌는지 확인하는 시험이고, 빠져 있으면 그것만 더합니다.
- **명령 열기 (PR 2):** `admin_commands.COMMANDS`에 `force_ship`(대상 trip), `requeue_trip`(대상 trip), `reinstate`(대상 robot, `Reinstate.srv`의 basket 칸)를 더합니다. 송신기 · `convert`는 `TripCommand` · `RobotCommand`만 알므로 `Reinstate`를 넓힙니다.
- **DB (PR 2):** `admin_action.action` CHECK에 `REQUEUE_TRIP`을 더합니다(`FORCE_SHIP` · `REINSTATE`는 이미 있음). 기존 DB용 바꿈 파일은 C-05 #58과 같은 방식으로 둡니다.
- **직전 상태 · 되살림 (PR 2):** 스냅샷 · `trip_changed`에 `held_from`과 `revived`를 더합니다.
  - `held_from`: 마지막으로 보류에 들어간 줄, 곧 `to_status='HELD' AND from_status<>'HELD'`인 마지막 줄의 `from_status`(사유만 바뀐 HELD → HELD 줄을 건너뜀). 없으면 null.
  - `revived`: 5-1 "되살린 보류인지 가르기"의 보고 번호 규칙.
  - contract는 바꾸지 않고 웹 메시지 칸이라 명세 3.1만 고칩니다. 접수(`place_command`)에서 5-1 표에 맞지 않는 명령은 `ORDER_STATE`로 거절합니다. 치움 · 격리 보류인지는 `hold_reason='ROBOT_FAULT'`로 봅니다.

### 5-4. 웹 (PR 2)

- `tripButtons`(admin/state.js)를 `status` · `hold_reason` · `revived` · `held_from` · 담은 수로 5-1 표대로 가릅니다. `revived`가 거짓인 로봇에 묶인 보류는 지금 버튼 그대로입니다.
- 새 버튼의 확인 창 문구(`CONFIRM_TEXT`), 로봇 카드의 "바구니 확인 대기"와 [다시 투입](4-3), `demo_scenes.js` · `test_web` 시험을 고칩니다.

### 5-5. fleet 노드 (③, PR 3)

1. **켜질 때:** gate 초기값 `{"mode", "recovery"}`.
2. **목록 부르기:** Hello 답으로 epoch를 받으면(`_report_answered`) `/bridge/list_open_trips(epoch)`를 부릅니다. 3초 안에 답이 없거나 `accepted=false`면 1 → 2 → 4 → 8 → 10초(±20%) 간격으로 다시 부릅니다. 다시 부른 뒤 온 옛 답은 요청 번호로 버립니다. `INVALID_REQUEST`는 ERROR 로그 뒤 같은 간격. 자동 Hello는 하지 않습니다(F-11). 간격은 `report_queue`와 같은 식(`min(first_s * 2**step, max_s) * goal_tracker._factor`, 이미 ±20% · 상한 10초)과 같은 파라미터를 다시 쓰고, 시험에서는 난수를 주입합니다(1 · 2판의 "±20%가 없음"은 코드를 잘못 읽은 것, 5판에서 바로잡음).
3. **판정용 주문판 (F-1):** 요청을 보내기 직전에 가진 가장 최근 주문판을 판정용으로 잡고, 그 뒤에 보낸 요청의 답만 씁니다. 주문판을 아직 못 받았으면 받을 때까지 요청을 미룹니다.
4. **변환:** `OpenTrip` → `OpenTripIn`(`adapters.py`) → `manager.recover_trips(...)` → `RecoverTrips` 입력.
5. **바구니 확인 대기 (F-18):** 되살린 보류의 `robot_id` Pode와, 대기 · 충전 자리 밖의 모든 Pode(가장 가까운 노드가 `P-n`이고 0.15 m 이내가 아니면 밖, `LOCALIZING`을 벗어난 뒤 첫 위치로 판정, 배정을 열 때까지 위치가 없으면 확인 대기)에 교통 층 `set_basket_check(robot, True)`를 겁니다. 이 표시는 `calls.py` `eligible`에서만 씁니다.
6. **[다시 투입] 넓히기 (Codex 검토 6 반영):** `/fleet/reinstate` 안에서 길을 나눕니다.
   - 격리된(`OUT_OF_SERVICE`) Pode: 지금 길 그대로(`traffic.reinstate`로 새 로봇 객체, 쥔 구역이 있으면 거절). 단 되살린 보류가 남았으면 `ORDER_STATE`로 거절(RQ-F3 끝 줄, 사용자 12-10).
   - 확인 대기 Pode(격리 아님): `traffic.reinstate`를 부르지 않습니다. 그 Pode는 지도 위에서 자리를 쥐고 있어 지금 길로는 거절되고, 받더라도 로봇 객체를 새로 만들어 길 · 목표를 잃기 때문입니다. 대신 `has_revived_hold(robot)`이 거짓이고 Pode가 멈춰 있는지 확인한 뒤, 바구니 상태만 주문 코어에 넣고(새 입력 `on_basket_checked(robot, basket)`, `_input` 경유) 교통 층 확인 대기 표시를 끕니다. 길 · 목표 · 점유는 그대로 둡니다.
   - 지금 `manager.reinstate`는 교통 층 결과를 보지 않고 주문 · 팔 기록을 리셋하므로(manager.py:307-316), 두 길 모두 교통 층 결과를 확인한 뒤에만 다음을 하도록 고칩니다.
7. **배정 열기:** 되살리기 입력을 넣은 뒤 `recovery`를 지웁니다.
8. **로그:** 복구 중 5초마다 `RECOVERY_WAIT list` · `RECOVERY_WAIT board` INFO.
9. `STALE_EPOCH`는 fleet이 고칠 것이 없습니다. 응답 `result`는 `adapters.report_trip_answer`가 이미 올립니다.

### 5-6. 모드 전환 리셋 (⑤ RQ-F7, PR 4)

1. **감지:** 이전 모드가 있고 새 `/system/mode` 값이 다르면 리셋을 시작합니다. 처음 받는 값은 리셋이 아닙니다(F-13).
2. gate에 `mode_switch`를 더합니다.
3. 보고 대기열이 비어 있는지 봅니다. 사건 칸(C-09a `ReportEvent`, `EVENT`)은 세지 않습니다(사용자 12-10, 세면 사건 하나로 전환이 막힘). 남아 있으면 리셋하지 않고 `MODE_SWITCH_INCOMPLETE`(`detail`에 `report queue not empty`)를 내고 멈춥니다(fleet 요청 AI용 RQ-F7, gate는 닫힌 채). 그 뒤 대기열이 비는 순간 같은 전환의 리셋을 한 번 이어서 합니다(사용자 12-10, 원문과 다름 — 16판에 적음). 비어 있으면 `ResetOrders`를 넣고 새 `boot_id`로 Hello를 합니다.
4. 5-5의 2 ~ 7을 그대로 합니다. 판정용 주문판은 F-20 원문(fleet 요청 AI용 187행)대로 고릅니다(Codex 검토 5 반영).
   - `/central/state`(contract 키 `central_state`, LATCHED)를 늘 구독해 두고, 받은 상태 바뀜과 그 뒤 주문판을 시각과 함께 잠깐 보관합니다.
   - 이번 전환의 `SYNCING`으로 세는 것: 리셋 시작 뒤 본 것, 리셋 시작 때 이미 `SYNCING`인 것, **새 `/system/mode`를 받기 직전 5초 안에 본 것**(central이 먼저 전환하는 정상 순서). 5초 안에 두 번 바뀌면 앞 전환의 central 순환이 새 전환 판정에 쓰일 수 있습니다(central 상태에 모드가 없어 가를 수 없음, 알려진 한계, 6판).
   - 그 `SYNCING` 뒤의 `RUNNING`과 그 뒤 주문판은 리셋 시작 전에 왔어도 씁니다.
   - 그 밖의 주문판과 이전 전환의 응답(`list_open_trips` 목록 포함)은 쓰지 않습니다.
5. 로봇에는 새 모드로 `set_mode`하고, 켜진 로봇이 맞출 때까지 기다립니다(지금 `ModeSync` 그대로).
6. 끝나면 `mode_switch` · `recovery`를 지우고 `MODE_SWITCHED`(INFO, `detail="mode=… epoch=… open_trips=… offline=…"`)를 냅니다. 30초 안에 끝나지 않으면 `MODE_SWITCH_INCOMPLETE`(WARN, 빠진 것을 `detail`에)를 냅니다.
7. **대역:** `board_trips_stub.py`에 `--no-mode`, `--switch-mode MODE:SECONDS`, 가짜 `/central/state` 발행을 더합니다. 목록 파일 없이 켜면 주문판을 열린 건(`RECEIVED`)으로 돌려줍니다(PR 3, 사용자 12-10).

## 6. PR 나누기와 순서

| PR | 묶음 | 주요 파일 | 앞에 와야 할 것 |
|---|---|---|---|
| (선행) | C-05 #58, C-01 ①(+ contract 1.8에 `BASKET_CHECK` 한 커밋), C-09a | `contract.yaml`, 명세 2.2 · 3.1, `test_contract.py` / C-09a: `report_queue.py`(`EVENT`), `fleet_manager_node.py`(`report_event` 클라이언트), `commands.py`(`EventOut.trip_id`), `arm/jobs.py` | #58 → ① → C-09a 순서로 병합(사용자 12-10). PR 1 ~ 4는 C-09a 위에서 맞춤 |
| PR 1 | ② + C-02 + L-08 시험 | `orchestrator.py`, `commands.py`, `pseudocode.md`, `manager.py`(입력 통과), `report_queue.py`(RECEIVED · `DUPLICATE` 승인), 브리지 L-08 시험 | ① |
| PR 2 | ④ | `admin_commands.py`, `command_sender.py`, `convert.py`, `snapshot.py`, 웹 3 파일, `order_db_extra.sql` + 바꿈 파일, 명세 3.1 | ①, PR 1과 나란히 (5-1 표만 공유) |
| PR 3 | ③ | `fleet_manager_node.py`, 새 `open_trips.py`, `adapters.py`, `manager.py`, `traffic/zone/calls.py` · `health.py` · `robots.py` · `views.py` · `traffic/api.py`, `board_trips_stub.py` (contract 변경 없음, `BASKET_CHECK`는 ①의 1.8에 미리 넣음) | PR 1 |
| PR 4 | ⑤ | `fleet_manager_node.py`, 새 `mode_switch.py`, `mode_sync.py`, `report_queue.py`(`idle` · `restart`), `board_trips_stub.py` | PR 3 |

- 박정욱 님 `feat/s7-dock-front`(미병합)도 `calls.py`를 고칩니다(179행 근처 2줄). PR 3 전에 병합 순서를 박정욱 님과 맞춥니다.
- PR 1 · PR 3 · PR 4는 fleet 파일을 고치므로 박정욱 님 리뷰를 받습니다. PR 2는 브리지 · 웹 · DB만 고칩니다.
- 각 PR이 들어갈 때 fleet 개발 요청 문서와 로드맵에 상태를 적습니다(문서 담당은 그 회차 문서).
- **fleet 개발 요청 16판 (사용자 12-10):** PR 3을 시작하기 전에 "상황 | 제안" 초안으로 씁니다. 담을 것은 확인 대기 Pode의 [다시 투입] 길(5-5의 6번, 요청서 RQ-F1 6단계와 다름), `manager.reinstate`의 교통 결과 확인, 새 입력 넷(`DispatchGate` · `RecoverTrips` · `ResetOrders` · `BasketChecked`), `calls.py` 병합 순서(`feat/s7-dock-front`), F-22 이월입니다. F-22 이월은 같은 판으로 신초희 님(Phody H-10)께도 알립니다. contract 1.8의 `BASKET_CHECK` 한 줄도 이 판에 적습니다. 계획에서 나온 박정욱 님 확인 거리도 함께 적습니다: 배정이 닫히면 열린 WORK 호출을 거둠, 리셋 때 담는 중이던 Pode를 쉼으로 돌림, 사건 `source`를 `fleet_manager`로 씀(RQ-F7 예시는 `fleet`), 모드 전환 멈춤 뒤 한 번 이어서 함, 대역 새 옵션 이름.

## 7. 시험

- **PR 1:** 주문 코어 단위 시험. 열림 입력이 닫히면 `DispatchCmd` 없음. F-1 판정 세 경우(목록에 있음 · 주문판에만 있음 · 판정 뒤 새 주문). 5-1 표의 모든 칸(받음 · 거절, 되살린 보류 · 치움 · 격리 보류 · 로봇에 묶인 보류). [보충 불가] 반영 직후 재시작 → 다음 배정 보고에 뺀 수 유지. 담은 수 0이고 `uncertain`이 있으면 보류. 치움 · 격리 `ROBOT_FAULT` 보류를 [강제 출고 처리]로 끝냄. 복구 중 `NOT_READY`. 리셋 뒤 비어 있음. 격리: 담은 것 있음 · 없음 · 이미 보류 · 치움 뒤 격리(두 번 처리 없음). `LATE_REPORT`에도 되살린 보류 유지. 기록 · 재생(`tools/replay.py`)으로 같은 출력. 브리지 L-08: HELD → HELD 사유 바뀜이 이력에 남음.
- **PR 2:** 브리지 접수 거절(직전 상태별 · `revived`별), `held_from` 계산(사유만 바뀐 줄 건너뜀 · 이력 없음), `revived` 계산(옛 세대 · `(E, 0)` · 새 보고 뒤), 새 명령 송신, CHECK. 웹 `test_web`과 `demo_scenes`.
- **PR 3:** 노드 시험에서 대역 옵션(`--open-trips` · `--list-delay` · `--list-reject` · `--list-no-reply` · `--list-wrong-epoch`)으로 재시도 · 옛 답 버림 · 빈 목록 성공. F-18 판정(자리 안 · 밖 · 위치 없음). [다시 투입] 거절 · 받음(격리 Pode · 확인 대기 Pode 각각, 확인 대기 길은 길 · 목표 · 점유 유지).
- **PR 4:** `--switch-mode`로 리셋 → Hello → 목록 → 사건. `/central/state` 30초 못 봄 → `MODE_SWITCH_INCOMPLETE`. central이 `/system/mode`보다 먼저 `SYNCING` → `RUNNING`을 끝냄 → `MODE_SWITCH_INCOMPLETE` 없음. 이전 전환의 늦은 목록 답은 버림. 보고 대기열이 남음 → 멈춤.
- **끝에서 끝:** 가짜 fleet · 대역 없이 진짜 브리지 · DB로 "운반 중 · 담는 중 0개 · 담는 중 1개 이상 · 재배정 대기 · 배정됨"이 섞인 상태에서 fleet을 다시 켬 → 화면 버튼으로 모두 끝냄. 같은 장면을 모드 전환으로 한 번 더.

## 8. 알려진 위험

- 담기가 시작됐는데 DB가 배정됨이던 건은 접수됨으로 되돌려져 다른 Pode가 다시 담을 수 있습니다(① 설계, 사용자 수용). F-18 확인 대기와 [다시 투입]으로 운영 처리합니다.
- 옛 fleet 프로세스가 남으면 두 fleet이 같은 주문판으로 배정합니다. 브리지는 `STALE_EPOCH` 알림으로만 드러냅니다(12-04 R-5, 박정욱 님 몫).
- F-18 위치 판정은 실물에서만 제대로 확인됩니다.
- **C-15 전 모드 전환 (사용자 12-10, 그대로 둠):** 진짜 central은 모드가 바뀌어도 `SYNCING`으로 돌아가지 않아, PR 4만 들어간 상태에서 진짜 central과 모드를 바꾸면 30초 뒤 `MODE_SWITCH_INCOMPLETE`가 나고 배정이 닫힌 채 남습니다. C-15 전까지 모드 전환 시험은 대역으로만 하고, 실물에서는 모드를 바꾼 뒤 fleet을 다시 켭니다.
- **F-22(범위 밖, 사용자 12-10):** 팔 ERROR 뒤 늦게 온 결과의 `placed_confirmed`는 주문 코어에 오지 않습니다(arm/jobs.py 늦은 결과 길). 마지막 feedback이 0이고 `uncertain`도 비었는데 늦게 1개가 확인되는 경우, 그 건을 다른 Pode에 다시 배정할 수 있습니다. F-22 결정 뒤 따로 다룹니다.
- `orchestrator.py`가 1000줄을 넘습니다. 되살리기 · 리셋 · 버튼 처리를 새 모듈(`orders/recovery.py`)로 떼는 것은 빌더 판단에 맡깁니다(입력 함수 이름은 4-1 그대로).

## 9. 빌더에게 맡기는 것

- `_revived` 같은 내부 이름, 새 모듈로 뗄지 여부.
- 시험 파일 배치와 픽스처.
- 로그 문구(본보기는 `MODE_WAIT`).
- ~~`held_from`을 스냅샷 SQL로 구할지, 뷰로 둘지.~~ 정함(6판): DB 함수 `trip_event_data(trip_id)` 하나를 트리거(`trip_changed`) · 관리자 스냅샷 · 관리 명령 접수가 함께 씀(PR 2 계획 "빌더 판단" 1).
