# 서비스 브리지 개요 (AI용)

- 기준: `dev` 커밋 4b676099 · 2026-12-27
- **원본이 아님.** 충돌하면 원본 문서와 코드를 따른다(코드 > 최신 설계 · 안내 > 낡은 설계). 구현을 설명할 때는 지금 코드를, 바꿀 것을 검토할 때는 결정 상태(`docs/설계/서비스_브리지_기술_조사.md` 7장 · `docs/설계/설계_검토_사항.md`)를 먼저 본다. 표에 "확정"과 메모의 "정정 제안"이 함께 있으면 둘을 구분해 적는다.
- 형제 문서: [주문_운영_시스템_개요_AI.md](주문_운영_시스템_개요_AI.md) · [시험_모드_개요_AI.md](시험_모드_개요_AI.md) · 사람용 [서비스_브리지_개요.html](서비스_브리지_개요.html)
- 경로 줄임: `SB/` = `pc/service_bridge/service_bridge/`

## 0. 이 문서로 할 수 있는 일

- 범위: 웹(HTTP · WebSocket) ↔ ROS 2 변환, DB 트랜잭션 · 잠금 순서, 멱등(같은 키), 재시도 · 시간 한도, 재시작, 세대 번호(epoch), 보낼 목록(`trip_dispatch` outbox), 화면 사건 전달(`ws_event` · LISTEN/NOTIFY). 이 주제들의 주인 문서는 이 문서다.
- 범위 밖(링크만): 업무 상태 · 전이의 업무 뜻 · 재고 · 관리자 조치 · 비상정지 · 작업 모드 → [주문-운영 개요](주문_운영_시스템_개요_AI.md). 정상 ↔ 시험 전환 · DB 복제 · 강제 입력 · 시나리오 → [시험 모드 개요](시험_모드_개요_AI.md). fleet 재시작 복구 → [사람용 안내](../주행_관제_재시작_복구_안내.md) · [AI 작업기록](../주행_관제_재시작_복구_AI_작업기록.md).
- **모드 셋 구분(세 문서 같은 문장):** 운영 모드(`NORMAL`/`TEST`, 브리지가 원본이고 `/system/mode`로 알림, 쓰는 DB를 바꿈 → [시험 모드 개요](시험_모드_개요_AI.md)), 작업 모드(`RUN`/`PAUSE`, DB `run_state`, [작업 시작]/[서비스 정지]로 새 배정을 열고 닫음 → [주문-운영 개요](주문_운영_시스템_개요_AI.md)), 고래밥(RL) 운영(fleet 매개변수 `stand_enabled` → `docs/RL_운영_실행_안내.md`)은 서로 다른 값이다. 비상정지는 모드가 아니다.
- 낡음 확인: `git log 4b676099..HEAD --stat -- pc/service_bridge design/db docs/설계/서비스_브리지_기술_조사.md docs/설계/통신_규칙.md interfaces/fleet_interfaces/contract.yaml`

## 1. 작업별 바로가기

| 하려는 일 | 파일 · 함수 | 함께 고칠 것 | 시험 | 리뷰 · 협의 |
|---|---|---|---|---|
| HTTP API 추가 · 변경 | `SB/web/app.py`(`create_app` 안 라우트), 판단은 `SB/core/*` | [인터페이스 명세](../설계/인터페이스_명세.md) 3.1, 화면 `SB/web/static/common/live.js` | `test_web.py` | 명세와 같은 커밋 |
| WS 사건 추가 | DB 트리거(`design/db/order_db_extra.sql`, `ws_event` INSERT), `SB/core/events.py` `route`, 스냅숏 `SB/core/snapshot.py` | 명세 3.1, 화면 | `test_snapshot_events.py` · `test_web_loop.py` | — |
| fleet 보고 판정 변경 | `SB/core/reports.py` `_apply`, 전이 표 `SB/core/transitions.py` `rejection` | 통신 규칙 IR-24, 주문 DB 설계 5절, SB-01 · SB-03 행 | `test_reports.py` · `test_transitions.py` | 대역 `board_trips_stub`도 `rejection`을 씀 |
| 알림 코드 추가(fleet 사건) | `SB/core/fleet_events.py` `ALERT_CODES` | contract `reason_codes.event`, 명세 2.2, `words.js` | `test_fleet_events.py`, `fleet_core` `test_contract.py` | contract 변경은 명세 · 통신 규칙과 같은 커밋 |
| 관리 명령 추가 | `SB/core/admin_commands.py` `COMMANDS`, 보내기 `SB/ros/command_sender.py`, 요청 만들기 `SB/ros/convert.py` `command_request` | `admin_action` CHECK 마이그레이션(`design/db/migrate/`), 명세 3.1, fleet 쪽 서버, `words.js` `COMMAND_LABEL` | `test_admin_commands.py` · `test_command_sender.py` · `test_commands.py` | fleet 파일은 박정욱 님 PR 리뷰 |
| 운반 건 넘기기 재시도 · 순서 | `SB/core/dispatch.py`(`head_item` · `record_*` · `retry_delay`), `SB/ros/dispatcher.py` | 통신 규칙 IR-40 표 | `test_dispatch.py` · `test_dispatcher_node.py` | 값은 임시(IR-40) |
| Hello · 세대 | `SB/core/hello.py` `_apply` · `_hold_active` | IR-71, fleet 재시작 복구 문서 | `test_hello.py` · `test_board_trips.py` | fleet 쪽 동작은 박정욱 님 리뷰 |
| ROS 이름 · 타입 · QoS | 코드에 문자열을 적지 않음: `contract.name(key)` · `to_ros_qos(contract.qos(key))` (IR-01) | `interfaces/fleet_interfaces/contract.yaml` · 명세 · (필요하면) 통신 규칙 | `fleet_core` `test_contract.py` | contract 판은 자주 올리지 않음 |
| 비상정지 브리지 쪽 | `SB/core/estop.py`, `admin_commands.py` `_place_release`, `bridge_node.py` `_on_estop_msg` | 비상정지 설계(7회차 ES-04 · ES-05) | `test_estop.py` | 비상정지 장치 담당: 확인 필요 |

## 2. 구성요소

한 프로세스(`python -m service_bridge.main`), 두 스레드: 웹(uvicorn)은 메인 스레드, ROS 노드 실행기(`MultiThreadedExecutor`, 4스레드 = DB 풀 크기 4)는 뒷 스레드(`SB/main.py` `main`).

| 이름 | 경로 | 책임 | 하지 않는 일 |
|---|---|---|---|
| 진입점 · 조립 | `SB/main.py` `build` · `main` | 노드 → 전환기(`ModeSwitcher`) → 앱 순서로 만들고 포트(`SwitchPorts`)를 잇는다. 켤 때 두 DSN이 같은 DB면 켜지 않음(`_check_two_dbs`). 끌 때 서버 → 실행기 → 노드 → 풀 순 | — |
| 판단(core) | `SB/core/` | DB 트랜잭션 · 전이 · 멱등 · 재시도 판단. ROS 없이 pytest | ROS 호출 |
| 웹(web) | `SB/web/app.py` · `hub.py` · `listener.py` · `static/` | REST · WS, LISTEN 사건 전달, 화면 파일 제공(`/customer/` · `/admin/`) | **ROS를 부르지 않음.** DB에 쓰고 노드의 `wake_*`만 부름 |
| ROS 노드(ros) | `SB/ros/bridge_node.py` `BridgeNode` | 서버 6개, 구독 · 발행, 넘기기 · 명령 보내기 · 작업 모드 보내기 시작 | 로봇에 직접 명령(로봇 명령은 모두 fleet, IR-56) |
| 넘기기 | `SB/ros/dispatcher.py` `Dispatcher` | `trip_dispatch` 맨 앞 한 건을 `SubmitTrip`으로 central에 | 여러 건 동시 전송 |
| 관리 명령 보내기 | `SB/ros/command_sender.py` `CommandSender` | `admin_action` `SENT` 줄을 fleet · 비상정지 노드로 | 최종 결과 판정(fleet 몫, IR-60) |
| 작업 모드 보내기 | `SB/ros/run_mode_sender.py` `RunModeSender` | DB `run_state`를 central `SetRunMode`로 맞춤 | — |
| DB 쥐개 | `SB/core/db.py` `DbHolder` | 모드별 DB 묶음(브리지 풀 · 웹 풀), 전환 ④에서 바꿔 끼움. 요청마다 한 번 읽어 끝까지 씀(P7) | — |
| 시험 도구 | `SB/tools/` | `setup_db` · `check_db` · `order` · `ws_watch` · `submit_trip` · `board_trips_stub` · `fake_fleet` · `abort_trip` · `clone_test_db` · `prepare_test_orders` | — |
| 컨테이너 | `docker/bridge/` | 컨테이너로 띄우기([README](../../docker/bridge/README.md)) | — |

담당: 주문 코어 · 브리지는 사용자 담당으로 보이나 이 문서의 출처로는 확인하지 않음(확인 필요). 브리지가 부르는 fleet 쪽 서버는 박정욱 님 PR 리뷰.

## 3. 진입점

- 실행: README의 표(`pc/service_bridge/README.md` "실행 · 시험"). `ros2 run`이 아니라 가상환경 `python -m`. 필수 매개변수 `-p mode:=NORMAL|TEST`(기본값 없음, 없으면 켜지지 않음), 선택 `-p estop_url:=…`, `-p comm_log:=false`. 환경 변수 `IPONIC_DB_DSN`(필수) · `IPONIC_DB_DSN_TEST`(시험 모드 DB, 없으면 전환 409) · `IPONIC_WEB_HOST` · `IPONIC_WEB_PORT`(기본 8000) · `IPONIC_BRIDGE_LOG_DIR`.
- HTTP(본문 · 거절 코드 원본은 명세 3.1): 주문 `POST /api/orders` · `GET /api/snapshot`, 관리 명령 `POST /api/admin/commands/{command}` · `GET /api/admin/commands/{request_id}`, 작업 모드 `POST /api/admin/run_mode`, 운영 모드 `POST /api/admin/system_mode` · `/cancel`, 시험 `POST /api/admin/test/force` · `/charge_end`, 마감 `/api/admin/close…`, 재고 `/api/admin/stock/…`. 쓰기 요청은 모두 `Idempotency-Key`(UUID).
- WS: `/ws/customer?account=` · `/ws/admin`. 연결마다 첫 메시지는 스냅숏(+ 고객 안내).
- ROS 서버 6개(DB 첫 연결 뒤에야 열림, `BridgeNode._probe_db`): `hello` · `report_trip` · `report_command` · `report_event` · `list_open_trips`(fleet, epoch 확인) · `list_board_trips`(central, epoch 보지 않음). 키 이름은 contract.
- ROS 클라이언트: central `submit_trip` · `set_run_mode`, fleet 관리 명령(`/fleet/force_partial` 등, `COMMANDS`의 srv), 비상정지 노드 `/safety/release`.
- 발행: `system_mode`(LATCHED, 켤 때와 전환 ⑥에서만). 구독: `central_state`(1초 확인 타이머와 한 그룹), `robots`, `estop`.
- 타이머: DB 확인 0.5초(연결 전), central 확인 1초, 넘기기 1초 + 가드 조건, 명령 보내기 1초(DB 읽기) + 0.1초(시간 초과 확인), 모드 전환 1초.
- DB 트리거: `ws_event` INSERT → `pg_notify('ifp_events', {seq, t, id…})`(`fn_ws_event_notify`). 상태 줄(`trip` · `orders` · `alert`)의 트리거가 `ws_event`를 넣는다.
- contract에는 있으나 브리지 서버 6개에 없는 키(`check_stock` 등)를 "있는 기능"으로 쓰지 말 것. 있는지는 contract와 `bridge_node.py`를 대조.

## 4. 흐름별 호출 경로

- **접수**: 화면 → `POST /api/orders` → `app.py` `post_order`(시험 모드 503 `MAINTENANCE` → 정지 중 503 `SERVICE_PAUSED` 순) → `core/intake.py` `place_order`(한 트랜잭션: `orders` · `order_item` · `trip` · `trip_item` · `trip_dispatch` · 이력, 재고 부족이면 전부 되돌림) → 202 → `wake_dispatch()`. 같은 키 다른 본문 409 `IDEMPOTENCY_CONFLICT`, 잠금 대기 503 `BUSY`(고객 화면은 같은 키 · 같은 본문으로 다시 보냄, `customer/app.js` `send`).
- **넘기기**: `Dispatcher._tick` → `_send_head`: central이 `RUNNING`이고 3초 안에 받은 값이 아니면(`CentralWatch.can_dispatch`) 보내지도 세지도 않음 → `dispatch.head_item`(확정 답 없는 가장 이른 줄 하나, 같은 주문 일반 건이 남은 RL 건 `v_rl_trip_held` 제외) → `SubmitTrip`. 답: 접수 · 거절(확정) → `record_ack`(+ `DISPATCH_STALLED` 닫음), `NOT_READY` → `record_not_ready`(세지 않음, 1초±20% 뒤), 2초 무응답 · 서비스 없음 → `record_failure`(1~4번째 1초±20%, 5번째부터 30초 쉼 + `DISPATCH_STALLED` 알림, 포기 없음). 맨 앞이 막히면 뒤 줄도 기다린다.
- **보고**: fleet `ReportTrip` → `BridgeNode._on_report`(마감 = 받은 시각 + 2.5초) → `core/reports.py` `apply_report` → `run_tx_guarded`(교착 · 잠금 초과 · 직렬화 실패는 마감 전 한 번 다시) → `_apply`: ① 세대 막기(`bridge_session` FOR SHARE, epoch 다름 · 세션 없음 → `LATE_REPORT`/`STALE_EPOCH`) ② 모르는 건 → `LATE_REPORT`/`NOT_FOUND` ③ 7001 공유 → `orders` → `trip` 잠금 ④ `(epoch, n)` ≤ 저장값 → `DUPLICATE` ⑤ 값 검사 실패 → `LATE_REPORT`(reason `INVALID_REPORT`) ⑥ 전이 `rejection` 실패 → `LATE_REPORT`(reason `NOT_ALLOWED`, 끝난 건의 수량 변경도 `NOT_ALLOWED`) ⑦ 반영(이력 · 주문 요약 `recompute_order_summary` · 출고면 `ship_stock`). 커밋 뒤 응답(IR-12). `LATE_REPORT` 알림 `event_id = LATE:<trip>:<epoch>:<n>`.
- **끝 보고와 central**: fleet은 끝 상태 · HELD 보고가 브리지에서 `accepted=true`를 받은 뒤에야 central `ReportOrder`를 보냄(`pc/fleet_manager/fleet_manager/report_queue.py` 머리 설명, F-10 · SB-02).
- **관리 명령**: `POST /api/admin/commands/{command}` → `core/admin_commands.py` `place_command`(같은 키 → 처음 답, 다른 본문 409; `admin_action` `SENT` 커밋 = 202) → `wake_commands()` → `CommandSender`: 같은 `request_id`로 응답 2초, 1초±20% 간격, 최대 5번, 접수 뒤 15초(`SEND_WINDOW_SEC`) 안에서만, 동시 4건 → 접수 답 `record_reply`(접수는 `result`만, 거절은 끝 상태까지) / 5번 무응답 → `record_unconfirmed`(`UNCONFIRMED` + `COMMAND_UNCONFIRMED`) / 창 안에 한 번도 못 보냄 → `record_not_sent`(`REJECTED`, 알림 없음). 최종 결과는 fleet `ReportCommand` → `core/commands.py` `apply_command`(끝 상태는 한 번만, IR-62; 다른 끝 상태가 오면 `LATE_COMMAND_RESULT`). `estop_release`는 `ReportCommand` 없이 노드의 답이 곧 최종(`final_on_reply`).
- **사건 전달**: 상태 줄 변경 → 트리거가 같은 트랜잭션에서 `ws_event` INSERT → NOTIFY `ifp_events` → `web/listener.py` `run_listener` → `app.py` `on_seq` → `events.read_event` → `events.route`(고객은 자기 계정의 `order_changed`, `trip_changed` · `command_result` · `alert_*`는 관리자만) → `Hub.deliver` → 연결마다 큐(100 넘으면 그 연결만 1013으로 닫음). LISTEN이 끊기면 1 → 2 → 5초로 다시 붙고, 다시 붙으면 모든 연결에 스냅숏을 다시 보냄(`resend_snapshots`). `since_seq` 재전송은 **미구현**(`hub.py` `_pump`의 `TODO(IR-51)`).
- **Hello**: `core/hello.py` `apply_hello`: 같은 `boot_id` → 같은 epoch(다시 보낸 Hello), 다른 `boot_id` → epoch+1 + `_hold_active`(배정됨 → 접수됨, 로봇 없는 담기 일시 중지 그대로, 담는 중 · 로봇 있는 일시 중지 · 운반 중 → HELD, 번호 `(새 epoch, 0)`, 이력 사유 `FLEET_RESTART`) + 옛 세대 보류 건마다 `trip_changed`. 그 뒤 fleet이 `list_open_trips(epoch)`로 열린 건을 받음(epoch 다르면 `INVALID_REQUEST`).
- **central 재시작**: `/central/state`의 `boot_id`가 바뀜 → `central_watch.record_central_restart`(확정 답 없는 줄의 시도 수 · 쉼을 풀고 `DISPATCH_STALLED` 닫음, `CENTRAL_RESTART` 안내 알림) → `Dispatcher.forget_backoff`. central은 `list_board_trips`로 주문판을 다시 세우고 `RUNNING`이 된 뒤에야 넘기기 재개. 이미 받은 건이면 central이 접수로 답해 두 번 실리지 않음(SB-06 메모).
- **브리지 재시작**: `_probe_db`가 `bridge_session`을 읽어 로그만 남김(epoch · HELD 건드리지 않음) → 서버 열기 → 넘기기는 남은 줄부터 → 명령 보내기는 창 안 `SENT`를 같은 `request_id`로 이어 보내고 창이 지난 줄은 `UNCONFIRMED`(`DETAIL_RESTART`). 진행 중이던 모드 전환은 메모리라 사라지고 켤 때 모드로.
- **비상정지(브리지 쪽만)**: 누름은 관리자 화면이 `estop_url`로 비상정지 노드를 직접 부름(브리지 거치지 않음). 노드의 `/safety/estop`은 로봇 · fleet · 브리지가 함께 구독하고, 브리지는 `_on_estop_msg`에서 메모리(`EStopState`)를 먼저 바꾼 뒤 작업 모드 보내기를 깨워 DB에 `PAUSE` · `ESTOP` 기록(`core/estop.py` `record_estop`). 해제는 관리 명령 `estop_release` → `/safety/release`. 업무 쪽 흐름은 주문-운영 개요.
- **모드 전환**의 브리지 쪽 단계(세대 올림 `_pause_and_bump` 포함)는 [시험 모드 개요](시험_모드_개요_AI.md).

## 5. 상태와 불변식

| 상태 | 위치 | 재시작 때 |
|---|---|---|
| 주문 · 운반 건 · 이력 · 재고 · 알림 | DB | 남음 |
| 보낼 목록 | DB `trip_dispatch`(`attempts` · `next_attempt_at` · `unknown_since` · `last_result` · `central_acked_at`) | 남음, 이어 보냄 |
| 관리 명령 | DB `admin_action`(`request_id` UNIQUE, `result` · `final_result`) | 남음, 창 기준으로 이어 보내거나 결과 모름 |
| 세대 | DB `bridge_session`(node `fleet`, `epoch` · `boot_id`) | 남음(브리지 재시작은 올리지 않음) |
| 화면 사건 | DB `ws_event`(`seq`) | 남음, 단 재전송 경로 없음 |
| 작업 모드 | DB `run_state`(줄 없으면 `PAUSE`) | 남음 |
| 운영 모드 · 전환 진행 | 브리지 메모리(`DbHolder`, `ModeSwitcher`) | 켤 때 `-p mode:=`로 |
| central 보기 · 비상정지 값 · 로봇 목록 | 브리지 메모리(`CentralWatch`, `EStopState`) | 다시 받음(비상정지 값을 모르면 [작업 시작] · 해제 거절) |
| 넘기기 대기 시각(`_due`) · 명령 시도 수 | 메모리 | 사라짐 |

불변식:
1. 쓰기는 모두 DB 트랜잭션 하나로 끝나고, ROS 응답 · HTTP 202는 커밋 뒤에만 나간다(IR-12).
2. `ReportTrip` · `ReportCommand` · `ReportEvent`의 `accepted=false`는 DB 오류뿐이다. 반영 · 중복 · 늦음은 모두 `accepted=true`(fleet이 다시 보내지 않게, IR-24). 그래서 **`accepted=true`만으로 DB가 바뀌었다고 볼 수 없다**: `reason`이 `APPLIED`인지 `DUPLICATE` · `LATE_REPORT`인지 본다(같은 번호의 보고는 다시 반영하지 않고 `DUPLICATE`, `core/reports.py` 번호 비교). 요청(`Idempotency-Key` · `request_id`)은 같은 키면 같은 결과를 돌려준다.
3. 보고 판정 순서는 세대 막기 → 번호 비교 → 값 검사 → 전이 검사(SB-01). 세대 검사가 모르는 건(`NOT_FOUND`)보다도 앞.
4. 원장에 쓸 수 있는 트랜잭션의 잠금 순서: `bridge_session`(보고 공유 · Hello 배타) → 자문 잠금 7001(공유) → `orders` → `trip`(`trip_id` 순) → 원장 · 상품 자문 잠금 `(7003, product_id)`(SB-05). 7002는 주문 번호.
5. 넘기기는 맨 앞 한 건만, 접수 순서대로, central `RUNNING` · 3초 안 신선할 때만. `NOT_READY`와 central 비실행은 실패로 세지 않는다.
6. 같은 `Idempotency-Key`(주문 `orders.idem_key`, 명령 `admin_action.request_id`, 재고 `stock_ledger.request_id`)는 같은 결과, 다른 본문은 409. 알림은 `event_id` UNIQUE.
7. 관리 명령의 최종 결과는 한 번만 정해진다(IR-62). `UNCONFIRMED` 뒤 끝 상태는 한 번 덮어쓸 수 있다.
8. 웹은 ROS를 부르지 않고, 노드 콜백은 다른 서비스를 부르거나 기다리지 않는다(IR-31).
9. 요청 하나는 한 DB 묶음만 쓴다(요청 시작 때 `db.current()` 한 번, P7).

## 6. 결정 번호와 상태

원본: [서비스 브리지 기술 조사](../설계/서비스_브리지_기술_조사.md) 7장. "제안"은 코드에 넣기 전에 사용자에게 확정을 묻는다.

| 번호 | 한 줄 | 상태 |
|---|---|---|
| SB-01 | `LATE_REPORT` 정의 + 세대 막기(`STALE_EPOCH`), 판정 순서 | 확정(11-24), 12-10 변경 |
| SB-02 | 끝 보고 `accepted=true` 뒤 `ReportOrder` | **제안** |
| SB-03 | 허용 전이 표(`transitions.rejection`) | 확정, 12-05 · 12-08 · 12-09 변경 |
| SB-04 | `trip_dispatch` outbox | 확정(11-25) |
| SB-05 | 잠금 순서, `bridge_session` 맨 앞(12-10), 7003 해석(12-09) | 확정 |
| SB-06 | central 응답 기억 · 재시작 | 표는 "확정(11-24)"이지만 **11-28 정정 제안(메모)대로 구현됨**: 재시작 때 목록으로 주문판 재건, `CENTRAL_RESTART`는 안내만. 표만 읽으면 반대로 안다 |
| SB-11 | `DUPLICATE`에 처음 결과 싣기 | 미룸 |
| SB-12 | 결과 모름 처리(간격 · 알림 · "확인 중") | 미룸. `REST_SEC = 30.0`에 `TODO(SB-12)` |
| SB-13 | central 주문판 복구 목록 | 표는 미룸, **메모: 제안 구현됨**(`list_board_trips`), SB-06 정정과 함께 결정 |
| SB-14 | 사용자 취소 잠금 | 미룸(사용자 취소 기능 없음) |
| SB-15 · 16 · 18 | 큐 깊이 · `SystemMode` boot_id · 재시도 예산 | 미룸 |
| SB-17 | 관리 명령 `request_id` 캐시: fleet `RequestCache`(256건 · 600초) + DB UNIQUE + 보내기 창 15초 | 결정(12-02) |

관련 IR(원본 [통신 규칙](../설계/통신_규칙.md)): IR-01(contract가 이름 원본), IR-12(커밋 뒤 응답), IR-24(번호 · 세대), IR-31(콜백에서 호출 금지), IR-40 · 41(시간 한도 표 · ±20% · 동시 한도, **값은 임시**), IR-50 · 51(웹 멱등 · WS 사건), IR-56(로봇 명령은 fleet만), IR-60 · 62(관리 명령 두 단계 · 결과 모름), IR-71(재시작).

재시도 수치(모두 **임시 값**, IR-40 "통합 시험 뒤 확정", 코드 상수와 대조):

| 구간 | 값 | 코드 |
|---|---|---|
| 브리지 → central `SubmitTrip` | 응답 2초, 1~4번째 실패 1초±20%, 5번째부터 30초 쉼 + `DISPATCH_STALLED`, 포기 없음 | `ros/dispatcher.py` `REPLY_TIMEOUT_SEC`, `core/dispatch.py` `FAST_TRIES` · `RETRY_SEC` · `JITTER` · `REST_SEC` |
| 브리지 → fleet · 비상정지 노드 관리 명령 | 응답 2초, 1초±20%, 5번, 접수 뒤 15초, 동시 4 | `ros/command_sender.py` `REPLY_TIMEOUT_SEC` · `MAX_TRIES` · `MAX_IN_FLIGHT`, `core/admin_commands.py` `SEND_WINDOW_SEC` |
| 브리지 → central `SetRunMode` | 응답 2초, 1초 간격 5번, 이후 10초 간격 | `ros/run_mode_sender.py` (README "작업 모드") |
| fleet → 브리지 `Report*` · `Hello` · `ListOpenTrips` | 응답 3초, 1 → 2 → 4 → 8 → 10초(±20%), 포기 없음 | fleet `report_queue.py` |
| 브리지 서버 요청 마감 | 받은 시각 + 2.5초(fleet 호출 한도 3초 안쪽) | `bridge_node.py` `REQUEST_BUDGET_SEC` |
| central 신선함 | 3초(`TODO(Q-09)`) | `core/central_watch.py` `STALE_SEC` |
| LISTEN 다시 붙기 | 1 → 2 → 5초 | `web/listener.py` `BACKOFF` |
| WS 연결별 큐 | 100 | `web/hub.py` `QUEUE_SIZE` |

### 6.1 통신 규칙 (IR): 묶음 · 만든 사유 · 참고 사례 · 한계

원본: [통신 규칙](../설계/통신_규칙.md) **v1.19 (2026-12-23)**. 원본 표는 옮기지 않는다. 판정 · 값은 원본과 코드를 본다. 사람용 덱 14 ~ 19장이 이 절의 그림판이다(14 방식 · 15 QoS · 16 시험 · 17 사례 · 18 원칙 · 19 한계, 사람용에는 IR 번호를 쓰지 않음).

묶음 ↔ IR (원본 "요약" 11줄을 묶은 것. **주요 IR만 묶음**, IR-51 · 52 · 56 등 나머지는 원본):

| 묶음 | IR | 요약 줄 | 브리지 코드에서 보이는 곳 |
|---|---|---|---|
| 원본은 한 곳 | IR-01 ~ 05, IR-55 · 57, IR-73(모드 원본 = 브리지) | 1 | `contract.name` · `contract.qos`, `/system/mode` 발행 |
| 메시지 종류마다 정해진 방식 | IR-10 ~ 12, IR-33 · 34 | 2 | `Report*` 서버, DB 커밋 뒤 응답 |
| 번호로 한 번만 반영 | IR-20 ~ 25, IR-50 | 3 · 4 | `Idempotency-Key`, `request_id`, `core/reports.py` 판정 순서 |
| 기다리지 않고, 시간 한도 | IR-30 ~ 32, IR-40 ~ 42 | 5 · 6 | `call_async` + 콜백 그룹, `dispatcher.py` · `command_sender.py` 상수 |
| 관리 명령은 두 단계, 모르면 모른다 | IR-60 ~ 63 (관리 명령만. 업무 명령 · 운반 건 전달은 해당 없음) | 7 | `admin_commands.py`, `UNCONFIRMED` |
| 다시 켜질 수 있다고 가정 | IR-70 ~ 73 | 8 | `hello.py`, `list_board_trips` · `list_open_trips` |
| 실행 환경 | IR-80 ~ 83 (도메인 6 + 디스커버리 서버, 목록은 `tools/net/net_ds.sh` 한 곳, 서버 먼저 · 늘 켬) | 9 | 브리지 코드 밖(실행 설정) |
| 바꾸는 절차 | IR-90 ~ 93 | 10 · 11 | contract · 명세 · 규칙 같은 커밋, `TODO(Q-nn)` |

방식 · QoS (원본 [통신 규칙](../설계/통신_규칙.md) 2장 IR-10 ~ 12 · 4장 IR-33 · 34. 표는 옮기지 않음):

- IR-10: 메시지는 **종류를 먼저 고르고** 그 종류의 방식 · QoS를 쓴다(토픽마다 따로 정하지 않음). 종류 8줄: 한 번 보내는 요청 → 서비스 + 곧바로 접수 응답 / 결과 · 진행 · 알림 → `Report*` 서비스(같은 번호로 다시, 포기 없음) / 오래 걸리는 작업 → 액션 / 지금 값 → LATCHED 토픽 / 주기 상태 → STATE / 기록용 사건 → EVENT(WARN 이상은 `ReportEvent`로도) / 관제 신호 → HEARTBEAT(0.5초 주기, 1.5초 끊기면 로봇 멈춤) / 영상 → ROS 2 밖(GStreamer, UDP).
- 프로필 원본: `interfaces/fleet_interfaces/contract.yaml` `qos_profiles`. STATE best_effort · volatile · 5, LATCHED reliable · transient_local · 1, EVENT reliable · volatile · 50, HEARTBEAT reliable · volatile · 1. 서비스 · 액션 줄에는 QoS를 적지 않는다(기본값).
- 사람용 14장 예(contract 이름): `/fleet/fault_resolved`(요청, 관리자 [장애 처리 완료], `admin_commands.py`), `/bridge/report_trip`(보고), `/{pode}/move_to`(액션), `/central/state`(LATCHED, 바뀔 때 + 1초마다), `/{pode}/state`(STATE), `/central/events`(EVENT), `/fleet/heartbeat`(HEARTBEAT). 쓰지 말 것: `/fleet/set_lock`은 fleet 서버만 있고 화면 · 브리지 길이 없음(명세 3.3), `/system/mode`는 LATCHED지만 주기 발행이 없음(켤 때와 모드 전환 때만, `bridge_node.py`).
- 사유([QoS 안내](../설계/ROS2_QoS_통신_안내.md) 1부 항목 번호): 놓치면 안 되는 보고는 서비스(1, IR-11 · 12), 주기 상태와 진행을 나눔 · 최신 값만 뜻이 있어 best_effort · 1.5초 끊김 감시(2, IR-34), 서비스 QoS는 바꾸지 않음 · transient_local이면 재시작한 서버가 지난 요청을 다시 실행할 수 있음(3), 콜백 안 `call()` 금지(4), callback group 나눔(5), QoS가 안 맞으면 연결 안 됨(6, IR-33), 메시지 64 KB 이하(7), 작업 지시는 액션 · 토픽이면 받았는지 · 어디까지 갔는지 모르고 다시 보내면 두 번 함(8), 느린 구독자(9), Wi-Fi 양 줄이기 · 도메인 · 서버(10). 늦게 켜진 노드도 받아야 하는 지금 값은 LATCHED(2부 체크리스트 · 3부). RELIABLE만으로 못 막는 손실(연결 전 · 큐 넘침 · 받는 쪽 꺼짐 · 보내는 쪽 재시작 · QoS 불일치 · 콜백 막힘)은 3부 A. **EVENT depth 50 · HEARTBEAT depth 1의 값 사유는 원본에 없음.**
- 한계: 관제 신호의 "1.5초 끊기면 로봇 멈춤"(IR-10 표)은 규칙 문구이고 지금 코드와 다르다: 담는 팔(`fleet_link.py`)은 30초 끊기면 상태에 알리고 작업 계속, 출고 팔(`phony/swap_node.py`)은 1.5초 끊김을 로그로만, Pode 쪽 구독은 저장소에서 확인 못 함. 서비스는 기본 QoS 그대로(바꾸지 않음). 영상은 ROS 2 밖이라 이 규칙 밖. QoS가 안 맞으면 오류 없이(경고 로그 한 줄) 연결이 안 되거나(best_effort 발행 + reliable 구독), transient_local을 volatile로 받으면 연결은 되지만 마지막 값을 못 받는다(IR-33, QoS 안내 1부 6 · 3부 B). 확인은 `ros2 topic info -v <토픽>`(QoS 안내 1부 6). TRANSIENT_LOCAL도 보내는 쪽 메모리라 보내는 쪽이 재시작하면 사라짐(3부 A) → 켜질 때 확인 서비스(IR-70).

만든 사유(원본 "근거" 칸): "결정 #n"은 검토 기록(커밋 `869c359`의 `docs/통신_규칙_인터페이스_검토.md` 3장, 지금 트리에는 없음 → `git show 869c359:docs/통신_규칙_인터페이스_검토.md`). 시험 근거:

| 시험 | 결과 (원문) | 생긴 규칙 |
|---|---|---|
| 사전 시험 L-01 | 켜자마자 일반 토픽으로 한 번 보내면 같은 PC에서 **50번 중 50번 못 받음**, 준비 확인 · 서비스는 50번 모두 받음(검토 기록 TR-01 · 7장 시험표). 주의: [QoS 안내](../설계/ROS2_QoS_통신_안내.md) 1부 1은 "첫 메시지를 받은 경우가 절반 정도"로 적어 원본끼리 다름. Wi-Fi(2단계)에서는 곧바로 보내기가 성공했고 이유는 확인 못 함(검토 기록 9장) | IR-11 · IR-12 |
| 브리지 시험 IT-01 | 블로킹 `call()`은 교착, 비동기 + 콜백 그룹이면 타이머가 멈추지 않음 | IR-30 · IR-31 |
| 실물 시험 2026-11-23 | 서버 없음: 늦게 합류한 Pode 격리, 먼저 뜬 Pode 38 ~ 55초 멈춤 / 서버 있음: 주문 4건 출고 | IR-81 |
| 서버 두 대 한 PC 시험 2026-11-24 ([디스커버리 서버 안내](../설계/디스커버리_서버_안내.md) 8절) | C4 목록 순서 다름 0/11, C6 공통 서버 없음 0/11, C10 두 서버 다 꺼도 기존 통신 유지, C11 다 꺼진 뒤 새 노드 0/11 | IR-82 · IR-83 |

참고 사례(원본 문서에 적힌 URL만):

| 사례 | 원본에 적힌 요지 | 출처 | 이어진 규칙 |
|---|---|---|---|
| VDA 5050 | MQTT QoS 0 위에서 신뢰성은 ID와 중복 확인. QoS 0 ≠ ROS BEST_EFFORT(MQTT는 TCP 위라 연결이 살아 있는 동안은 재전송됨) | https://github.com/VDA5050/VDA5050/blob/main/VDA5050_EN.md, 프로젝트 문서 https://iphonic.atlassian.net/wiki/x/AwBe ([QoS 안내](../설계/ROS2_QoS_통신_안내.md) 3부 A) | IR-11 · 12 · 20 |
| Stripe | 500 · 네트워크 오류는 결과 모름 → 같은 키로만 다시, 409는 같은 키 처리 중 | https://docs.stripe.com/error-low-level, https://docs.stripe.com/api/idempotent_requests ([기술 조사](../설계/서비스_브리지_기술_조사.md) 4.3) | IR-50, IR-20 |
| gRPC | DEADLINE_EXCEEDED는 성공했어도 날 수 있는 결과 모름 | https://grpc.github.io/grpc/core/md_doc_statuscodes.html, https://grpc.io/docs/guides/retry/ (4.3) | IR-62 |
| Kubernetes | Pod `Unknown` 단계 = 결과 모름을 따로 둠 | https://kubernetes.io/docs/concepts/workloads/pods/pod-lifecycle/ (4.3) | IR-62, 화면 "결과 모름" |
| AWS Builders' Library | 재시도는 스택 한 곳, 지수 간격 + 지터 + 양 제한, 멱등 키면 검증 오류 빼고 재시도 가능 | https://aws.amazon.com/builders-library/timeouts-retries-and-backoff-with-jitter/, https://aws.amazon.com/builders-library/making-retries-safe-with-idempotent-APIs/ (4.3) | IR-40 · 41 |
| Google SRE | 요청당 재시도 상한 + 프로세스 재시도 예산, 한 층에서만 | https://sre.google/sre-book/addressing-cascading-failures/ (4.3) | IR-41 (재시도 예산 SB-18은 미룸) |
| transactional outbox | 업무 변경과 보낼 메시지를 같은 트랜잭션에 → 최소 한 번 전달, 받는 쪽이 번호로 중복 거름 | https://microservices.io/patterns/data/transactional-outbox.html, https://debezium.io/documentation/reference/stable/transformations/outbox-event-router.html (4.4) | SB-04 `trip_dispatch` |
| 느린 구독자 · rosbridge | 느린 구독자 하나가 보내는 쪽을 멈춤(p95 최대 15초 → 분리 뒤 1.55 ms), rosbridge 부하 때 한 클라이언트가 95.8 ~ 99.8% 못 받음. 팀이 다시 재지 않음 | https://arxiv.org/abs/2608.15380, https://github.com/RobotWebTools/rosbridge_suite/issues/1243 (QoS 안내 1부 9 · "실제 측정 사례") | 원본에 이어 적은 규칙 없음(IR-31의 근거는 IT-01). 비슷한 문제를 다루는 코드: WS 연결별 큐 100(넘으면 그 연결만 닫음, 검토 결정 #32 "넘치면 연결을 닫고 다시 받음") |

한계(원본 · 코드에서 확인되는 것만):

- **IR-40 값은 임시**(표 머리 "통합 시험 뒤 확정"). 12-27 현재 확정 기록 없음(9절).
- **IR-51 `since_seq` 다시 받기는 미구현**: `web/hub.py`의 `TODO(IR-51)`, 다시 붙으면 스냅숏만(7절 함정).
- 전달은 최소 한 번(outbox · 재시도)이고, 한 번만 반영은 받는 쪽 기억에 기댄다: 로봇 32건 · 60초(IR-21), fleet `RequestCache` 256건 · 600초(SB-17, `pc/fleet_manager/fleet_manager/admin.py` 메모리 `OrderedDict`, 매개변수 `admin_cache_size` · `admin_cache_s` → fleet이 다시 켜지면 잊음), DB UNIQUE.
- 관리 명령의 결과 모름은 두 경우다. ① 로봇 무응답(fleet → 로봇): fleet이 늦은 응답 · `/fleet/robots` 관측으로 끝 상태를 한 번 정하고, 로봇에 처음 요청한 때부터 30초 안에 못 정하면 TIMEOUT 확정 + 알림(IR-62, IR-40 표). ② fleet 무응답(브리지 → fleet, 15초 창): 브리지에는 30초 확정이 없고, 늦은 `ReportCommand`가 와야 바뀐다. 브리지는 `UNCONFIRMED`를 늦은 결과로 덮어쓴다(`core/admin_commands.py`의 `cur_final is None or cur_final == "UNCONFIRMED"` 분기). 비상정지 해제는 `UNCONFIRMED`가 끝 상태. 어느 경우든 새 명령을 자동으로 만들지는 않는다. 사람이 확인하고 필요하면 새 `request_id`로(IR-40 비상정지 해제 줄). `SubmitTrip` · `Report*`는 답이 없어도 계속 다시 보낸다.
- 실물 망은 도메인 6 + 디스커버리 서버에 기댄다. 서버가 모두 꺼진 뒤 뜬 노드는 상대를 못 찾음(IR-83, C11). 서로 다른 PC · Wi-Fi · 서버 두 대의 실물 망 시험은 아직(디스커버리 안내 8절 "아직 확인하지 않은 것").
- 지킬 수 없으면 설계 검토 사항에 올려 결정받고 예외로 적는다(IR-93). 예: IR-61의 `force_partial` 예외(Q-26). (IR-20의 `StandBox` `request_id` 형식은 IR-93 절차 예가 아니라 IR-20 본문에 적은 예외, RL 계획 2 판단 7, v1.19.)
- 적용 밖: 화면 디자인 · DB 스키마 · 영상 전송(원본 머리). 화면 로그인 · 인증은 규칙에 항목이 없다(화면 ↔ 웹은 IR-50번대만. 정보 노출은 IR-52가 다룸).
- 문서 안 차이: 기술 조사 4.3 표는 "5번 모두 응답 없음 = 결과 모름 (IR-40과 다름, 팀 확인)"으로 적혀 있다. 코드는 `SubmitTrip`은 30초 쉼 + 계속, 관리 명령은 `UNCONFIRMED`(6절 재시도 표).

## 7. 흔한 함정

- `ifp_test`는 **운영 DB**다(이름 정리는 8회차 예정). 시험 모드 DB는 `ifp_mode_test`.
- `setup_db`는 `IPONIC_DB_DSN`의 DB 이름이 `_test`로 끝나면 **지우고 다시 만든다**(`tools/setup_db.py` `require_test_db` → `DROP DATABASE … WITH (FORCE)`). 운영 DB `ifp_test`도 통과한다. `IPONIC_DB_DSN=service=ifp_test`로 `setup_db`를 돌리지 말 것. README의 손 시험 절차(개발자 강제 종료 · 마감)가 이 조합을 쓰므로 운영 DB가 있는 PC에서 그대로 따라 하지 말 것. 브리지 pytest는 `IFP_PG_DSN`(관리용 접속)으로 임시 DB `sb_tmpl` · `t_xxxxxxxx`를 만들고 지우며 `ifp_test`는 건드리지 않는다(`test/conftest.py`).
- "브리지가 로봇을 조종한다" → 틀림. 로봇 명령은 모두 fleet(IR-56). 브리지는 central에 운반 건을, fleet에 관리 명령을 보낸다.
- "웹이 ROS 서비스를 부른다" → 틀림. 웹은 DB에 쓰고 `wake_*`만 부른다. 보내는 일은 노드의 송신기가 DB를 읽어 한다.
- "WS는 끊긴 동안의 사건을 `since_seq`로 다시 보낸다"(IR-51 문장) → 코드는 미구현. 다시 붙으면 스냅숏만.
- 관리자 화면의 "보내는 중…"은 202 전(`sending`)과 202 뒤 결과 대기(`waiting`)에 같은 글자다(`words.js` `COMMAND_TEXT`, `admin/state.js`). 5초 넘으면 `slow` 문구. "로봇 관제가 받음 · 결과 기다림"이 fleet 접수 답.
- "202면 처리됐다" → 202는 `SENT` 커밋. 최종 결과는 `GET /api/admin/commands/{id}` 또는 WS `command_result`.
- "`LATE_REPORT`는 번호가 작은 보고" → 같거나 작은 번호는 `DUPLICATE`(조용히). `LATE_REPORT`는 다른 세대 · 모르는 건 · 잘못된 값 · 허용 안 되는 전이.
- "세대는 fleet 재시작 때만 오른다" → 운영 모드 전환 ④(`mode_switch.py` `_pause_and_bump`)에서도 오른다. 브리지 재시작은 올리지 않는다.
- "central 재시작이면 미확정 건을 다시 보내지 않는다"(SB-06 표 문장) → 메모대로 다시 보낸다. central README의 옛 `NOT_READY` 재전송 문장도 낡았을 수 있으니 코드 기준.
- fleet 메시지의 `order_id` 칸 값은 `trip_id`다(주문판 `Order.order_id`).
- `board_trips_stub` · `fake_fleet`을 진짜 브리지 · fleet과 같은 ROS 도메인에 띄우지 말 것. 대역의 `ReportTrip`에는 세대 막기가 없다.
- `?account=`는 로그인이 아니다. DEV · ADMIN 검사는 실수 방지 수준.
- 실행은 `ros2 run`이 아니라 가상환경 `python -m`(psycopg를 못 찾음).
- CI pytest는 ROS 없이 돈다. `core/`에 rclpy import를 넣으면 로컬(ROS source)에서는 통과하고 CI에서 깨진다.
- "서비스"(ROS 서비스)와 [서비스 정지](작업 모드)는 다른 말이다.

## 8. 시험 명령

명령 원본은 [README](../../pc/service_bridge/README.md). 여기서는 무엇을 지우거나 쓰는지만 표시.

| 명령 | 필요한 것 | 지우거나 쓰는 DB | 보는 범위 · 못 보는 것 |
|---|---|---|---|
| `~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q` | `IFP_PG_DSN`(예 `service=ifp_test_admin`), PostgreSQL. ROS 노드 시험(`test_bridge_node.py` 등)은 ROS 환경 | 임시 DB `sb_tmpl` · `t_*` 만들고 지움 | core · 웹 · 노드 단위. 실물 central · fleet 없음 |
| `python -m service_bridge.tools.setup_db` | `IPONIC_DB_DSN` | **그 DB를 지우고 다시 만듦**(`_test`로 끝날 때만, 운영 `ifp_test` 포함) | — |
| `python -m service_bridge.tools.check_db` | `IPONIC_DB_DSN` | 읽기만 | DB 접속만 |
| `python -m service_bridge.tools.order …` · `ws_watch …` | 켜진 브리지 | 브리지가 연결한 DB에 주문을 씀 | 웹 · WS 한 바퀴 |
| `python -m service_bridge.tools.fake_fleet` | 브리지 · central | 브리지 경유로 연결 DB의 상태를 바꿈 | fleet 대역, 실제 로봇 없음 |
| `python -m service_bridge.tools.board_trips_stub …` | central | 없음(DB 없는 대역) | central · fleet의 목록 · 재시도 시험(`--list-*` · `--central-stuck` 옵션) |
| `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` | `/snap/bin/chromium` | 없음 | 화면 순수 함수 |
| `docker/bridge/test_bridge_docker.sh` | Docker | [docker/bridge/README.md](../../docker/bridge/README.md) 확인 | 컨테이너 기동 |
| `tools/net/test_central_restart.sh` | ROS · 도메인 91~94 | 스크립트 확인(이 문서에서 읽지 않음) | central · 브리지 재시작 |

## 9. 확인 못 한 것

- 실행해 확인한 것은 없다(코드 · 문서 읽기만).
- `docker/bridge/test_bridge_docker.sh` · `tools/net/test_central_restart.sh`가 어느 DB를 지우는지는 읽지 않았다.
- `web/app.py`의 전체 거절 코드 목록, `core/intake.py`의 세부 검사(최대 개수 등)는 주문-운영 개요와 명세 3.1을 볼 것.
- 브리지 · 주문 코어 담당자는 출처 문서로 확인하지 않았다. 비상정지 장치(`pc/estop`) 담당도 확인 필요.
- IR-40 값의 확정 여부(통합 시험 뒤)는 12-27 현재 기록을 찾지 못했다.

## 10. 더 읽을 문서

| 문서 | 언제 |
|---|---|
| [pc/service_bridge/README.md](../../pc/service_bridge/README.md) | 실행 · 시험 명령, 관리 명령 · 작업 모드 · 비상정지 · 로그 동작 |
| [서비스 브리지 기술 조사](../설계/서비스_브리지_기술_조사.md) 7장 | SB-nn 결정 상태(메모까지 읽음) |
| [통신 규칙](../설계/통신_규칙.md) (v1.19) | IR-nn, IR-40 시간 한도 표. 묶음 · 사유 · 사례 · 한계는 6.1절 |
| [ROS 2 QoS 통신 안내](../설계/ROS2_QoS_통신_안내.md) · [디스커버리 서버 안내](../설계/디스커버리_서버_안내.md) | 규칙의 배경 사례 · 참고 자료, 서버 시험 C1 ~ C11 |
| [인터페이스 명세](../설계/인터페이스_명세.md) · `interfaces/fleet_interfaces/contract.yaml` | 이름 · 타입 · 칸 · HTTP 본문(contract가 원본) |
| [주문 DB 설계](../superpowers/specs/2026-11-18-order-db-design.md) · [design/db/README.md](../../design/db/README.md) | 표 · 트리거 · 허용 전이 |
| `docs/superpowers/specs/2026-11-25-bridge-slice1-design.md` | 프로세스 · 스레드 · 켜고 끄는 순서의 설계 배경 |
| `docs/superpowers/specs/2026-12-02-sprint5-admin-commands-design.md` | 관리 명령 판정 표 |
| `docs/superpowers/specs/2026-12-10-sprint6-c01-bridge-design.md` | 세대 막기 · Hello 재시작 처리 |
| `docs/superpowers/specs/2026-12-17-bridge-docker-design.md` · [docker/bridge/README.md](../../docker/bridge/README.md) | 컨테이너 |
| [주행 관제 재시작 복구 안내](../주행_관제_재시작_복구_안내.md) · [AI 작업기록](../주행_관제_재시작_복구_AI_작업기록.md) | fleet 재시작 복구 전체 |
| [로그 서버 연결 및 comm_log 사용 안내](../로그_서버_연결_및_comm_log_사용_안내.md) | 통신 기록 파일 |
| [주문-운영 개요](주문_운영_시스템_개요_AI.md) · [시험 모드 개요](시험_모드_개요_AI.md) | 업무 상태 · 조치 / 전환 · 강제 입력 |
