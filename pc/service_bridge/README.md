# service_bridge

주문 흐름의 서비스 브리지. fleet의 `Hello` · `ReportTrip` · `ReportCommand` · `ReportEvent` 서버(보고를 DB 주문 상태에, 관리 명령 결과를 `admin_action`에, 정한 사건 코드를 알림 줄 `alert`에 반영)이고, central이 켜질 때 주문판을 다시 세우는 `/bridge/list_board_trips`(`ListOpenTrips`)와 fleet이 `Hello` 뒤 끝나지 않은 운반 건을 받는 `/bridge/list_open_trips`(`ListOpenTrips`, 세대 번호 확인) 서버입니다. 여섯 서버는 DB 첫 연결이 된 뒤에 열립니다. `/system/mode`를 발행하고, `/central/state`(central 단계 · `boot_id`)를 구독합니다. central이 `RUNNING`이고 그 값을 3초 안에 받았을 때만 운반 건을 보냅니다. `/fleet/robots`(관리자 화면 로봇 상태)도 구독합니다. 2단계부터 같은 프로세스에서 주문 접수 웹(`POST /api/orders`, `GET /api/snapshot`, `/ws/customer` · `/ws/admin`)을 열고, 접수한 운반 건을 브리지가 직접 central에 `SubmitTrip`으로 넘깁니다.

- `service_bridge/core/`: ROS 없는 판단 코드(DB 트랜잭션, 상태 전이, 재시도). `pytest`만으로 시험합니다.
- `service_bridge/ros/`: rclpy 노드와 어댑터.
- `service_bridge/web/`: FastAPI 앱(REST · WS · LISTEN 사건 전달). ROS를 부르지 않습니다.
- `service_bridge/web/static/`: 고객 · 관리자 화면 파일. 웹이 `/`에 내줍니다(고객 `/customer/`, 관리자 `/admin/`, 주소에 `?account=<id>`). 화면 시험은 `web/static/test/run_headless.sh`.
- `service_bridge/main.py`: `bridge` 진입점. 웹(uvicorn)은 메인 스레드, 노드 실행기는 뒷 스레드에서 돕니다.
- `service_bridge/ros/command_sender.py`: 관리 명령을 fleet(`/fleet/force_partial` · `/fleet/fault_resolved` · `/fleet/manual_ship` 등)으로 보내는 타이머(아래 "관리 명령").
- `service_bridge/tools/`: 시험 도구(`setup_db`, `check_db`, `submit_trip`, `fake_fleet`, `order`, `ws_watch`, 시험 모드 DB 준비 `clone_test_db` · `prepare_test_orders`).

central 쪽 `SubmitTrip` 처리는 `pc/central`에 있습니다.

## 실행 · 시험

웹 · 브리지 · central을 함께 띄우는 순서와 주의 사항은 [1차 연동 실행 안내](../../docs/1차_연동_실행_안내.html)(HTML 한 장, 명령의 원본은 이 README와 개발 규칙)에 모았습니다.

환경 준비(가상환경, `source` 순서, 도메인)와 명령은 [`docs/개발_규칙.md`](../../docs/개발_규칙.md)의 "주문 처리(브리지) 개발 환경"을 따릅니다. 여기에는 옮겨 적지 않습니다. 이 패키지의 실행은 `ros2 run` 대신 가상환경을 켠 터미널에서 `python -m`으로 합니다(`ros2 run`으로는 psycopg를 못 찾음, 까닭은 같은 절).

가상환경 · colcon 빌드 없이 컨테이너로 띄우려면 [docker/bridge/README.md](../../docker/bridge/README.md)(bridge_docker.sh).

브리지 · central을 띄우는 터미널마다 먼저 `tools/net/net_ds.sh`를 `source`합니다(실물 망은 `iponic_real`, 혼자 시험은 `iponic_local`). 브리지는 `python -m`으로 띄우므로 가상환경을 켠 뒤 같은 터미널에서 합니다. 운영 구성에서 브리지를 컨테이너에 넣을 때는 host 망을 씁니다([디스커버리 서버 안내](../../docs/설계/디스커버리_서버_안내.md) 4절 9항).

| 하는 일 | 명령 |
|---|---|
| 브리지(웹 포함) | `python -m service_bridge.main --ros-args -p mode:=NORMAL -p estop_url:=http://<estop PC>:8100/estop` (`TEST`면 주문 503 `MAINTENANCE`. `estop_url`이 비면 [비상정지]가 "주소가 설정되지 않았습니다") |
| central | `ros2 run central central` (브리지와 함께, 또는 `board_trips_stub`(DB 없는 브리지 대역: 목록 · `Hello` · `ReportTrip` · `ReportCommand` · `ReportEvent`에 답하고, 새 central `boot_id`마다 `SetRunMode`를 한 번 보냄. 기본 `RUN`, `--run-mode PAUSE`로 바꿈. `/system/mode`는 `--mode TEST|NORMAL`로 정하고 기본은 TEST를 냄)과 함께. 목록 서비스와 `/system/mode`가 보여야 실행 중이 됨. 주의: `board_trips_stub`은 진짜 브리지와 같은 도메인에서 띄우지 말 것) |
| 시험 DB 만들기 (이름이 `_test`로 끝날 때만) | `python -m service_bridge.tools.setup_db` |
| 시험 모드 DB 복제 · 정리 (시험 전마다, 관리 계정) | `IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test python -m service_bridge.tools.clone_test_db` (운영 DB를 덤프해 시험 모드 DB를 지우고 다시 만든 뒤 진행 건을 취소 · 넘기기 대기 비움 · 열린 알림 닫음 · 정지. 덤프는 `IPONIC_PG_EXEC`(기본 `docker exec -i db-pg-1`) 안에서. 같은 DB · 진행 중 마감 · `_test`가 아닌 대상이면 멈춤. 안내: [시험 모드 실행 안내](../../docs/시험_모드_실행_안내.md)) |
| 시험 주문 준비 (복제 뒤) | `IPONIC_DB_DSN_TEST=service=ifp_mode_test python -m service_bridge.tools.prepare_test_orders --account 1 --items mygummy:2,참붕어빵:1 [--count 2] [--keep-run]` (상품은 코드나 이름, 주문 번호 `T-YYYYMMDD-NNNN`, 1건 이상 넣으면 끝에 작업 모드 정지, 0건이면 그대로. `--keep-run`은 진행 중인 시험에 더 넣을 때만: 정지하지 않음) |
| 시험 DB 확인 (tmux 브리지 창이 브리지 앞에 부름) | `python -m service_bridge.tools.check_db [--wait 15]` (붙으면 0, 아니면 1과 할 일: DB가 없으면 `setup_db`, 서버가 없으면 `docker compose`. 서버가 켜지는 중이면 `--wait`초까지 다시 해 봄) |
| 주문 보내기 | `python -m service_bridge.tools.order --account 1 --items 3:2,5:1 [--key <UUID>] [--url http://localhost:8000]` (202면 0으로 끝남) |
| WS 보기 | `python -m service_bridge.tools.ws_watch --account 1` 또는 `--admin` (한 줄에 메시지 하나, JSON) |
| 운반 건 직접 넘기기 | `python -m service_bridge.tools.submit_trip --items mentos:1,mygummy:1` (central만 손으로 볼 때는 `board_trips_stub`과 함께: `python -m service_bridge.tools.board_trips_stub [--trips FILE.json]`. 2단계부터는 브리지가 직접 넘기므로 브리지와 같이 쓰면 같은 건을 두고 겹칠 수 있음) |
| 개발자 강제 종료 (로드맵 #7) | `python3 pc/service_bridge/service_bridge/tools/abort_trip.py --account <관리자 계정> [--url http://<브리지 PC>:8000]` |
| fleet 대역 | `python -m service_bridge.tools.fake_fleet` (주문판 `run_mode`가 `RUN`일 때만 새 운반 건을 묶고, 정지 중에는 묶은 건만 끝냄) |
| core 시험 | `~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q` |
| central 시험 | `colcon test --packages-select central` |

웹 주소는 환경 변수 `IPONIC_WEB_HOST`(기본 `0.0.0.0`) · `IPONIC_WEB_PORT`(기본 `8000`), DB는 `IPONIC_DB_DSN`(기본값 없음. 처음 한 번 `tools/db/setup_db_secrets.sh`를 돌린 뒤 `export IPONIC_DB_DSN=service=ifp_test`). 시험 모드 DB는 `IPONIC_DB_DSN_TEST`(예 `service=ifp_mode_test`): 주면 재시작 없이 관리자 화면에서 정상 ↔ 시험을 바꿀 수 있고, 없으면 전환이 409 `SWITCH_UNAVAILABLE{NO_TEST_DB}`. 두 접속이 같은 DB면 브리지가 켜지지 않음([시험 모드 실행 안내](../../docs/시험_모드_실행_안내.md)). 끌 때는 Ctrl+C 한 번(uvicorn이 신호를 받고, 웹을 닫은 뒤 노드 · 풀을 차례로 닫음).

손으로 한 바퀴: 브리지(`mode:=NORMAL`) · `central` · `fake_fleet`을 켜고, `ws_watch --account <tester id>`를 켠 뒤 `order --account <tester id> --items <mentos의 product_id>:2`를 부릅니다. `ws_watch`에 `접수됨` → `준비 중` → `출고 중` → `출고 완료`가 보이면 됩니다. id는 `setup_db`가 출력합니다.

## `list_open_trips` (fleet용)와 세대 막기

- `/bridge/list_open_trips`는 fleet이 `Hello`로 받은 `epoch`를 실어 부릅니다. 지금 세대(`bridge_session`)와 다르거나(번호 0 포함) 세션이 없으면 `accepted=false`, `reason="INVALID_REQUEST"`, 빈 목록으로 답하고 WARN 한 줄을 남깁니다: `list_open_trips 거절: 받은 epoch N, 지금 epoch M (INVALID_REQUEST)`(세션이 없으면 M 자리에 "없음"). 읽는 동안 세션 줄을 `FOR SHARE`로 잡고(REPEATABLE READ), 직렬화 실패(40001)는 한 번 다시 합니다.
- `Hello`가 세션 줄을 잠근 채 0.5초(`lock_timeout`)를 넘기면 목록이 `DB_ERROR`로 답할 수 있습니다. 옛 세대에 목록을 주지는 않으며, fleet은 `DB_ERROR`를 다시 부르기로 처리합니다.
- 보고(`ReportTrip`)도 맨 앞에서 같은 줄을 `FOR SHARE`로 읽습니다. 보고의 `epoch`가 지금 세대와 다르거나 세션이 없으면 아무것도 바꾸지 않고 `accepted=true`, `result=LATE_REPORT`, 사유 `STALE_EPOCH`로 답하고 알림을 남깁니다(`event_id` = `LATE:<trip>:<epoch>:<n>`, DB에 없는 건이면 `trip_id`는 비움). 판정 순서는 세대 막기 → 번호 비교 → 값 검사 → 전이 검사입니다.
- fleet 재시작 `Hello`: 배정됨은 접수됨으로 되돌리고(`robot_id` 비움, 이력 사유 `FLEET_RESTART`), 로봇 없는 담기 일시 중지는 그대로 두며, 담는 중 · 로봇 있는 일시 중지 · 운반 중은 `HELD`로 씁니다. 번호는 `(새 epoch, 0)`입니다.

### 대역(`board_trips_stub`)의 `list_open_trips` 옵션

대역은 `/bridge/list_open_trips`에도 답합니다(`Hello` 전에는 늘 `INVALID_REQUEST`). 대역의 `ReportTrip`에는 세대 막기가 없습니다.

| 옵션 | 뜻 | 예 |
|---|---|---|
| `--open-trips FILE` | 목록으로 돌려줄 운반 건 JSON(없으면 `--trips` 목록) | `--open-trips open.json` |
| `--list-delay SEC` | 목록 답을 이 초만큼 늦춤 | `--list-delay 3` |
| `--list-reject N` | 처음 N번을 `DB_ERROR`로 거절(fleet의 다시 부르기 시험) | `--list-reject 2` |
| `--list-no-reply` | 목록 요청에 답하지 않음(다른 서버는 그대로 답함) | `--list-no-reply` |
| `--list-wrong-epoch` | 늘 `INVALID_REQUEST`(번호 불일치)로 답함 | `--list-wrong-epoch` |

`--open-trips`도 `--trips`도 주지 않으면 대역은 마지막으로 본 `/central/orders`(주문판)의 주문을 `RECEIVED` 열린 건(`trip_id` = 주문 번호)으로 돌려줍니다. fleet이 켜질 때 주문판의 주문을 끝난 건으로 굳혀 배정이 0이 되는 일을 막으려는 것입니다(가짜 central + 대역, `tools/sim/run_scenarios.sh`). 주문판을 아직 못 봤으면 `DB_ERROR`로 거절합니다(빈 목록으로 답하면 fleet이 주문판의 주문을 끝난 건으로 굳히므로. fleet은 거절을 받으면 다시 부릅니다). `--trips`로 빈 파일을 주면 따라 하지 않고 빈 목록으로 답합니다. `list_board_trips`(central용)는 그대로입니다. 파일 항목에는 선택 칸 `reason` · `robot_id` · `placed` · `missing`을 쓸 수 있습니다. 예(fleet 재시작 때 `HELD`로 되살릴 건): `[{"trip_id": "T-1", "items": {"A": 2}, "status": "HELD", "reason": "FLEET_RESTART", "robot_id": "pode1", "placed": {"A": 1}, "submitted_at": "2026-11-28T09:00:00+00:00"}]`

```
python -m service_bridge.tools.board_trips_stub --open-trips open.json --list-reject 2 --list-delay 1
```

### 대역의 모드 전환 · 가짜 `/central/state` 옵션 (모드 전환 리셋 시험용)

| 옵션 | 뜻 | 예 |
|---|---|---|
| `--no-mode` | 시작 때 `/system/mode`를 내지 않음 | `--no-mode` |
| `--switch-mode MODE:SECONDS` | 시작 SECONDS초 뒤 `/system/mode`를 MODE(`TEST` · `NORMAL`)로 다시 냄(여러 번 가능) | `--switch-mode NORMAL:40` |
| `--fake-central-state` | 가짜 `/central/state`를 1초마다 냄(시작 `SYNCING` → `RUNNING`). 진짜 · 가짜 central이 이 토픽을 내면 쓰지 말 것 | `--fake-central-state` |
| `--central-lead SEC` | 전환보다 SEC초 먼저 `SYNCING`(기본 0) | `--central-lead 3` |
| `--central-sync SEC` | `SYNCING`에서 `RUNNING`까지 걸리는 초(기본 1.0) | `--central-sync 2` |
| `--central-stuck` | 전환 뒤 `RUNNING`을 내지 않음(30초 미완 시험) | `--central-stuck` |

대역은 자기 가짜 상태에는 `set_run_mode`를 보내지 않습니다.

```
python -m service_bridge.tools.board_trips_stub --fake-central-state --switch-mode NORMAL:40 --switch-mode TEST:90
```

## 관제 fleet과 붙일 때

`fake_fleet`은 관제의 `fleet_manager_node`를 대신하므로 진짜 fleet과 같이 켜지 않습니다. `sim/fake_robots` 런치도 `fake_central:=false`로 띄웁니다(central은 `pc/central`의 것을 씀).

## 관리 명령 (로드맵 #5)

- 경로(웹): `POST /api/admin/commands/{command}`(`force_partial` · `fault_resolved` · `abort_trip` · `resume_fill` · `manual_ship` · `force_ship` · `requeue_trip` · `reinstate`만 열림, 그 밖은 404 `UNKNOWN_COMMAND`. `manual_ship`은 [수동 출고 완료], 대상은 Pode(`RobotCommand`, 아니면 404 `UNKNOWN_ROBOT` "Pode 이름이 아님"), fleet `/fleet/manual_ship`으로 감. 배포 순서 DB 마이그레이션 → 브리지 → fleet(fleet은 C-01 PR 1 — 주문 코어의 떨어진 보류 · `requeue_trip` · `reinstate` 판단 — 포함. PR 1 전의 fleet은 새 명령을 거절함, `NOT_IMPLEMENTED` 등). `force_ship` · `requeue_trip`은 `TripCommand`(떨어진 보류 마무리, C-01 ④), `reinstate`는 `Reinstate`로 대상은 Pode이고 본문 `basket`(`EMPTY` · `NONE`)이 필수, `basket`은 `reinstate`에만 쓰고 어기면 400 `BAD_REQUEST`, 같은 키에 다른 `basket`이면 409 `IDEMPOTENCY_CONFLICT`. `requeue_trip`은 `admin_action` CHECK에 `REQUEUE_TRIP`이 있어야 하므로 마이그레이션 `2026-12-10-admin-action-requeue-trip.sql`을 먼저 적용)와 `GET /api/admin/commands/{request_id}`. POST는 `Idempotency-Key` 헤더(UUID)가 필수이고 그 값이 그대로 `request_id`다. 본문은 `{account_id, trip_id 또는 robot_id, via(button · script), confirm}`. 같은 키로 다시 보내면 같은 답을 주고 아무것도 다시 쓰지 않는다. 202는 `admin_action` 줄을 `SENT`로 커밋했다는 뜻이고, 결과는 `GET`이나 WS `command_result`로 본다. 요청 · 응답 칸은 [인터페이스 명세](../../docs/설계/인터페이스_명세.md) 3.1.
- 보내기(`ros/command_sender.py`): DB는 1초마다 읽고(웹이 접수 뒤 깨우면 바로), 응답 시간 초과 · 다시 보내기는 0.1초 타이머가 놓치지 않게 본다. 같은 `request_id`로 한 번에 2 s 응답을 기다리고 5번까지 다시 보내며(IR-40), 접수 뒤 15 s(보내기 창) 안에서만 보낸다. 응답이 없으면 결과 모름(`UNCONFIRMED`) + 알림 `COMMAND_UNCONFIRMED`, 서비스가 한 번도 준비되지 않았으면 거절(`REJECTED`). 브리지가 켜질 때 창이 지난 `SENT` 줄은 결과 모름으로 쓸어 내고 창 안의 줄은 이어서 보낸다. fleet은 처리가 끝나면 `ReportCommand`로 결과를 보내고(로드맵 #7), 화면은 최종 결과(처리됨 · 거절 · 결과 모름)를 보인다. fleet이 답하지 못하면 포기 없이 다시 보낸다.
- 관리자 화면: 실제 서버에서는 `http://localhost:8000/admin/?account=<account_id>`로 연다. 관리 명령은 `ADMIN` · `DEV` 계정만 보내고(그 밖은 403), 보류(HELD) 운반 건 카드에 [일부 출고 강제 처리], 팔 카드에 [장애 처리 완료] 버튼이 뜬다. 로봇에서 떨어진 보류(되살린 보류 `revived` 또는 `hold_reason=ROBOT_FAULT`)는 설계 5-1 표대로 [강제 출고 처리](`force_ship`) · [접수됨으로 되돌림](`requeue_trip`) · [일부 출고 강제 처리](`force_partial`) 가운데 보류 직전 상태(`held_from`)와 담은 수로 고른 버튼만 보이고, 표에 없는 명령은 브리지가 409 `ORDER_STATE`(`detail.allowed`)로 거절한다. 로봇에 묶인 보류는 지금처럼 [일부 출고 강제 처리]이고 fleet이 판단한다. Pode 카드에는 "바구니 확인 대기"(`fault` `NONE` · `fault_reason` `BASKET_CHECK`)가 보이고, 그 카드와 `OUT_OF_SERVICE` Pode에 [다시 투입 · 빈 바구니] · [다시 투입 · 바구니 없음](`reinstate`, `basket` `EMPTY` · `NONE`)이 뜬다. 보류 카드에는 사유가 함께 보이고(`hold_reason`, 예: "주문 처리 보류 · 팔 장애"), 왼쪽 알림 칸에는 열린 알림 목록이 보인다(보기만, 닫기 버튼은 없음, Q-08). 가짜 데이터로는 `/admin/?demo=held`(보류 카드 · 알림 `NEGATIVE_STOCK` · `COMMAND_UNCONFIRMED` 장면), `?demo=recovery`(떨어진 보류 · 바구니 확인 대기 장면).
- 한계: fleet이 다시 켜지면 `RequestCache`(256건 · 600 s)가 사라진다(SB-17).

- 알림 사건(로드맵 #5-2): DB 트리거가 알림 줄이 생기면 WS `alert_raised`(`alert_id` · `level` · `code` · `message` · `order_id` · `trip_id` · `robot_id` · `product_id` · `detail` · `created_at`), 상태가 RESOLVED가 되면 `alert_resolved`(`alert_id` · `code` · `resolved_at`)를 `ws_event`에 넣는다. 관리자 WS에만 가고 고객에게는 가지 않는다. 관리자 스냅샷 `alerts`는 열린 알림 최신순 최대 100개이고, `trip_changed` · 스냅샷의 trip은 HELD인 동안만 `hold_reason`을 싣는다. 칸은 [인터페이스 명세](../../docs/설계/인터페이스_명세.md) 3.1.
- fleet 사건 알림(C-09a): fleet은 WARN 이상 사건을 모두 `/bridge/report_event`로 보낸다. 브리지(`core/fleet_events.py`)는 WARN · ERROR이면서 `ALERT_CODES` 10개(`SWAP_FAILED` · `FILL_FAILED` · `ROBOT_ISOLATED` · `ARM_STATE_LOST` · `COMM_LOST` · `ARM_ERROR` · `RECOGNITION_SHORT` · `ROBOT_MODE_MISMATCH` · `MODE_SWITCH_INCOMPLETE` · `RECOVERY_BLOCKED`)인 것만 `alert`에 쓰고(→ `alert_raised`), 나머지는 `accepted=true`로 받고 로그만 남긴다. 같은 `event_id`는 새 줄을 만들지 않는다. 모르는 `trip_id`는 비우고 `detail.fleet_trip_id`에 남긴다. `accepted=false`는 DB 오류뿐이라 fleet이 같은 `event_id`로 다시 보낸다. INFO 가운데 `MODE_SWITCHED`(모드 전환 리셋 끝)도 fleet이 보내며, 지금은 로그만 남기고 모드 전환 절차(C-15 나머지)가 끝 판정에 쓴다. 코드를 더하거나 빼려면 `ALERT_CODES`와 contract `reason_codes.event`, 명세 2.2, 웹 `common/words.js`를 함께 고친다(contract에 없는 코드는 `fleet_core` `test_contract.py`가 막음).

### 개발자 강제 종료 스크립트 (로드맵 #7)

Phody 앱이 담다가 죽어 앱의 버튼을 못 쓸 때, 담는 중(FILLING) · 보류(HELD) 운반 건을 일부 출고로 강제 처리합니다(`force_partial`, `via=script`). 브리지 웹 API만 부르고 표준 라이브러리만 쓰므로 브리지 venv · ROS가 없는 PC에서도 `python3 <경로>`로 돕니다(`python -m service_bridge.tools.abort_trip`도 됨).

- 주소: `--url` → `IPONIC_WEB_URL` → `http://localhost:8000`. 계정: `--account` → `IPONIC_ADMIN_ACCOUNT`(관리자 화면 주소의 `?account=` 값, `ADMIN` · `DEV`만 통과).
  - 브리지 PC: `python3 pc/service_bridge/service_bridge/tools/abort_trip.py --account 3` (주소 기본값)
  - fleet PC: `python3 abort_trip.py --url http://<브리지 PC>:8000 --account 3`
- 흐름: 목록에서 번호를 고르고(`--trip <id>`면 건너뜀), 팔이 멈추고 작업 구역이 빈 것을 눈으로 확인한 뒤 멈춘 단계를 고르고 사유(5글자 이상)를 적습니다. 빈 입력(Enter)이면 보내지 않고 끝납니다. `--trip`과 `--stage`를 함께 주면 묻지 않고(`--note` 필수, `confirm.method=flag`) 시험 · 자동화에 씁니다. `--status <request_id>`는 보내지 않고 결과만 다시 읽습니다. 결과를 기다리는 시간은 `--wait <초>`(기본 45).
- 단계 값(Phody 앱 이름 기준, 신초희 님 확인 대기):

| 번호 | 값 | 뜻 |
|---|---|---|
| 1 | `CAPTURE` | 인식(캡처 · 물체 찾기) |
| 2 | `PLAN` | 접근 계획(IK · 경로) |
| 3 | `FINE` | 미세조정 |
| 4 | `EXECUTE` | 집기 실행(접근 · 하강 · 집기) |
| 5 | `TO_BASKET` | 바구니로 이동 |
| 6 | `PLACE` | 바구니에 놓기 |
| 7 | `RETURN` | 복귀(놓은 뒤 · 실패 뒤) |
| 8 | `UNKNOWN` | 모름 |

- 종료 코드: 0 처리됨(`final_result=ACCEPTED`), 1 거절 · 보내지 않음 · 입력 오류, 2 사용법 오류(계정 없음 등), 3 결과 모름(`UNCONFIRMED` · `TIMEOUT` · 45 s 안에 안 참 · 보냈는지 못 읽음). 3이면 줄에 나온 `다시 확인: … --status <request_id>`를 씁니다. 망 오류 · 503은 같은 `Idempotency-Key`로 1 s 간격 5번 다시 보내므로 두 번 실행되지 않습니다.
- 한계: 확인(눈으로 봄 · 단계 · 사유)은 스크립트에만 있습니다. 웹은 `confirm`을 보지 않고 그대로 저장하므로 API를 직접 부르면 확인 없이도 보낼 수 있습니다.
- 목록 · 확인 줄에는 운반 건과 이어진 팔을 모두 보입니다(WORK 구역의 두 팔 `arm_left` · `arm_right`가 같은 건을 가짐). "앱이 살아 있으면 …" 안내는 이어진 팔이 모두 `정상`일 때만 나옵니다. 기록되는 `confirm.arm`은 이어진 팔 이름을 쉼표로 이은 문자열(예 `arm_left,arm_right`, 없으면 빈 문자열)입니다.
- 기록 보기(단계별 횟수): `SELECT payload->'confirm'->>'stage', count(*) FROM admin_action WHERE payload->>'via' = 'script' GROUP BY 1;`

#### 끝까지 확인 (손 시험, 로드맵 #7)

진짜 브리지 · central · fleet · 가짜 로봇을 띄우고, 담는 중에 `fake_workcell`을 죽인 뒤 스크립트로 끝내 봅니다. 명령은 코드를 읽어 맞춰 적었고, 이 절 그대로 돌려 본 기록은 아직 없습니다(처음 돌리는 사람이 막히면 이 절을 고칩니다). 터미널이 넷 필요하고 모두 저장소 폴더에서 엽니다.

- 도메인 79를 씁니다. 가짜 시나리오 시험(`tools/sim/run_scenarios.sh`)은 81 이상, 브리지 대역 시험은 93 · 94, central 재시작 시험은 91 ~ 94라 겹치지 않습니다. 웹은 8097(기본 8000을 피함), DB는 시험 DB `service=ifp_test`입니다(`setup_db`는 DB 이름이 `_test`로 끝나지 않으면 멈춤).
- 터미널마다 먼저 아래를 합니다. `net_ds.sh`는 같은 줄 앞에 붙인 `FLEET_DOMAIN_ID` · `FLEET_LOCAL`을 읽으므로 이 형태 그대로 씁니다(`export` 불필요). `source`가 실패하면 뒤 명령이 돌지 않게 `&&`로 잇습니다.

```bash
source /opt/ros/jazzy/setup.bash && source install/setup.bash
FLEET_DOMAIN_ID=79 FLEET_LOCAL=1 source tools/net/net_ds.sh && export IPONIC_DB_DSN=service=ifp_test IPONIC_WEB_PORT=8097
```

1. 시험 DB 만들기(터미널 A). 출력의 `계정 N`이 시험 사용자(tester), `상품 {...}`에서 `mentos`의 product_id를 봅니다. 관리자 계정 번호는 둘째 줄로 얻습니다.
   ```bash
   ~/venv/iponic/bin/python -m service_bridge.tools.setup_db
   psql service=ifp_test -Atc "SELECT account_id FROM account WHERE role='ADMIN'"
   ```
2. 브리지(터미널 A, 켜 둠). 주문은 `mode:=NORMAL`에서만 받습니다. `TEST`면 `POST /api/orders`가 503 `MAINTENANCE`로 거절됩니다(`web/app.py`의 `post_order`).
   ```bash
   ~/venv/iponic/bin/python -m service_bridge.main --ros-args -p mode:=NORMAL
   ```
3. central(터미널 B): `ros2 run central central`
4. fleet + 가짜 로봇(터미널 C). 브리지 대역(`board_trips_stub`)은 띄우지 않습니다(진짜 브리지가 `/bridge/hello` 등에 답함). 주문은 진짜 central이 내므로 `fake_central:=false`, 시나리오가 끝나도 꺼지지 않게 `monitor:=false`입니다. `use_fake:=true`가 `fake_workcell`(두 팔)과 가짜 Pode를 띄웁니다(`fakes.launch.py`). 시나리오는 두 팔에 실제 상품 코드(`mentos` 등, `seed.py`와 같음)의 재고가 있는 `real_two_orders.yaml`을 씁니다(재고가 없는 상품을 주문하면 담기가 0개로 바로 끝나 멈출 틈이 없음). 이 시나리오의 자체 주문(`orders:`)은 `fake_central`이 넣는데 여기서는 끄므로 쓰이지 않고, 주문은 5번에서 넣습니다. 배속은 1로 맞춰 복사해 씁니다.
   ```bash
   sed 's/^speed_factor:.*/speed_factor: 1.0/' sim/fake_robots/scenarios/real_two_orders.yaml > /tmp/abort_e2e.yaml
   ros2 launch iponic_bringup pc.launch.py use_fake:=true scenario:=/tmp/abort_e2e.yaml fake_central:=false monitor:=false
   ```
   central이 `RUNNING`이 되고 fleet이 `Hello`를 보낼 때까지 몇십 초 기다립니다.
5. 주문 넣기(터미널 D). 개수를 넉넉히 해야 멈출 틈이 생깁니다. `<tester>` · `<mentos id>`는 1번 출력입니다.
   ```bash
   ~/venv/iponic/bin/python -m service_bridge.tools.order --url http://localhost:8097 --account <tester> --items <mentos id>:5
   ```
6. 담는 중(`FILLING`)인지 1초마다 봅니다. `trip_id`(예 `O-20261203-0001-1`)가 `status`와 함께 나옵니다. `FILLING`이 보이면 바로 7번을 합니다. 담기가 끝나 `SHIPPED`가 되었으면 개수를 늘려 다시 주문합니다.
   ```bash
   watch -n1 'psql service=ifp_test -Atc "SELECT trip_id, status FROM trip"'
   ```
7. `fake_workcell`을 PID로 멈춥니다.
   ```bash
   ps -eo pid,args | grep fake_workcell_node | grep -v grep
   kill <PID>
   ```
8. fleet이 팔 상태 모름으로 막을 때까지 기다립니다(한도 60 s, 보통 `comm_timeout_s` 3 s 안팎). 터미널 C의 fleet 로그에 `ARM_STATE_LOST` 이벤트 `<arm> state unknown: no state within the comm timeout, dispatch blocked`(`arm/jobs.py`)가 뜹니다. `curl -s "http://localhost:8097/api/snapshot?view=admin"`의 팔 줄(`robot_id`가 `arm_left` · `arm_right`)에서 `fault`가 `COMM_LOST`가 되고(`adapters.arm_status`), 스크립트 목록에는 `통신 끊김`으로 보입니다.
9. 스크립트를 비대화식으로 실행합니다. `<admin>`은 1번 둘째 줄 값, `<trip_id>`는 6번 값입니다.
   ```bash
   python3 pc/service_bridge/service_bridge/tools/abort_trip.py --url http://localhost:8097 --account <admin> --trip <trip_id> --stage EXECUTE --note "손 시험 fake_workcell 종료"; echo "종료 코드 $?"
   ```
   기대: 마지막 줄 `fleet이 받음 → 처리됨. 운반 건 상태 PARTIAL`(담은 것 1개 이상) 또는 `CANCELLED`(0개), 종료 코드 0.
10. DB로 확인합니다.
    ```bash
    psql service=ifp_test -c "SELECT request_id, final_result, payload->>'via' AS via, payload->'confirm'->>'stage' AS stage FROM admin_action ORDER BY action_id DESC LIMIT 1"
    psql service=ifp_test -c "SELECT trip_id, status FROM trip"
    ```
    기대: `final_result=ACCEPTED`, `via=script`, `stage=EXECUTE`, 운반 건 `PARTIAL` 또는 `CANCELLED`.
11. 정리: 터미널 A · B · C에서 Ctrl+C(브리지 · central · launch). 남은 것은 `ps -eo pid,pgid,args | grep -E "service_bridge|central|fleet_manager|fake_|sim_clock" | grep -v grep`로 찾아 `kill`하고, `rm /tmp/abort_e2e.yaml`.

## 통신 로그

브리지가 부르는 서비스(`SubmitTrip` · 관리 명령 · `SetRunMode`)의 응답 시간 · 결과를 한 줄씩 남깁니다. 공용 라이브러리 `fleet_core.common.comm_log`를 쓰고, central도 같은 파라미터를 씁니다.

- 파라미터: `comm_log`(기본 true), `comm_log_dir`(기본 `~/iponic_logs/comm`). 시작할 때만 읽습니다.
- 파일: `{host}_{node}_{boot_id}.jsonl`, 실행마다 새 파일입니다. 첫 줄은 머리 줄이고 그 뒤로 호출 하나에 한 줄입니다.
- 끄기: `python -m service_bridge.main --ros-args -p comm_log:=false`. 끄면 시작할 때 WARN `comm log off (comm_log=false)`가 한 번 남습니다.
- 칸(`v = 1`, 한 줄 = JSON 하나, 이 순서): `v`(칸 표 판) · `ts`(보낸 시각, 벽시계 ISO 8601) · `seq`(파일 안 줄 번호, 1부터) · `host` · `node` · `boot_id` · `up_s`(노드가 뜬 뒤 초) · `system_mode`(`NORMAL` · `TEST` · 받기 전 `UNKNOWN`) · `kind`(`srv` · `action`) · `side`(`client` · `server`) · `name`(contract key) · `target`(로봇 · 팔 이름. 브리지 · central이거나 대상이 주문(`trip_id`)인 관리 명령은 빈 값) · `ref`(`request_id`, 없으면 `trip_id`) · `attempt`(같은 요청의 몇 번째 보냄, 답을 받으면 1로 되돌림) · `phase`(`answer` · `drop` · `ready`) · `result` · `reason`(200자 상한) · `ms`(보낸 뒤 걸린 시간, `NOT_READY`는 빔) · `limit_ms`(그때 쓴 응답 한도).
- `result` 값: `OK` · `REJECTED`(답을 받음, `accepted` 참 · 거짓) · `TIMEOUT`(한도를 넘겨 버림) · `SUPERSEDED`(같은 요청의 다른 시도 · 새 요청에 밀려 버림) · `CONFIRMED`(답 없이 상태 관측으로 확정) · `NOT_READY`(서버가 없어 안 보냄, 준비 상태가 false로 바뀔 때만) · `ERROR`(예외 · 취소된 호출) · `LOST`(버린다는 알림 없이 `max(limit_ms x 10, 120초)`가 지난 줄).
- 자세한 배경은 설계안(`reports/` 사본, git에는 없음)에 있으나, 위 표만으로 읽을 수 있습니다.

## Hello 로그

fleet의 `Hello`를 처리해 커밋하면 INFO 한 줄: `Hello 받음: <node> boot_id=<id> -> 첫 세션 | 같은 boot_id 다시 보냄 | 새 세션 (이전 boot_id=<id>, epoch <n>), epoch <n>`(뒤의 epoch가 fleet에 돌려준 값). 진행 중 건이 있어 보류하면 WARN(`fleet 재시작: …`)이 바로 앞에 붙습니다. 거절 · DB 오류는 이 줄 없이 ERROR만 남습니다.

`bridge`는 시작할 때 `service_bridge`와 `uvicorn.error` 로거를 INFO로, `psycopg`(DB 연결 끊김 · 재연결 경고)를 WARNING부터 stderr와 로그 파일에 내보냅니다(형식은 아래 "로그 파일" 절, 이 세 로거만 설정하고 `propagate`는 끔). 이 설정이 없으면 INFO가 버려집니다.

`늦은 보고 <사유>: …` WARN은 알림(`LATE_REPORT`)이 커밋된 뒤에만 한 번 찍히고 끝에 `알림 저장 event_id=LATE:<trip>:<epoch>:<n>`이 붙습니다. 알림 저장이 실패하면 WARN 없이 같은 (trip, epoch, n)으로 ERROR `보고 반영 실패`만 남습니다.

## 로그 파일

- 줄 모양: `2026-12-17 19:43:02.123 [INFO] [service_bridge.core.hello] 내용` (시각 밀리초까지 · 수준 · 로거 이름 · 내용). 같은 줄이 stderr에도 나갑니다.
- 위치: `~/iponic_logs/bridge/bridge.log`. 자정에 새 파일로 바꾸고 지난 파일은 `bridge.log.YYYY-MM-DD`로 14개까지 보관합니다. 폴더는 환경 변수 `IPONIC_BRIDGE_LOG_DIR`로 바꿉니다(없으면 위 기본값).
- 폴더를 만들거나 파일을 열지 못하면 stderr에 경고 한 줄만 남기고 파일 없이(stderr로만) 계속 돕니다.
- 요청 줄: HTTP 요청마다 로거 `service_bridge.http`가 한 줄을 남깁니다. 읽기는 `GET /api/snapshot 200 3.2ms`, 쓰기(`POST` · `PUT` · `PATCH` · `DELETE`)는 `POST /api/admin/commands/manual_ship 202 12.3ms key=<Idempotency-Key>`입니다. 키가 UUID가 아니거나 없으면 `key=-`. 처리 중 예외가 나면 상태 500으로 한 줄을 남깁니다. uvicorn 기본 접속 로그는 끕니다(WebSocket은 이 줄에 없음).
- ROS 쪽 줄(`ReportCommand APPLIED …` 등)은 이 파일이 아니라 `~/.ros/log`에 있습니다. 두 파일은 요청 번호(`Idempotency-Key` = `request_id`)로 잇습니다.
  ```bash
  grep <uuid> ~/iponic_logs/bridge/bridge.log* $(ls -t ~/.ros/log/python*_*.log | head -5)
  ```
  `~/.ros/log/latest`는 `ros2 launch` 실행 폴더라서, `python -m service_bridge.main`으로 띄운 브리지의 rclpy 줄은 `~/.ros/log/python_<pid>_<ms>.log`에 남습니다. `bridge.log`는 오늘 치뿐이고 지난 날은 `bridge.log.YYYY-MM-DD`이므로 `bridge.log*`로 함께 찾습니다.
- 같은 PC에서 브리지를 둘 띄우면 둘째에는 따로 `IPONIC_BRIDGE_LOG_DIR`을 줍니다. 둘이 같은 `bridge.log`를 쓰면 자정 파일 교체 때 한쪽 기록이 사라질 수 있습니다.

## 작업 모드 (로드맵 #9)

- 값: `RUN` · `PAUSE`만(`STOP`을 보내는 길은 없음). 원본은 DB `run_state`(한 줄, 처음 `PAUSE`, 줄이 없으면 코드도 `PAUSE`). `setup_db`의 seed는 `RUN`이라 시험 DB는 바로 흐르고, seed 없이 만든 DB는 [작업 시작]을 누르기 전까지 배정 · 주문이 멈춘다.
- API: `POST /api/admin/run_mode`, 헤더 `Idempotency-Key`(UUID), 본문 `{"account_id": 3, "mode": "PAUSE"}`. `ADMIN` · `DEV`만(403), `mode`가 `RUN` · `PAUSE`가 아니면 400 `BAD_REQUEST`, 키 없음 · UUID 아님 400, 잠금 대기 503 `BUSY`(`Retry-After: 1`). 성공은 202 `{"run_mode", "changed", "applied"}`: `applied`는 값이 그대로(`changed=false`)이고 central이 이미 그 값을 받았을 때만 `true`, 아니면 `false`이며 반영 여부는 WS `work_state.run_mode_applied`로 본다. `LOST`인 동안 `run_mode_applied`는 마지막 `boot_id` 기준 값을 그대로 두고(명세 정의), central 배지가 `LOST`를 따로 보인다. 누를 때마다 `admin_action` 한 줄(`SERVICE_RESUME` · `SERVICE_PAUSE`, `result=LOCAL`, `request_id`=키). 같은 키로 다시 보내면 처음 답, 다른 본문이면 409 `IDEMPOTENCY_CONFLICT`. 시험 모드(`TEST`)에서도 받는다.
- 정지 중 주문: 503 `SERVICE_PAUSED`("운영 준비 중입니다."). 시험 모드의 `MAINTENANCE`가 먼저. 고객 WS `customer_notice {kind: "SERVICE_PAUSED"}`.
- 보내기(`ros/run_mode_sender.py`): DB는 1초마다(웹이 깨우면 바로) 읽고(한도 0.2 s), central `boot_id`가 새로 보이거나 값이 바뀌면 `SetRunMode`로 보낸다. 응답 한도 2 s, 1초 간격 5번(IR-40), 다 실패하면 WARN 한 줄 뒤 10초 간격. `accepted=false`면 `(boot_id, want)`마다 ERROR 한 번, 30초 간격. central 보기가 `LOST`면 보내지 않는다.
- 화면: 관리자 `RUN`이면 [서비스 정지](확인 창), `PAUSE`면 [작업 시작]. 배지 "서비스 정지", central이 아직 못 받았으면 "central 반영 대기". WS `work_state`의 `run_mode` · `run_mode_applied`. `LOST`여도 누를 수 있다.
- 시험: DB 시험은 `pc/service_bridge/test`(예: `test_run_mode.py` · `test_run_mode_sender.py`), 화면은 `run_headless.sh`, central 재시작 시험은 `tools/net/test_central_restart.sh`의 S5(정지 중 재시작) · S6(브리지 재시작).

## 비상정지 (7회차 ES-04 · ES-05)

- 브리지는 `/safety/estop`을 듣습니다. 값을 모르면(아직 못 받음) [작업 시작] · 비상정지 해제를 거절합니다(한계 5).
- estop 노드가 없는 개발 · 시험 실행은 대역을 **하나만** 띄웁니다. `feat/e-stop-node` 병합 뒤에는 그 PR의 `estop_stub`(또는 그 PR이 실행 파일에 둔 대역 선택 인자)를 쓰고, 그 전에는 아래 명령입니다.
  ```bash
  ros2 topic pub -r 1 --qos-reliability reliable --qos-durability transient_local /safety/estop fleet_interfaces/msg/EStop "{active: false, source: ADMIN}"
  ```
- 실제 estop 노드와 같은 실행에 대역을 띄우지 않습니다(진짜 정지를 덮음). 실제 장치로 바꾸기 전에 띄운 대역을 모두 끕니다.
- 해제는 화면 [비상정지 해제](`POST /api/admin/commands/estop_release`)로만 합니다. 브리지가 `payload.stamp`를 고정합니다.
- 띄운 뒤 브리지가 받았는지 봅니다: `curl -s localhost:<웹 포트>/api/snapshot?view=admin`의 `work_state.estop.active`가 `false`여야 합니다.
- 시험: central 재시작 시험 S5는 대역을 함께 띄우고 위 값을 스냅샷으로 확인합니다(`SCENARIOS=s5 tools/net/test_central_restart.sh`).

## 마감 손 시험 (7회차 C-13)

재고 마감(시작 · 실사 열기 · 실사 저장 · 확정 · 취소)을 손으로 확인하는 절차입니다. 설계 6장의 필수 사례 1 ~ 3입니다. API 모양은 [인터페이스 명세](../../docs/설계/인터페이스_명세.md) 3.1, 규칙은 [7회차 마감 설계](../../docs/superpowers/specs/2026-12-15-sprint7-closing-design.md)입니다.

**배포 순서는 DB 먼저, 브리지 나중입니다.** 새 트리거는 마감 전이마다 브리지가 7001 배타 잠금을 먼저 잡았는지 확인하므로, 마이그레이션 뒤에는 옛 브리지로 마감하지 않습니다. 이미 있는 DB에는 마이그레이션을 적용합니다(두 번 돌려도 됩니다. 새 DB는 `order_db.sql` · `order_db_extra.sql`에 이미 들어 있음).

```bash
psql "service=ifp_test" -v ON_ERROR_STOP=1 -f design/db/migrate/2026-12-16-c13-close.sql
# PC에 psql이 없으면: docker exec -i db-pg-1 psql -U postgres -d ifp_test -v ON_ERROR_STOP=1 < design/db/migrate/2026-12-16-c13-close.sql
```

주문 DB는 7회차부터 볼륨에 남으므로(`design/db/README.md` "데이터 보관") 마이그레이션 전에 백업을 떠 둡니다.

준비: 시험 DB를 `setup_db`로 만들어 `run_state`가 `RUN`인 상태(seed)에서 시작합니다. 브리지(`mode:=NORMAL`) · `central` · `fake_fleet`을 켜고, 관리자 화면(`http://localhost:8000/admin/?account=<관리자 계정 id>`)과 `ws_watch --admin`을 띄웁니다. `psql`로 보는 `SELECT`는 `service=ifp_test`로 합니다(`ifp_test_admin`은 관리용 `postgres` DB라 주문 표가 없음). 아래 `<close_id>`는 마감 시작 답(또는 화면 위쪽 "마감 n")의 번호입니다. 키(`Idempotency-Key`)는 요청마다 새 UUID(`$(uuidgen)`)를 씁니다.

```bash
B=http://localhost:8000; A=<관리자 계정 id>
curl -s -X POST $B/api/admin/close -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' -d "{\"account_id\": $A}"
```

화면에서 눌러도 같은 요청이 갑니다(아래 "화면 확인"). 먼저 API로 한 바퀴를 돌고, 화면은 따로 한 바퀴 더 돕니다.

### 사례 1: 정상 `RUN`에서 시작해 확정까지

(먼저 비상정지 대역을 띄우고 브리지가 받았는지 위 "비상정지" 절처럼 확인합니다.)

1. `order`로 나뉜 주문 하나(바구니 기본 4이므로 한 상품 5개 이상, 예: `--items <product_id>:5`)와 보통 주문 하나(`--items <product_id>:1`)를 넣습니다. 나뉜 주문은 첫 운반 건이 출고되고 남은 건이 `RECEIVED`로 남아야 합니다. `fake_fleet`이 두 건을 모두 끝내 버리면, 첫 건이 출고된 직후 [서비스 정지]를 눌러 남은 건을 접수됨에 둔 뒤 [작업 시작]으로 돌아오고 이어서 합니다(시작된 나뉜 주문의 남은 건은 정지 중 묶이지 않습니다).
2. 마감을 시작합니다(`POST /api/admin/close`). 202 `{close_id, status: IN_PROGRESS, run_mode: PAUSE}`를 확인합니다. 마감이 스스로 서비스 정지를 겁니다.
3. 정지가 반영됐는지 `SELECT`로 봅니다. `hold_acked_at`이 채워져야 합니다.
   ```sql
   SELECT close_id, status, hold_acked_at, release_acked_at FROM stock_close ORDER BY close_id DESC LIMIT 1;
   ```
4. 바로 실사 열기(`POST /api/admin/close/<close_id>/counting`)를 부르면 409 `CLOSE_BLOCKED`, 까닭 `HOLD_SETTLING`(`wait_s`)이 나와야 합니다. `hold_acked_at` 뒤 10초(`CLOSE_SETTLE_SEC`)가 지난 뒤 다시 부르면 202입니다. 남은 나뉜 건이 `RECEIVED`에 있어도 열립니다(대기 목록에만 보임).
5. 실사 저장(`PUT /api/admin/close/<close_id>/counts`, 본문 `{"account_id": A, "items": [{"product_id": 1, "counted_qty": 7}]}`)을 합니다. 모든 상품을 세고, 장부와 다른 상품에는 `reason`(`OTHER`면 `note`)을 넣습니다. 답에는 장부 수량이 없습니다(블라인드). 같은 키로 다시 보내면 같은 답이고 이력이 늘지 않습니다.
6. 확정(`POST .../confirm`, 본문 `{"account_id": A, "alerts": []}`)을 합니다. 202의 `status`가 `CONFIRMED`이고 `run_mode`가 시작 전 모드 `RUN`이어야 합니다. `adjusted`(조정한 상품)와 `recheck_short`(재고가 모자랄 수 있는 대기 주문 번호)를 봅니다.
7. 확정 뒤 `RUN`으로 돌아오면 남아 있던 나뉜 건이 배정됩니다. `ws_watch`로 따라가고, `release_acked_at`이 채워졌는지(`SELECT`) 봅니다.

### 사례 2: `PAUSE`에서 확정, 그리고 취소

1. [서비스 정지]를 눌러 `PAUSE`로 둔 채 사례 1의 2 ~ 6을 합니다. 확정 뒤 `run_mode`가 `PAUSE` 그대로여야 합니다(시작 전 모드로 복원).
2. `RUN`에서 마감을 시작하고 실사 몇 줄을 저장한 뒤 취소(`POST .../cancel`, 본문 `{"account_id": A, "note": "손 시험"}`)합니다. `run_mode`가 `RUN`으로 돌아오고, 재고는 그대로, 저장한 실사 기록(`stock_count`)은 남아 있어야 합니다.
3. `PAUSE`에서 시작한 마감도 취소해 `PAUSE`가 유지되는지 봅니다. 시작할 때 이미 `PAUSE`였으면 `hold_acked_at`이 바로 채워집니다.

### 사례 3: 마감 중 작업 모드 버튼 · 직접 호출

1. 마감 중 관리자 화면에서 [서비스 정지]와 [작업 시작]이 모두 꺼져 있어야 합니다. 직접 부르면 둘 다 409입니다. 화면 문구는 "마감 중이라 할 수 없습니다."입니다.
   ```bash
   curl -s -X POST $B/api/admin/run_mode -H "Idempotency-Key: $(uuidgen)" -H 'Content-Type: application/json' -d "{\"account_id\": $A, \"mode\": \"RUN\"}"   # 409 CLOSING
   ```
2. 마감 중 새 마감 시작은 409 `CLOSING`입니다.
3. 마감과 일반 모드 전환이 동시에 시작되지 않는 확인(전환 쪽 409 `CLOSE_BLOCKED` `MODE_SWITCHING`)은 TM-03 진입점이 아직 없어 손으로 볼 수 없습니다. 자동 시험도 없으므로 "미검증"입니다.

### 화면 확인 (관리자 화면의 마감 칸)

이 화면은 아직 실제 브라우저와 실제 서버로 한 번도 돌려 보지 않았고, headless 화면 시험(`run_headless.sh`)과 가짜 데이터 장면만 거쳤습니다. 아래를 손으로 처음 확인합니다.

| 순서 | 할 일 | 보여야 하는 것 |
|---|---|---|
| 1 | [마감 시작] | 위쪽에 "마감 n", 서비스 정지 표시. [실사 열기]는 "기다리는 운반 건"과 까닭 글을 보임 |
| 2 | 대기 목록 | 나뉜 주문의 남은 건과 로봇 없는 재배정 대기는 목록에만 있고 막지 않음. 진행 중 운반 건은 막는 까닭으로 보임 |
| 3 | [실사 열기] | 정지 반영 뒤 10초 동안은 "늦은 보고를 기다리는 중(n초)"(n은 남은 초), 지나면 열림 |
| 4 | 실사 입력 표에 수량 · 사유 입력 후 [저장] | "센 값 저장됨". 장부 수량은 보이지 않음. 새로고침해도 입력이 되살아남. 수량을 손대지 않은 줄의 저장된 값이 지워지지 않음 |
| 5 | 차이 상품 3개 이상 | 재실사 권고 글(막지는 않음) |
| 6 | [확정] | 막는 알림이 있으면 알림 처리 창(사유 `이미 센 수량에 반영됨` · `재고에 영향 없음`)이 뜨고, 고른 뒤 확정됨. 끝나면 "마감을 마쳤습니다" |
| 7 | [마감 취소] | 메모를 묻는 창(비워도 됨), "마감을 취소했습니다" |
| 8 | 마감 중 위쪽 작업 모드 버튼 | 둘 다 꺼짐, 누를 수 없고 "마감 중이라 할 수 없습니다." |
| 9 | 시험 모드 서버 | [마감 시작]이 꺼지고 "시험 모드에서는 마감하지 않습니다" |

화면을 새로 열거나 브리지를 다시 켠 뒤에도 같은 마감 단계와 입력이 보여야 합니다(스냅샷 복원).

## 설계 · 계획

- 설계: [`docs/superpowers/specs/2026-11-25-bridge-slice1-design.md`](../../docs/superpowers/specs/2026-11-25-bridge-slice1-design.md)
- 관리 명령(#5) 설계: [`docs/superpowers/specs/2026-12-02-sprint5-admin-commands-design.md`](../../docs/superpowers/specs/2026-12-02-sprint5-admin-commands-design.md)
- 계획: [`docs/superpowers/plans/2026-11-25-bridge-slice1.md`](../../docs/superpowers/plans/2026-11-25-bridge-slice1.md)
- 주문 DB: [`design/db/README.md`](../../design/db/README.md)

## 화면 (고객 · 관리자 주문 화면)

- 파일 위치: `pc/service_bridge/service_bridge/web/static/` (`common/` 공용 모듈 · `customer/` 고객 주문 · `admin/` 관리자 상태 · `test/` 시험 페이지 · `img/` 상품 그림). 설계는 [`docs/superpowers/specs/2026-11-26-order-screens-design.md`](../../docs/superpowers/specs/2026-11-26-order-screens-design.md)입니다.
- 관리자 화면(`static/admin`) 위쪽 모드 표시 옆에 central 단계(연결 중 · 주문판 갱신 중 · 실행 중 · 연결 안 됨)를 보입니다. 브리지가 받은 `/central/state`를 WS `work_state`로 전합니다.
- 가짜 데이터로 띄우기 (서버 없이, `static/` 폴더를 그대로 웹 뿌리로 씀):

```bash
python3 -m http.server 8765 -d pc/service_bridge/service_bridge/web/static
```

| 주소 | 내용 |
|---|---|
| `http://localhost:8765/customer/?demo=normal` | 고객 주문 화면 (가짜 데이터) |
| `http://localhost:8765/admin/?demo=normal` | 관리자 상태 화면 (가짜 데이터) |
| `http://localhost:8765/test/` | 순수 함수 시험 페이지 (`결과: 통과 N · 실패 0`) |

- 시험 페이지를 headless chromium으로 한 번에 돌리기: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` (실패 0이면 종료 코드 0).
  - 위 명령은 모두 저장소 루트에서 실행합니다.
  - `run_headless.sh`는 `/snap/bin/chromium`이 있어야 돕니다.
- 장면 이름 (`?demo=<이름>`): `normal` · `stock` · `busy` · `maintenance` · `reconnect` · `race` · `many` · `held` · `recovery`.
  - 고객 화면은 일곱 장면을 모두 씁니다.
  - 관리자 화면은 `normal` · `maintenance` · `reconnect` · `many` · `held`(보류 카드 · 관리 명령 버튼 흐름 · 알림 목록. 결과 모름이 되면 알림 `COMMAND_UNCONFIRMED`가 뜸) · `recovery`(fleet 재시작 뒤 떨어진 보류 버튼 · 바구니 확인 대기 Pode [다시 투입])만 씁니다. 나머지는 `normal`로 떨어집니다.
- 실제 서버 주소: `http://localhost:8000/customer/?account=<account_id 숫자>` (관리자는 `/admin/`). 브리지의 웹이 `static/`을 `/`에 마운트해 내줍니다(N-07). `/`는 고객 화면으로 넘어갑니다.
