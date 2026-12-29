# 스프린트 6 C-05 설계: [수동 출고 완료] 주문·운영 관제 몫

- 상태: 초안 2판 (2026-12-09, 검토자 확인 반영 · 11장 검토 의견 반영, 12장에 대응표. 2026-12-10 최종 리뷰 반영: 3-1 표 마지막 줄에 출고 호출 기록 비움). 2장은 사용자가 정함. "내 판단"으로 적은 것은 고칠 수 있음.
- 근거: `reports/스프린트_6회차/주문-운영-로드맵.md` C-05 · 4-2 줄 C, fleet 개발 요청(사람용) 14판 RQ-F8 · F-15 · F-21, P0 설계(`2026-12-08-sprint6-p0-contract-1.7-design.md`), Q-11 결정(2026-12-07).
- 기준: fleet 몫은 팀 `dev` `846e985`(#44 RQ-F8). 지금 `dev`는 `e175296`(#52 ~ #56 도킹 · 시뮬 · 시험 안정화 · RQ-F4 모드 거절 · F-25 ①, 2026-12-10 이 브랜치에 합침)이고 `orders/` · `report_queue.py` · 브리지는 그 사이 바뀌지 않음. 주문 코어 · 브리지 · 웹은 `feat/sprint6-order-manage` `b1a1e53`(C-04 · C-03 끝).
- 크기: 중간 ~ 큼 (주문 코어 · `report_queue` · fleet 노드 연결 몇 줄 · 브리지 · DB CHECK · 관리자 화면 · 문서). **contract · 메시지 형 변경 없음** (`/fleet/manual_ship` `RobotCommand`, `MANUAL_SHIP_DONE`은 1.7에 있음).
- 줄: C (C-05 → C-06 판단).

## 1. 의도

12-07 시험(R-20 · R-21)에서 출고 팔이 빈 바구니를 놓지 못해 Pode가 출고 도크에 붙잡혔고, 풀 방법이 없었습니다. Q-11(2026-12-07)로 "출고 팔 장애 때 사람이 바구니를 옮기고, 관리자 버튼 하나로 주문 출고 처리와 Pode 풀기를 한 번에 한다"고 정했습니다. fleet 몫(#44)은 들어갔고, 주문 코어가 비어 있어 지금은 `NOT_IMPLEMENTED`로 거절됩니다.

이 일이 끝나면 관리자는 출고 쪽에 붙잡힌 Pode를 화면에서 [수동 출고 완료]로 풀고, 그 Pode가 실은 건은 출고(`SHIPPED` 또는 `PARTIAL`)로 끝납니다.

붙잡히는 세 경우(fleet RQ-F8):

| 경우 | 운반 건 | 화면에 운반 건 카드 |
|---|---|---|
| 1. 찬 바구니를 못 뺌(`swap_fail=TAKE_FULL`, 팔 장애로 봄) | `HELD`(`ARM_FAULT`) | 있음 |
| 2. 출고 팔 ERROR · 락 풀림으로 출고 도크 · 출고 대기 자리에서 기다림(Q-11: 보류하지 않음) | 운반 중 | 있음 |
| 3. 출고는 됐는데 빈 바구니를 못 놓음(`swap_fail=PUT_EMPTY`) | 이미 `SHIPPED`(없음) | 없음 |

## 2. 정한 것 (2026-12-09 사용자)

| 물음 | 정함 | 까닭 · 대가 |
|---|---|---|
| 관리자가 어디서 어느 Pode를 고르나 | **A안: 출고 팔(`arm_ship`) 카드에 버튼, 확인 창에서 Pode를 고름.** 창에 그 Pode의 운반 건과 바뀔 결과를 보임 | 세 경우를 모두 덮고 작음. Pode를 잘못 고를 위험은 창의 건 · 결과 표시와 fleet 거절(출고 쪽에 없음, 교환 실패 · 출고 팔 장애 없음)로 줄임 |
| 버튼을 언제 보이나 | 출고 팔 상태와 상관없이 늘 | 화면은 교환 실패 여부를 모름. 받을지는 fleet이 판단하고 거절 까닭을 보임 |
| 접수와 완료 (F-21, 박정욱 님도 제안대로 정함 12-09 3차 회신. #44가 그렇게 동작하는지는 박정욱 님이 확인해 알려 줌) | 명령 결과는 접수 판단만. **진행 표시 가안**: 받으면 출고 팔 카드에 "podeN 수동 출고 처리 중". 경우 1 · 2는 그 운반 건이 출고(`SHIPPED` · `PARTIAL`)로 바뀌면 "출고 반영됨, Pode 풀림은 현장 확인"으로 바꿈. 경우 3은 운반 건 카드가 없으므로 처리 중 표시 뒤 현장 확인. "풀림" 표시(`MANUAL_SHIP_DONE`)는 C-09a로 | 알림 받기(C-09a)가 아직 없음. `PUT_EMPTY` 뒤에는 운반 건 카드가 없어 Pode 기준 표시가 필요(11장 4번) |
| 브리지 대상 확인 | Pode 이름(`config/robots.yaml`의 `type: pode`) | 지금 `RobotCommand` 대상 확인은 팔 목록(`ARMS`)뿐 |
| 재고 | 새 코드 없음. 끝 보고가 기존 `ReportTrip` 경로로 가면 `ship_stock`이 한 번만 뺌 | `stock_ledger`의 `SHIP` 줄 확인으로 이미 한 번만 |
| 모드 제한 | 없음. NORMAL · TEST 모두 | 운영 중 장애 처리 버튼 |
| 주문 코어 처리 | 3장대로 | — |
| 승인으로 볼 답 | **가안(2026-12-10 유지 확정, fleet 개발 요청 14판에 적어 박정욱 님께 알림): 브리지 `accepted=true`면 `result`가 `APPLIED` · `DUPLICATE` · `LATE_REPORT` 어느 것이든 Pode를 풂.** `accepted=false`(`DB_ERROR`)일 때만 기다림. DB 출고 · central 끝 보고 · Pode 풀기의 조건은 답마다 다르며 4-1 표대로 함. `LATE_REPORT`면 central에 끝 보고를 보내지 않음 | fleet `ManualShipReleaseCmd` 설명("이미 끝난 건도 승인")과 같음. 사람이 이미 바구니를 옮겼으므로 Pode를 붙잡을 까닭이 없음. `LATE_REPORT`면 DB 출고 · 재고 빼기가 안 되었고, 브리지가 연 `LATE_REPORT` 알림이 그 건의 정리 대상이 됨(정리 방법은 `Q-29` 안건). fleet 로그 WARN 한 줄 |
| fleet 노드 · `manager.py` · `manager_route.py` 몇 줄 | **승인 입력 길**(`report_queue` → `adapters.py` → `fleet_manager_node.py` → `manager.py`, 4-2)은 제 몫: fleet 개발 요청 4장 "끝 보고 승인 입력"(8판부터)과 이번 주 순서 ④ "끝 보고 승인 입력은 제가 먼저 올림". 박정욱 님 PR 리뷰. **Pode 붙잡기 · 대기 자리 보내기**(4-3, `manager_route.py` · 교통 층)는 7-3에서 박정욱 님 몫으로 둔 RQ-F8(Pode 풀기 · 출고 도크 구역) 안이지만 **제가 고치고 박정욱 님이 PR 리뷰(2026-12-10 사용자 정함)**. fleet 개발 요청 14판 RQ-F8 "C-05에서 바뀌는 것"에 적어 알림. 리뷰 받을 파일: `adapters.py` · `fleet_manager_node.py` · `manager.py` · `manager_route.py`(교통 층 파일이 더 필요하면 계획에서 더함) | 승인 입력이 노드를 거쳐야 하고, 승인 대기 중 Pode 붙잡기 · 승인 뒤 대기 자리 보내기가 fleet 쪽에 있어야 함(4-3) |
| fleet 재시작 중 승인 대기 | 이번에 다루지 않음. RQ-F1(다음 주)에서 | — |
| 수동 출고 건을 DB에서 가르기 (내 판단) | 끝 사유는 교환 출고와 같게 두고, 가르는 근거는 `admin_action`의 `MANUAL_SHIP` 기록(대상 Pode · 시각)으로 함 | `detail`은 `ReportTrip`에 실리지 않아 DB에 안 남음. `FORCED_SHIP` 끝 사유를 쓰면 다른 뜻과 섞임 |
| 승인 안 됨 사건 (내 판단) | 새 fleet 사건을 만들지 않음(contract 그대로). 브리지가 `LATE_REPORT` 알림을 이미 열고, fleet은 로그 WARN 한 줄 | 새 사건 코드는 contract 1.8 · 명세 · 시험 고침이 필요 |
| 승인 대기 중 Pode 움직임 (11장 2번 반영) | **명령을 받을 때 fleet이 그 Pode의 도크 접근을 막고 지금 자리에 붙잡음. 승인과 교환 끝을 모두 확인한 뒤(`_release_manual_ready`) 출고 호출을 거두고 대기 자리로 보냄.** 주문 코어는 승인 때 `outbound_goal`만 비우고 호출 거두기 · 이동은 fleet이 함(4-3) | `step()`만 막으면 출고 대기 자리 Pode가 기존 호출대로 도크로 감(검토자 재현). 지금 `on_dispatch_cancel`은 호출을 거두면서 바로 대기 자리로 출발시키므로 승인 전에는 쓸 수 없음. 앞 판의 "승인 때 주문 코어가 `CancelDispatchCmd`" 안은 버림 |
| 끝 보고를 이미 낸 Pode (11장 3번 반영) | 주문 코어가 로봇마다 **마지막 끝 보고(건 · 결과 · 승인 여부)**를 들고 있음. 실은 건이 없어도 마지막 끝 보고가 승인 전이면 그 승인을 기다리고 끝 보고를 새로 만들지 않음 | `PUT_EMPTY`면 찬 바구니를 뺄 때 끝 보고를 대기열에 넣고 바로 건 연결을 비우므로, 브리지 답 전에도 "실은 건 없음"이 됨(검토자 재현) |

## 3. 주문 코어 (`orders/orchestrator.py`)

### 3-1. `on_manual_ship(robot) -> (accepted: bool, reason: str, detail: str)`

fleet `FleetManager.on_manual_ship`이 위치(출고 도크 · 출고 대기 노드)와 `arm.manual_ship_refusal`(교환 실패 또는 출고 팔 ERROR · 락 풀림)을 확인한 **뒤** 부릅니다. 받으면 fleet이 교환을 멈춥니다(`arm.stop_swap`).

| 그 Pode의 상태 | 처리 | 답 |
|---|---|---|
| 이미 수동 출고 승인 대기 | 아무것도 안 함 | `(False, NOT_READY, "manual ship pending")` |
| 실은 건 있음, 단계가 교환 대기 · 교환 중(운반 중) 또는 보류 | 결과 = 교환 출고와 같은 규칙(`PARTIAL if missing or aborted or forced else SHIPPED`). `_report_final(robot, 결과, …)`로 끝 보고. 보류면 보류 기록도 지움(`_report_final`이 함). 그 Pode를 승인 대기(`_manual[robot] = (건, 결과)`)로 둠 | `(True, "", "<건> <결과>")` |
| 실은 건 있음, 단계가 담는 중 등 출고 쪽이 아닌 단계 | 아무것도 안 함(fleet 위치 확인이 먼저 막지만 주문 코어도 지킴) | `(False, ORDER_STATE, …)` |
| 실은 건 없음, 마지막 끝 보고가 승인 전(경우 3에서 브리지 답이 아직 안 옴) | 끝 보고를 새로 만들지 않음. 바구니 `EMPTY`, 단계 · 팔 물음 · `held` 비움. 승인 대기(`_manual[robot] = (마지막 끝 보고의 건, 결과)`)로 두고 그 끝 보고의 승인을 기다림 | `(True, "", "<건> <결과> pending")` |
| 실은 건 없음, 마지막 끝 보고가 승인됨 또는 없음(경우 3) | 바구니 `EMPTY`, 단계 · 팔 물음 · **보류 표시(`held`)** 비움(교환 실패가 한도를 넘으면 `ArmFault`로 `held = ARM_FAULT`가 남아 있음). 승인 뒤 풀기(3-2)와 같이 출고 호출 기록(`outbound_goal` · `dispatch_failures` · `dispatch_retry_at` · `dispatch_reason`)도 비움(풀기가 거둔 출고 호출의 `CANCELED`를 실패로 세어 `DISPATCH_RETRY`로 다시 부르지 않게). `ManualShipReleaseCmd(robot, "", "")`를 바로 냄 | `(True, "", "no order")` |

- 승인 대기 Pode는 바구니가 `EMPTY`여도(위 표 마지막 두 줄) 새 운반 건을 받지 않습니다. 주문 코어 `_can_bind`가 `_manual`을 검사하기 때문입니다(`not self._is_manual(rec)`).
- **로봇마다 마지막 끝 보고** `_last_final[robot] = (order_id, 결과, acked)`(이름은 내 판단): `_report_final`이 끝 보고를 낼 때 `acked=False`로 적고, 4-1 표에서 "Pode 풂"인 답이 오면 `acked=True`. 보통 출고 흐름은 이 기록을 읽지 않음. fleet 재시작 때 되살리지 않음(RQ-F1).

- **승인 대기 Pode의 `step()`을 멈춥니다.** 새 주문 배정은 바구니가 `FULL`로 남아 이미 막힙니다(`_can_bind`는 `EMPTY` 요구, 교통 층도 `hold` · `dispatch` 있는 로봇은 안 고름). 막아야 할 것은 `step()`입니다. `_report_final`이 `held`를 비우면 교환 단계 · `FULL`인 Pode에 tick마다 `ArmSwapCmd`를 다시 냅니다(fleet은 수동 출고 중이라 받지 않지만 헛 명령). `_manual`에 있는 Pode는 `step()`에서 건너뜁니다.
- 끝 보고의 `end_reason`과 `detail`: 교환 출고 경로와 같게 씁니다. `detail`의 `manual_ship` 표시는 fleet 로그 · central에만 남습니다(2장 "DB에서 가르기").
- 입력 기록 · 재생(`--record`, `tools/replay.py`)에 새 입력이 남아야 합니다(`FleetManager`의 다른 입력과 같은 방식).

### 3-2. 끝 보고 승인 입력 `on_report_applied(order_id, result)` (이름은 내 판단)

- `report_queue`가 끝 보고(`ReportOrderCmd`를 `ReportTrip`으로 보낸 것)의 답 가운데 4-1 표에서 "Pode 풂"인 답을 확인하면 그 건 번호와 응답 `result`를 넘깁니다.
- 그 건이 `_last_final[robot]`의 건이면 `acked=True`로 적습니다.
- 승인 대기 중인 Pode의 건이면: 바구니 `EMPTY`, 단계 · 팔 물음 비움, `outbound_goal` 비움(호출 거두기와 이동은 fleet, 4-3), `_manual`에서 빼고 `ManualShipReleaseCmd(robot, order_id, 결과)`를 **한 번** 냅니다. `ReleaseCmd`는 내지 않습니다(fleet `_release_manual_ready`가 구역을 풂).
- 승인 대기 건이 아니면 `acked` 기록만 하고 무시합니다. 보통 출고 흐름은 바뀌지 않습니다.
- 브리지 `DB_ERROR`(`accepted=false`)는 대기열이 다시 보내므로 승인이 올 때까지 Pode는 그 자리에 있습니다.
- `LATE_REPORT`면 위와 같이 풀되, fleet 로그에 WARN 한 줄을 남깁니다(2장 "승인으로 볼 답", 4-1).
- 빠져나갈 길(내 판단): 승인 대기 Pode를 [치움] → [다시 투입]하거나 격리되면 `_manual`에서 뺍니다(`on_robot_removed` · `on_robot_reinstated` · 격리 입력). fleet arm 쪽 `manual` 표시는 다시 투입 때 `ArmResetCmd(forget)`로 지워짐.

### 3-3. 늦은 교환 결과

fleet이 교환을 멈춘 뒤 앞선 `ArmSwapResult`가 늦게 오면, **그 Pode가 `_manual`에 있을 때만** 주문 코어가 버립니다. "실은 건이 없음"으로 넓히면 찬 바구니를 뺀 뒤 빈 바구니 놓기를 다시 한 보통 결과까지 버려 보통 흐름이 깨집니다. 수동 출고 중 결과는 fleet arm도 버리고(`jobs.py:165-172`), 끝난 뒤 결과는 `ArmLate`로 옵니다.

## 4. 승인 입력 길 · Pode 붙잡기 (`report_queue.py` · fleet 노드 · `manager.py` · `manager_route.py`)

### 4-1. 브리지 답마다 할 일 (11장 1번 반영)

끝 보고(끝 상태 `SHIPPED` · `PARTIAL` · `CANCELED`의 `ReportOrderCmd`)에 대한 브리지 답:

| 브리지 답 | DB 출고 · 재고 빼기 | central 끝 보고 | Pode |
|---|---|---|---|
| `APPLIED` | 이번에 반영 | 보냄 | 풂 |
| `DUPLICATE` | 같은 끝 보고가 이미 반영함 | 보냄 | 풂 |
| `LATE_REPORT` | 반영 안 됨. 브리지가 연 `LATE_REPORT` 알림이 그 건의 정리 대상(`Q-29`) | **보내지 않음** | 풂(가안) + fleet 로그 WARN |
| `DB_ERROR`(`accepted=false`) | 아직. 대기열이 다시 보냄 | 아직 | 기다림 |

- `DUPLICATE`를 반영됨으로 보는 까닭: 브리지는 같은 보고를 다시 받거나 더 오래된 보고를 받을 때 `DUPLICATE`를 줍니다. 한 건에서 끝 보고 뒤에 더 나중 보고는 없고(끝 보고가 마지막), 주문 코어는 **끝 보고의 답만** 승인으로 씁니다. 그러므로 끝 보고에 대한 `DUPLICATE`는 "같은 끝 보고가 이미 들어감"(앞 답을 잃고 다시 보낸 경우)입니다. 계획에서 브리지 `core/reports.py`의 판정으로 이 전제를 한 번 더 확인합니다.
- `report_queue` 고침(C-01에서 하려던 것을 당김): 지금은 `LATE_REPORT` 답 뒤에도 central에 끝 보고를 보냅니다(검토자 재현). `LATE_REPORT`면 central로 넘기지 않게 고칩니다.

### 4-2. 승인 입력 길

- `ReportQueue.answer()`의 `kind == TRIP and isinstance(origin, ReportOrderCmd)` 갈래(브리지가 끝 보고를 받음)에서, 4-1 표의 "Pode 풂" 답이면 그 건 번호와 `result`를 노드에 알립니다. 반환값을 늘릴지 콜백을 둘지는 만드는 사람이 정합니다(지금 반환은 central 거절 때의 `ReportOrderCmd`).
- 브리지는 `ReportTrip` 응답의 `result` 칸에 `APPLIED` · `DUPLICATE` · `LATE_REPORT`를 이미 싣습니다(`core/types.py:20-23`). 지금 fleet 노드는 `accepted`만 읽고 버리므로(`adapters.report_trip_accepted`, `adapters.py:399-400`), `adapters.py`가 `result`도 넘기게 고칩니다. 브리지는 고치지 않습니다.
- 노드(`fleet_manager_node.py`, `answer`를 부르는 자리)가 `core.on_report_applied(order_id, result)`를 부릅니다. `FleetManager.on_report_applied`가 기록하고 주문 코어로 넘깁니다.

### 4-3. 승인 대기 중 Pode 붙잡기와 승인 뒤 보내기 (11장 2번 반영)

- **접수 때**: `FleetManager.on_manual_ship`이 주문 코어의 접수를 받으면 그 Pode의 도크 접근을 막고 지금 자리에 붙잡습니다. 출고 대기 자리에서 도크가 비어도 움직이지 않아야 합니다. 출고 호출은 아직 거두지 않습니다(지금 `on_dispatch_cancel`은 거두면서 바로 대기 자리로 출발시킴).
- **풀 때**: `_release_manual_ready`가 승인(`ManualShipReleaseCmd`)과 교환 끝을 확인한 뒤, 그 Pode의 출고 호출을 거두고 대기 자리로 보냅니다(`end_manual_ship` → `ArmResetCmd` → 호출 거두기 · 붙잡음 풂 → `MANUAL_SHIP_DONE`). 출고 도크에 있던 Pode도 같은 순서로 대기 자리로 갑니다.
- 붙잡는 방법(교통 층의 기존 `hold`를 쓸지, 새 입력을 둘지)은 계획에서 fleet 코드로 정하고 박정욱 님 리뷰를 받습니다. 교통 층 파일(`traffic/zone/calls.py` 등)이 바뀌면 리뷰 파일에 더합니다.
- 주문 코어는 승인 때 `outbound_goal`만 비웁니다. 거둔 호출의 `DispatchResult(CANCELED)`가 늦게 와도 `outbound_goal`과 맞지 않으니 실패로 세지 않습니다.

**`adapters.py` · `fleet_manager_node.py` · `manager.py` · `manager_route.py`는 박정욱 님 파일이므로 PR 리뷰를 받습니다.**

## 5. 브리지 (`pc/service_bridge`)

- `core/admin_commands.py` `COMMANDS`에 `manual_ship`: `RobotCommand`, 대상 칸 `robot_id`, 동작 `MANUAL_SHIP`. 대상 확인은 Pode 이름 목록(`config/robots.yaml`의 `type: pode`, 읽는 방법은 만드는 사람이 정함). 모르는 Pode는 기존과 같이 404 `UNKNOWN_ROBOT`.
- DB: `ck_admin_action_action`에 `MANUAL_SHIP`을 더함(`design/db/order_db_extra.sql`, DB 설계 문서). **이미 있는 DB용 마이그레이션 파일에도 같은 CHECK 고침을 넣고**(`design/db/README.md`의 마이그레이션 방식대로), **배포 순서는 마이그레이션 먼저, 브리지 나중**(거꾸로면 `MANUAL_SHIP` 기록이 CHECK에 걸림). 같은 `request_id` 다시 보내기 · 동시 충돌은 기존 장치 그대로.
- 보내기(`ros/command_sender.py`) · 결과 반영(`ReportCommand`)은 기존 그대로.
- 관리자 화면 자료에 Pode 이름 목록을 실음(확인 창 선택지).

## 6. 관리자 화면 (`web/static/admin/`, `common/words.js`)

- 출고 팔 카드에 [수동 출고 완료] 버튼(늘 보임).
- 확인 창: Pode 고르기(목록 순서), 고른 Pode에 묶인 끝나지 않은 운반 건(운반 건 카드의 `robotId`로 찾음)과 바뀔 결과. 결과 글은 교환 출고 규칙과 같은 판단을 화면에서 미리 보이는 것이고, 실제 결과는 주문 코어가 정함(화면 글은 "출고(SHIPPED) 예정" 정도로). 건이 없으면 "실은 건 없음 — Pode만 풂". 현장 안전 문구와 바구니 처리 안내 문구(11장 4번 반영, 안전 문구는 fleet 개발 요청 2-4절 5번과 같은 뜻).

  ```
  ┌ 수동 출고 완료 ─────────────────────────────┐
  │ Pode  ( ) pode1  (•) pode2  ( ) pode3       │
  │ 실은 건: T-12 · 운반 중 → 출고 예정         │
  │ ⚠ 바구니를 만지기 전에 출고 팔을 [락 해제]  │
  │   하거나 비상정지로 멈추고, 팔과 Pode가     │
  │   멈췄는지 확인하세요.                      │
  │ 찬 바구니를 출고대로 옮기고 빈 바구니를     │
  │ 올린 뒤 누르세요.                           │
  │              [취소]  [보내기]               │
  └─────────────────────────────────────────────┘
  ```
- 명령 결과: 받음 → "접수됨, 출고 반영 뒤 Pode가 풀립니다", 거절 → 거절 까닭(C-03 표시 그대로, `NOT_READY` · `ORDER_STATE` · `NOT_IMPLEMENTED` 문구).
- 진행 표시(가안, 2장 F-21 줄): 받은 뒤 출고 팔 카드에 Pode 기준 한 줄.

  ```
  ┌ 출고 팔 arm_ship ──────── READY ┐
  │ pode2 수동 출고 처리 중 (T-12)  │   ← 받은 뒤
  │ pode2 출고 반영됨,              │   ← T-12가 SHIPPED · PARTIAL로 바뀐 뒤(경우 1 · 2)
  │   Pode 풀림은 현장 확인         │
  │ [락 해제] [수동 출고 완료]      │
  └─────────────────────────────────┘
  ```
  경우 3(실은 건 없음)은 "처리 중" 줄 뒤 현장에서 확인합니다. 줄은 화면이 들고 있는 값이라 새로 고침하면 사라집니다(내 판단, "풀림" 표시는 C-09a에서 `MANUAL_SHIP_DONE`으로).
- `request_id`는 기존대로 창을 열 때 만들고 다시 보내기에는 같은 값.

## 7. 문서

- 인터페이스 명세 3.3 `/fleet/manual_ship` 줄의 "fleet이 아직 열지 않음"을 지우고, 주문 코어 처리 · 승인 입력 요약. 새 사건 코드는 없음. 거절 사유 칸도 함께 점검(지금 명세는 `NOT_READY` · `ORDER_STATE`만 적었고, 주문 코어가 없을 때 fleet이 내는 `NOT_IMPLEMENTED`는 빠져 있음).
- DB 설계 문서 `admin_action` 동작 값, 마이그레이션 파일과 배포 순서(마이그레이션 → 브리지).
- 설계 검토 사항: `Q-29`(끝 보고 미반영 정리, 병합 전 번호 `Q-28`)에 "`LATE_REPORT` 답이면 central에 보내지 않음(C-05에서 고침)"을 적음.
- 서비스 브리지 README 관리 명령 표.
- 로드맵 C-05 줄은 다른 세션 커밋 뒤.

## 8. 합격 기준

1. 세 경우 모두: 버튼 → 접수 → (1 · 2는 끝 보고 반영 뒤) Pode 풀림, `MANUAL_SHIP_DONE` 한 번.
2. 같은 `request_id`로 다시 보내도 출고 · 재고 빼기 · Pode 풀기가 한 번씩만(fleet RQ-F8 · F-21).
3. 승인 전 그 Pode는 새 주문에 배정되지 않고, 주문 코어가 교환을 다시 묻지 않음.
4. **승인 대기 중 Pode는 움직이지 않음**: 브리지 답을 늦춘 채 출고 도크가 비어도 출고 대기 자리의 Pode가 도크로 가지 않음. 승인과 교환 끝 뒤에 출고 호출이 거둬지고 대기 자리로 감(출고 도크에 있던 Pode도).
5. 답마다(4-1 표):
   - `APPLIED`: 출고 · 재고 한 번, central 끝 보고, Pode 풀림.
   - 앞 답을 잃고 같은 끝 보고를 다시 보내 `DUPLICATE`: 출고 · 재고가 다시 빠지지 않고 Pode 풀림.
   - 더 오래된 보고(끝 보고가 아닌 것)의 `DUPLICATE`: Pode를 풀지 않음.
   - `LATE_REPORT`: Pode 풀림, fleet 로그 WARN, **central에 끝 보고를 보내지 않음**, 브리지 `LATE_REPORT` 알림이 열림.
   - `DB_ERROR`: Pode 그대로, 회복 뒤 한 번 풀림.
6. **`PUT_EMPTY`와 DB 응답 지연이 겹침**: 끝 보고 답 전에 수동 출고를 받으면 끝 보고를 새로 만들지 않고 그 답을 기다렸다가 풂. 답이 이미 왔으면 바로 풂.
7. 재고 예외: 재고가 모자라 `NEGATIVE_STOCK`, 원장 오류로 `STOCK_SHIP_FAILED`가 날 때 기존 알림이 관리자 화면에 뜸(새 코드 없이 기존 경로로 오는지 확인).
8. 마이그레이션을 적용한 기존 DB에서 `MANUAL_SHIP` 기록이 들어감.
9. 출고 쪽이 아닌 Pode, 교환 실패 · 출고 팔 장애가 없는 Pode는 거절(fleet), 화면에 까닭.
10. 확인 창에 안전 문구, 받은 뒤 출고 팔 카드에 진행 줄(6장).
11. 보통 교환 출고 흐름과 기존 시험이 그대로 통과.

## 9. 브랜치 · PR

- `feat/sprint6-order-manage`(C-03 끝)에 `origin/dev`(#44 포함, `e175296`)를 합친 뒤(2026-12-10) 그 위에서 합니다. C-03 PR이 먼저 들어가면 `dev`에서 새로 땁니다.
- PR 하나. `adapters.py` · `fleet_manager_node.py` · `manager.py` · `manager_route.py`(와 교통 층 파일이 바뀌면 그 파일) 줄은 박정욱 님 리뷰.
- `dev` 병합(2026-12-10, `e175296`까지 받음)에서 이 브랜치의 `Q-28`(끝 보고 미반영 정리)과 `dev`의 `Q-28`(도킹 실패 격리 도크 구역)이 겹쳐, 이 브랜치 쪽을 `Q-29`로 바꾸고 참조(`abort_trip.py` 안내 글)를 고침.

## 10. 하지 않는 것

- fleet 재시작 중 승인 대기 되살리기(RQ-F1).
- `MANUAL_SHIP_DONE` 화면 알림(C-09a), Pode 카드 줄(C안), [교환 다시 요청](F-15 다음 토의), 출고 도크 막힘 배차 멈춤(C-06).

## 11. 검토 의견

구현 전에 출고 승인 기준, 승인 대기 중 Pode 이동, `PUT_EMPTY` 처리 조건을 보완할 것을 권합니다.

1. **높음 · DB 출고 확정, central 끝 보고, Pode 해제의 조건을 각각 정해야 합니다 (§2~§4, §8).** §2·§3은 `LATE_REPORT`에도 Pode를 풀도록 하고, §4의 승인 전달 조건은 `APPLIED`·`DUPLICATE`입니다. `LATE_REPORT`에서는 브리지가 상태와 수량을 반영하지 않습니다. `DUPLICATE`는 동일 보고의 재전송과 더 오래된 보고에 모두 반환되므로, 해당 운반 건의 끝 상태가 이미 반영됐는지 확인해야 합니다. 현행 대기열이 `LATE_REPORT` 응답 뒤에도 central에 `SHIPPED`를 보내는 것을 재현했습니다. 응답 종류별로 세 조건을 표에 명시하고, 미반영 상태에서 물리적 해제를 허용한다면 해당 건을 별도 정리 대상으로 남깁니다. 동일 보고의 응답 유실, 더 오래된 보고, `LATE_REPORT`를 각각 시험합니다. [브리지 응답 판정](../../../pc/service_bridge/service_bridge/core/reports.py) · [보고 대기열](../../../pc/fleet_manager/fleet_manager/report_queue.py)

2. **높음 · 승인 대기 중에는 기존 출고 호출의 진행도 막아야 합니다 (§2, §3, §8).** 팀 `dev`의 Fleet 코어에서 승인 없이 주문 쪽 `step()`만 막았을 때, 출고 대기 자리의 Pode가 기존 호출에 따라 도크까지 이동하는 것을 재현했습니다. 현행 `CancelDispatchCmd`는 호출을 거두면서 대기 자리로의 이동을 시작할 수 있습니다. 명령 접수 때는 도크 접근을 막고 현재 자리를 유지한 뒤, 출고 승인과 교환 종료를 확인하고 대기 자리로 보내는 순서를 정합니다. DB 응답을 지연시킨 상태에서 도크가 비어도 Pode가 움직이지 않는지 시험합니다. [주문·교통 진행 순서](../../../pc/fleet_core/fleet_core/manager_route.py) · [호출 취소·해제](../../../pc/fleet_core/fleet_core/traffic/zone/calls.py)

3. **높음 · `PUT_EMPTY` 실패 뒤 운반 건이 비어 있어도 DB 출고를 확인해야 합니다 (§1, §3-1, §8).** 찬 바구니를 빼면 Fleet은 끝 보고를 대기열에 넣고 즉시 Pode의 운반 건 연결을 비웁니다. 브리지 응답 전에도 `실은 건 없음`이 되는 것을 재현했습니다. 직전 운반 건과 보고 상태를 유지해 `SHIPPED`·`PARTIAL`이 확인된 건과 승인이 대기 중인 건을 구분합니다. 대기 중이면 기존 끝 보고를 기다리고, 해당 건의 끝 보고를 중복 생성하지 않습니다. `PUT_EMPTY`와 DB 응답 지연이 겹치는 경우를 시험에 추가합니다. [교환 결과와 끝 보고](../../../pc/fleet_core/fleet_core/orders/orchestrator.py)

4. **보통 · 확인 창에 현장 안전 조건과 Pode 기준 진행 표시를 넣습니다 (§6, §8).** Fleet의 교환 취소는 명령 접수 뒤에 시작될 수 있습니다. 작업자가 바구니를 만지기 전에 현장 절차에 따라 팔과 Pode의 정지를 확인하도록 안내합니다. `PUT_EMPTY` 뒤에는 운반 건 카드가 없으므로, F-21의 처리 중과 해제 완료를 Pode 기준으로 확인할 수 있어야 합니다. [Fleet 요청 F-21](../../../reports/스프린트_6회차/개발요청_fleet_시험모드_재시작복구_2026-12-07_사람용.md)

5. **보통 · 재고 차감 예외와 기존 DB 배포를 합격 기준에 넣습니다 (§5, §8).** `APPLIED`여도 재고 부족 시 일부만 차감하거나, 원장 오류 시 차감 없이 출고 상태를 저장하는 경로가 있습니다. 정상 출고에서 중복 차감이 없음을 확인하고, `NEGATIVE_STOCK`·`STOCK_SHIP_FAILED`에서 화면과 운영자가 어떻게 예외를 확인하는지 시험합니다. `MANUAL_SHIP`을 허용하는 CHECK 변경은 기존 DB용 마이그레이션에도 넣고, 브리지 배포 전에 적용하는 순서를 적습니다. [출고 재고 처리](../../../pc/service_bridge/service_bridge/core/stock.py) · [기존 DB 마이그레이션](../../../design/db/README.md)

**병합 확인 (§9)** · 병합 미리보기에서 이 브랜치의 끝 보고 미반영 안건과 팀 `dev`의 도킹 실패 뒤 구역 해제 안건이 모두 `Q-28`을 사용합니다. 병합할 때 두 안건을 보존하고 번호와 참조를 정리합니다. [설계 검토 사항](../../설계/설계_검토_사항.md)

**검증 결과** · 기능 브랜치의 주문 코어·보고 대기열 테스트 100개와 팀 `dev`의 RQ-F8 테스트 23개가 통과했습니다. `LATE_REPORT` 뒤 central 끝 보고, 승인 대기 중 도크 이동, DB 응답 전 `PUT_EMPTY`의 운반 건 연결 해제를 기존 코드와 가짜 입력으로 재현했습니다. C-05 신규 흐름의 DB 연동과 실물 동작은 이후 검증 범위입니다.

## 12. 검토 의견 반영 (2판, 2026-12-09)

| 11장 의견 | 반영 | 자리 |
|---|---|---|
| 1. 답마다 DB 출고 · central 끝 보고 · Pode 풀기 조건 | 답마다 표로 정함. `LATE_REPORT`는 Pode만 풀고(가안) central에 보내지 않으며 브리지 알림이 정리 대상. `DUPLICATE`는 끝 보고의 답만 쓰므로 "같은 끝 보고 반영됨"으로 봄. `report_queue`의 `LATE_REPORT` 뒤 central 보냄을 고침(C-01에서 당김). 응답 유실 · 오래된 보고 · `LATE_REPORT` 시험 | 2장, 4-1, 8장 5 |
| 2. 승인 대기 중 기존 출고 호출 진행 막기 | 접수 때 fleet이 도크 접근을 막고 제자리에 붙잡음. 승인과 교환 끝 뒤 `_release_manual_ready`가 호출을 거두고 대기 자리로 보냄. 앞 판의 "승인 때 주문 코어가 `CancelDispatchCmd`"는 버림. `manager_route.py`를 리뷰 파일에 더함. DB 지연 중 도크가 비어도 안 움직이는지 시험 | 2장, 4-3, 8장 4 |
| 3. `PUT_EMPTY` 뒤 건이 비어도 DB 출고 확인 | 로봇마다 마지막 끝 보고(건 · 결과 · 승인 여부)를 들고, 승인 전이면 끝 보고를 새로 만들지 않고 기다림. `PUT_EMPTY` + DB 지연 시험 | 2장, 3-1, 8장 6 |
| 4. 확인 창 안전 조건 · Pode 기준 진행 표시 | 안전 문구를 창에 넣음. 진행 표시 가안: 출고 팔 카드에 "podeN 수동 출고 처리 중" → (경우 1 · 2) "출고 반영됨, Pode 풀림은 현장 확인". 풀림 표시는 C-09a | 2장, 6장, 8장 10 |
| 5. 재고 예외 · 기존 DB 배포 | `NEGATIVE_STOCK` · `STOCK_SHIP_FAILED` 알림 확인을 합격 기준에. 마이그레이션 파일에 CHECK 고침, 배포는 마이그레이션 먼저 | 5장, 7장, 8장 7 · 8 |
| 병합 확인 (`Q-28` 겹침) | 병합(2026-12-10)에서 이 브랜치 쪽을 `Q-29`로 바꾸고 참조 고침 | 7장, 9장 |
