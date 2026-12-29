# fleet_manager

`fleet_core`의 `FleetManager`를 ROS 2 노드(`fleet_manager_node`)로 감싼 패키지입니다.

## 동시성 구조 (IR-30)

`main()`은 `MultiThreadedExecutor`(`make_executor()`)로 돕니다. 코어 상태는 지금처럼 한 곳에서만 바뀝니다(단일 writer).

| 그룹 | 콜백 | 하는 일 |
|---|---|---|
| 코어 그룹 (`MutuallyExclusiveCallbackGroup` 하나) | 틱, heartbeat, `/fleet/robots` 발행, 서버(`confirm_clear` · `reinstate` · `force_ship`) | `self.core`와 노드 상태(`_pode_states`, `_goals` 등)를 바꾸는 유일한 곳 |
| 받은 편지함 그룹 (코어 그룹과 다른 그룹) | 구독(`robot_state` · `arm_state` · `order_board` · `system_mode` · `central_state` · `estop`(`/safety/estop`)), 액션 goal 수락 · feedback · 결과, 서비스 응답(`check_clear` · `report_order` · `set_mode`) | 처리 함수와 인자를 `Inbox`(스레드 안전한 큐)에 넣기만 함 |

- **큐 비우기**: 틱 시작과 서버 콜백 시작에서 큐를 비우고, 넣은 순서대로 처리 함수를 부릅니다. 그래서 큐에서 꺼낸 순서가 코어 입력 기록(`record_to`, `--record`) 순서이고, `tools/replay.py`로 재생하면 같은 판단이 나옵니다.
- **future 완료 콜백**: rclpy는 future의 완료 콜백을 실행기 작업으로 돌려 콜백 그룹의 제약을 받지 않습니다. 그래서 완료 콜백도 `_post`로 큐에 넣기만 합니다.
- **heartbeat를 코어 그룹에 둔 이유**: 코어가 멈추면 heartbeat도 끊겨 로봇이 IR-34대로 서야 하기 때문입니다.
- **콜백 안에서 기다리지 않음**: 동기 `call()`, `spin_until_future_complete`, `spin_once`를 쓰지 않습니다(`test/test_no_blocking_calls.py`가 검사).
- **비상정지 값(`/safety/estop`, ES-09)**: 값을 한 번도 받지 않았으면 비상정지 중과 같이 로봇 · 팔에 새 goal을 보내지 않습니다. estop 노드나 대역 없이 켜면 주문이 와도 움직이지 않습니다.
- **틱 처리 시간**: 큐 비우기를 포함한 틱이 주기(`1 / tick_hz`)를 넘으면 5초에 한 번까지 경고 로그를 냅니다. 큐 길이 최대값은 `Inbox.peak`에 남습니다.

## 켜질 때의 재시작 복구 (C-01)

fleet을 켜면 배정(Pode에 일을 나눠 주는 것)이 바로 열리지 않고, 아래 두 가지가 모두 끝난 뒤에 열립니다. 둘 중 하나라도 남아 있으면 로봇에 목표가 나가지 않습니다.

| 닫는 이유 | 풀리는 때 | 기다리는 동안 로그(5초마다, INFO) |
|---|---|---|
| `mode` | `/system/mode`를 받고 모드가 자리 잡은 뒤 | `MODE_WAIT no /system/mode yet ...` |
| `recovery` | 열린 운반 건 목록을 받아 되살리기를 마친 뒤 | `RECOVERY_WAIT hello` · `board` · `list` · `pose`. 되살리기가 거절되면 `RECOVERY_WAIT rejected`(ERROR) |

- **`RECOVERY_WAIT hello`**: 아직 `Hello` 답(첫 epoch)이 없습니다. epoch를 받아야 목록 요청을 시작합니다.
- **`RECOVERY_WAIT board`**: 첫 epoch는 받았지만 주문판(`/central/orders`)을 아직 한 번도 못 받았습니다. 주문판을 받아야 목록 요청을 보냅니다. 요청을 보내는 순간의 주문판이 "이 목록에 없는 주문은 이미 끝난 건"이라는 판단 기준이 됩니다. 주문 코어가 거절한 주문판(모르는 `run_mode`, 같은 주문 두 번 등)은 이 기준으로 쓰지 않습니다.
- **`RECOVERY_WAIT list`**: 주문판은 받았고 `list_open_trips`의 답을 기다립니다. fleet은 켜질 때의 `Hello`(답을 받을 때까지 같은 `boot_id`로 보냄)로 epoch를 한 번 받고, 그 뒤에는 목록이 거절돼도 `Hello`를 다시 보내지 않습니다(다른 fleet이 `Hello`를 했다면 `INVALID_REQUEST`로 거절되고, 이때는 ERROR 로그를 냅니다. fleet 프로세스가 하나뿐인지 확인하고 다시 켜세요).
- **`RECOVERY_WAIT pose`**: 목록은 받았지만 켜진 뒤 첫 위치를 아직 보내지 않은 운반 Pode가 있습니다(로그에 이름이 나옴). 켜진 지 `startup_wait_s`(기본 10초)까지 받은 목록을 들고 기다리고, 그때까지 위치가 없는 Pode는 바구니 확인 대기로 둔 채 배정을 엽니다.
- **`RECOVERY_WAIT rejected`** (ERROR): 받은 목록을 주문 코어가 거절했습니다(같은 건이 두 번 오는 등 데이터 문제. 까닭은 함께 나가는 `INPUT_REJECTED` 사건에 있음). 배정을 닫아 둔 채 목록을 다시 부르지 않습니다. 주문 데이터를 확인하고 fleet을 다시 켜세요.
- 서비스 브리지나 브리지 대역(`board_trips_stub`)이 없으면 `Hello` 답이 없어 목록 요청을 시작하지 못하므로(`RECOVERY_WAIT hello`) `recovery`가 풀리지 않아 배정이 나가지 않습니다(F-7). 이것은 고장이 아니라 정해진 동작입니다. 진짜 브리지나 대역을 먼저 띄우세요. 파일 없이 뜬 대역은 주문판의 주문을 열린 건으로 돌려줘서 가짜 central과 함께 쓸 수 있습니다(`pc/service_bridge/README.md`).
- **다시 부르기**: 3초 안에 답이 없거나 `accepted=false`(`DB_ERROR` 등)면 1초 뒤, 2초, 4초, 8초, 그 뒤로는 10초 간격(상한)으로 다시 부릅니다. 간격마다 ±20%를 곱해 흩뜨립니다. 다시 보낸 뒤 늦게 온 옛 답은 요청 번호가 달라 버립니다. 실패 로그는 `INVALID_REQUEST`만 ERROR이고, `DB_ERROR` · 답 없음 · 시간 넘김은 INFO입니다. 이 로그들은 사건(`EventOut`)으로 내지 않아 관리자 알림이 쏟아지지 않습니다.
- 답을 받으면 열린 건을 되살리고(`recovered epoch N: ... open trips, basket check [...], dispatch opens` 로그 한 줄) 배정을 엽니다. 이때 `mode`가 남아 있으면 `dispatch closed by mode`로 찍힙니다.

### 바구니 확인 대기와 [다시 투입] 두 길

되살린 뒤 아래 Pode에는 "바구니 확인 대기" 표시가 붙습니다. 표시는 관리자 알림이 아니라 Pode 목록의 `fault_reason = "BASKET_CHECK"`로 보입니다(고장이나 통신 사유가 있으면 그 사유가 먼저 보입니다). 청소 로봇은 대상이 아닙니다.

- 되살린 보류(`HELD`) 건에 이름이 올라 있는 운반 Pode
- 켜진 뒤 첫 위치(`LOCALIZING`이 아닌 첫 보고)가 대기 · 충전 자리 밖이거나, 켜진 지 `startup_wait_s`가 지나도록 위치를 모르는 운반 Pode. "자리 안"은 가장 가까운 지도 노드가 대기 · 충전 자리이고 거리가 0.15 m 이하인 경우입니다.

관리자의 [다시 투입]은 Pode 상태에 따라 두 길로 갈립니다.

| Pode 상태 | [다시 투입]이 하는 일 |
|---|---|
| 바구니 확인 대기 (멈춰 있음) | 표시만 풀고 길 · 목표 · 점유는 그대로 둡니다. 사건 `ROBOT_REINSTATED`(INFO)로 남습니다. 움직이는 중(fleet이 준 목표가 있거나, 없어도 Pode가 `MOVING` 등 주행 중이라 보고)이면 `NOT_STOPPED`, 아직 지도에 오르지 않았으면(보고 없음 · `LOCALIZING`뿐) `NOT_READY`로 거절하고 표시를 유지합니다. |
| 격리(`OUT_OF_SERVICE`) | 지금까지처럼 로봇 객체를 새로 만들어 지도에 다시 올립니다. 표시도 함께 사라집니다. |

두 길 모두 되살린 보류가 아직 남아 있으면 `ORDER_STATE`로 거절합니다. 보류가 끝난 뒤에 다시 투입하세요.
