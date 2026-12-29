# 주문-운영 시스템 개요 (AI용)

- 기준 커밋: `4b676099` (dev) · 작성 2026-12-27
- **원본이 아님** — 이 문서와 원본 문서 · 코드가 충돌하면 원본과 코드를 따른다(코드 > 최신 설계 · 안내 > 낡은 설계). 구현을 설명할 때는 지금 코드를, 바꿀 것을 검토할 때는 결정 상태(`docs/설계/서비스_브리지_기술_조사.md` 7장 · `docs/설계/설계_검토_사항.md`)를 먼저 본다. 표에 "확정"과 메모의 "정정 제안"이 함께 있으면 둘을 구분해 적는다.
- 형제 문서: [서비스 브리지 개요 (AI용)](서비스_브리지_개요_AI.md) · [시험 모드 개요 (AI용)](시험_모드_개요_AI.md) · 사람용 슬라이드 [주문_운영_시스템_개요.html](주문_운영_시스템_개요.html)

## 0. 이 문서로 할 수 있는 일

- **범위:** 업무 흐름(주문 접수 → 바구니 나누기 → central → fleet → 담기 · 출고), 운반 건 · 주문 상태와 손님 · 관리자 말, 재고 · 원장 · 마감, 알림과 관리자 조치(보류 · 일시 중지 · 격리), 작업 모드(RUN/PAUSE), 비상정지, 재시작 때 업무 상태의 운명, 고래밥(RL) 갈래.
- **범위 밖 → 다른 문서:** 브리지 안의 변환 · 트랜잭션 · 재시도 · 세대 번호 · `ws_event` 전달은 [서비스 브리지 개요](서비스_브리지_개요_AI.md). 정상 ↔ 시험 전환 · DB 복제 · 강제 입력 · 발전 방향은 [시험 모드 개요](시험_모드_개요_AI.md). fleet 재시작 복구 자세히는 `docs/주행_관제_재시작_복구_AI_작업기록.md`.
- **모드 셋 구분(세 문서 같은 문장):** 운영 모드(`NORMAL`/`TEST`, 브리지가 원본이고 `/system/mode`로 알림, 쓰는 DB를 바꿈 → [시험 모드 개요](시험_모드_개요_AI.md)), 작업 모드(`RUN`/`PAUSE`, DB `run_state`, [작업 시작]/[서비스 정지]로 새 배정을 열고 닫음 → [주문-운영 개요](주문_운영_시스템_개요_AI.md)), 고래밥(RL) 운영(fleet 매개변수 `stand_enabled` → `docs/RL_운영_실행_안내.md`)은 서로 다른 값이다. 비상정지는 모드가 아니다.
- **낡음 확인:** `git log 4b676099..HEAD --stat -- pc/service_bridge/service_bridge/core pc/service_bridge/service_bridge/web/static pc/central pc/fleet_core/fleet_core/orders pc/fleet_manager design/db interfaces/fleet_interfaces/contract.yaml` 에 걸리는 변경이 있으면 해당 절을 다시 확인.

## 1. 작업별 바로가기

| 고치려는 것 | 파일 · 함수 | 함께 고칠 것 | 리뷰 · 협의 필요 | 시험 |
|---|---|---|---|---|
| 접수 검사 · 바구니 나누기 | `core/intake.py` `place_order` · `_place` · `split_trips` | 주문 DB 설계 5.x, `app_setting`(`basket_capacity` · `max_order_items`) | 없음(주문 코어 담당) | 브리지 pytest `test_intake*` |
| 운반 건 허용 전이 | `core/transitions.py` `_ALLOWED` · `rejection` | SB-03(브리지 기술 조사 7장), 주문 DB 설계 5절, 대역(fake_fleet)도 같은 함수 | SB-03 확정 항목 변경 = 사용자 결정 | 브리지 pytest `test_transitions` |
| 주문 상태 요약 · 손님 말 | `core/transitions.py` `order_summary`, `core/customer.py` `STATUS_TEXT` | `web/static/common/words.js` `PROGRESS_STEPS` · `ADMIN_STATUS` · `adminColumn` | 없음 | pytest + 화면 시험 `web/static/test/run_headless.sh` |
| 재고 · 가용 · 출고 차감 | `core/stock.py` `available` · `ship_stock` · `outbound` · `inbound` | `design/db/order_db_extra.sql` 원장 트리거, SB-05 잠금 순서 | 없음 | 브리지 pytest `test_stock*` |
| 마감 | `core/close.py`, `core/close_view.py` | `docs/설계/백엔드_검토_목록.md`의 U7 · U9(열림) | 열린 항목은 사용자에게 | 브리지 pytest |
| 관리 명령 · 버튼 추가 | `core/admin_commands.py` `COMMANDS`, `core/hold_buttons.py`, `ros/command_sender.py`, `words.js` `COMMAND_LABEL` · `CONFIRM_TEXT` · `REJECT_GUIDE` | DB CHECK(`admin_action.action`) 마이그레이션, 명세 3.1, contract | contract 변경은 명세 · 통신 규칙과 같은 커밋 | pytest + `hold_buttons_cases.json`(파이썬 · 화면 공유) |
| 알림 종류 | `core/fleet_events.py` `ALERT_CODES`, `words.js` `ALERT_CODE_TEXT` | contract 사건 코드, 명세 | fleet 쪽 코드면 fleet 리뷰 | pytest |
| 작업 모드 | `core/run_mode.py` `set_run_mode`, `ros/run_mode_sender.py` | central `set_run_mode`, words.js `RUN_MODE_BUTTON` | 없음 | pytest, `colcon test --packages-select central` |
| 비상정지 처리(브리지 쪽) | `core/estop.py`, `admin/app.js` `onEstopClick` · `onEstopReleaseClick` | `pc/estop`, fleet `orchestrator.on_estop` | 비상정지 담당: **확인 필요** | pytest, `pc/estop/test` |
| 담기 · 출고 · 교환 판단(fleet 주문 코어) | `pc/fleet_core/fleet_core/orders/orchestrator.py` | fleet_manager 노드 | **fleet 파일은 박정욱 님 PR 리뷰** | `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q` |
| central 주문판 | `pc/central/central/board.py` · `lifecycle.py` · `central_node.py` | contract, 명세 | 없음(사용자 담당) | `colcon test --packages-select central` |

(경로 앞 `core/` · `ros/` · `web/`은 `pc/service_bridge/service_bridge/` 아래.)

## 2. 구성요소

| 이름(사람용 말) | 경로 | 책임 | 하지 않는 일 |
|---|---|---|---|
| 손님 · 관리자 화면 | `pc/service_bridge/service_bridge/web/static/{customer,admin,common}` | 화면, 화면 말(`common/words.js`) | 판단(상태 결정은 서버) |
| 서비스 브리지 | `pc/service_bridge` | 접수, DB 유일한 쓰기 주인, 관리자 API, fleet 보고 서버 | 로봇에 직접 명령 |
| 주문 DB | `design/db` (`order_db.sql` · `order_db_extra.sql` · `migrate/`) | 원본 저장, 원장 트리거, `ws_event` 트리거 | — |
| 주문 처리 (central) | `pc/central/central/{central_node,board,lifecycle}.py` | 메모리 주문판(`/central/orders` 발행), `SubmitTrip` · `ReportOrder` · `SetRunMode` 서버 | DB 없음, 로봇 명령 없음(IR-56) |
| 주행 관제 (fleet) | `pc/fleet_manager/fleet_manager/*`, `pc/fleet_core/fleet_core/orders/*` | 배정, 이동 · 담기 · 교환 지시, 브리지에 보고(`report_queue.py`) | DB 접근 없음 |
| 로봇 | `pode/`, `arm/` | Pode ×3(`pode1~3`), 담는 팔 ×2(`arm_left` · `arm_right`), 출고 팔 ×1(`arm_ship`), 세우기 노드 `arm/arm_stand_box` | — |
| 비상정지 장치 | `pc/estop` (`estop_node.py`, `http_api.py`) | 정지 발행, 해제 | 담당: 확인 필요 |
| 운영 화면 | `tools/ops` | 관제 PC에서 DB · 브리지 · central · fleet 컨테이너 켜고 끄기 | **관리자 화면(`/admin/`)과 다른 것** |

담당자: 주문 코어 · central · 브리지 · DB는 사용자, fleet 팔 · sim · 도킹은 박정욱 님(PR 리뷰), 팔 노드는 각 팔 담당(사용자 메모리 기준, 저장소 원본 없음 → 필요하면 사용자에게 확인).

## 3. 진입점

- 실행: 브리지 `python -m service_bridge.main --ros-args -p mode:=NORMAL`(가상환경, `ros2 run` 아님. `mode`는 기본값 없는 필수 매개변수라 빠지면 켜지지 않음, `ros/bridge_node.py` `_read_mode`. 관리자 화면 비상정지 버튼을 쓰려면 `-p estop_url:=...`도. 명령은 `pc/service_bridge/README.md`), central `ros2 run central central`, fleet은 `docker/fleet/README.md` · 운영 화면.
- HTTP(브리지 `web/app.py`): `POST /api/orders`(손님 주문, `Idempotency-Key`), `POST /api/admin/commands/{command}`, `POST /api/admin/run_mode`, `POST /api/admin/system_mode`(+`/cancel`), `/api/admin/close*`, `/api/admin/stock/{inbound,outbound,available,ledger}`, `GET /api/snapshot`, WS `/ws/admin` · `/ws/customer`. 본문 · 오류는 `docs/설계/인터페이스_명세.md` 3.1.
- 비상정지 누름: 관리자 화면이 브라우저에서 `estop_url`(브리지 파라미터)로 직접 HTTP(브리지 안 거침). 해제는 `POST /api/admin/commands/estop_release` → 브리지 → `/safety/release`.
- ROS: 브리지 → central `submit_trip` · `set_run_mode`; central → fleet `/central/orders`(주문판, 1초마다 + 바뀔 때); fleet → 브리지 `/bridge/hello` · `report_trip` · `report_command` · `report_event` · `list_open_trips`; central → 브리지 `list_board_trips`; fleet → central `report_order`. 이름 · 타입 · QoS 원본은 `interfaces/fleet_interfaces/contract.yaml`.

## 4. 흐름별 호출 경로

1. **접수:** (손님 거절 때도 `alert`에 `LOW_STOCK` 한 줄은 남는다 — "아무것도 안 적음"은 주문 · 운반 건 기준)
    `web/app.py post_order` → `core/intake.place_order` → 한 트랜잭션(자문 잠금 7001 공유 → 같은 키 확인 → 계정 · 상품 · 품목 합 → `orders`/`trip`/`trip_item`/`trip_dispatch`/이력 → 상품 잠금 7003 → 가용 검사). 재고 부족 → `_Rollback`으로 전부 되돌림 + `_count_low_stock`이 `LOW_STOCK` 알림(별도 트랜잭션, 거절 횟수 누적) → 422 `OUT_OF_STOCK`. 같은 키 같은 본문 → 처음 답, 다른 본문 → 409.
2. **나누기:** `split_trips` — 요청 품목 순서로 `basket_capacity`까지 채움, 한 상품이 두 건에 걸칠 수 있음. RL 상품(`stand_ids`)은 빼서 일반 건 뒤에 수량만큼 1개짜리 건.
3. **넘기기:** `ros/dispatcher.py` + `core/dispatch.py` — 확정 답 없는 가장 이른 건 하나씩, RL 건은 같은 주문 일반 건이 끝날 때까지 뷰 `v_rl_trip_held`로 제외. central이 `RUNNING`이고 3초 안에 받은 값일 때만(`core/central_watch.py`). 자세히는 브리지 개요.
4. **배정 · 실행:** central 주문판 → fleet 주문 코어(`orchestrator.py`)가 Pode 배정 → 작업대에서 담기 → 출고대에서 출고 팔이 교환. 끝 판정은 찬 바구니를 뺀 때: 못 담음 · 강제 종료 · 강제 처리가 있으면 `PARTIAL`, 아니면 `SHIPPED`.
5. **보고:** fleet `report_queue.py` → `/bridge/report_trip` → `core/reports.apply_report`(세대 → 번호 → 값 → 전이 검사, `rejection`) → DB 반영 → `accepted=true`(중복 `DUPLICATE` · 늦은 보고 `LATE_REPORT`도 다시 보내지 않게 `accepted=true`로 답함 — `accepted`만으로 DB 상태가 바뀌었다고 판단하지 말고 `rejection`을 볼 것, IR-24) → 그 뒤에야 끝 상태 · `HELD`를 central `report_order`로(F-10). central `board.report`는 끝 상태면 주문판에서 빼고 `HELD`는 남겨 표시.
6. **출고 재고:** `apply_report`가 `SHIPPED` · `PARTIAL`로 바뀔 때만 `stock.ship_stock` → 원장 `SHIP` 줄(건 · 상품당 한 번, 모자라면 0까지 + `NEGATIVE_STOCK`).
7. **알림:** fleet WARN 이상 사건 → `/bridge/report_event` → `core/fleet_events.apply_event`(`ALERT_CODES`만 알림 줄). 관리자 화면에 알림을 직접 닫는 버튼은 없음(Q-08 열림). 대신 일부는 조건이 풀리면 자동으로 닫힌다: `DISPATCH_STALLED`(central 확정 답 · central 재시작, `core/dispatch.py` · `core/central_watch.py`), `ARM_RESTARTED`([복구] 받아들임, `core/resume_arm.py`), `SWAP_FAILED`([수동 출고 완료] 받아들임), 고래밥 `ARM_ERROR`([RL 바구니 준비] 받아들임, `core/commands.py`), 마감 확인 때 막는 알림(사유를 골라 닫음, `core/close.py`). 일반 출고 팔 고장 등 나머지는 열린 채 남는다.
8. **관리자 조치:** 버튼 → `POST /api/admin/commands/{command}` → `admin_action` 기록 → `ros/command_sender` → fleet → `report_command`로 최종 결과. 떨어진 보류의 버튼은 `core/hold_buttons.hold_buttons`(화면 `admin/state.js holdButtons`와 같은 표).
9. **작업 모드:** `core/run_mode.set_run_mode` → `ros/run_mode_sender` → central `set_run_mode` → 주문판 `run_mode`. `PAUSE`면 배정된 건은 마치고 새 배정 없음, 손님 주문 503 `SERVICE_PAUSED`("운영 준비 중입니다.").
10. **비상정지:** 장치 정지 발행(로봇 · fleet `estop_block.py` · 브리지가 함께 구독) → 브리지 `core/estop`이 작업 모드 `PAUSE` + `admin_action` `ESTOP` 기록, 비상정지 중 · 모름이면 [작업 시작] 409 → fleet `orchestrator.on_estop`이 진행 건을 `_judge_estop`으로 로봇에서 떨어진 `HELD(ESTOP)`로 보고, RL 세우기 작업 취소. 정리 버튼은 비상정지 중 거절(`ESTOP`). 해제 뒤에도 `PAUSE` 유지.

## 5. 상태와 불변식

- 운반 건 상태 9개(`transitions.STATUSES`), 진행 중 `ACTIVE` 4개, 끝 `TERMINAL` 3개. 화면 말은 `words.js ADMIN_STATUS`, 손님 말은 `customer.STATUS_TEXT`(보류 · 일시 중지도 "준비 중", RL만 남으면 "RL 상품 준비 중"). 표는 옮기지 않음 — 원본을 볼 것.
- 보류 사유 4종: `ROBOT_FAULT` · `ARM_FAULT` · `FLEET_RESTART` · `ESTOP`(명세 2.x). 떨어진 보류 = `HELD` 이면서 revived 또는 사유 `ROBOT_FAULT`/`ESTOP`.
- 상태를 쥔 곳: 업무 상태 · 재고 · 알림 · 명령 = DB(브리지만 씀). central 주문판 = 메모리(재시작 시 `list_board_trips`로 다시 세움). fleet 로봇 · 주문 기억 = 메모리(재시작 시 브리지 `hello.py _hold_active`: 배정됨 → 접수됨, 담는 중 · 로봇 있는 일시 중지 · 운반 중 → `HELD(FLEET_RESTART)`, 로봇 없는 일시 중지 그대로). 브리지 재시작: 보낼 운반 건은 DB에서 이어 보냄, 보내기 창이 지난 관리 명령은 결과 모름, 진행 중 모드 전환은 사라짐.

불변식:
1. DB에 쓰는 프로세스는 브리지 하나.
2. 재고(`product.stock_qty`)는 원장(`stock_ledger`) INSERT 트리거로만 바뀌고 원장 줄은 고치거나 지우지 않음. 종류: `INBOUND` · `OUTBOUND` · `SHIP` · `CLOSE_ADJUST` · `SPOT_ADJUST`.
3. 가용 = `stock_qty` − 끝나지 않은 운반 건의 (`qty_ordered` − `qty_missing`). 접수 · 반출은 가용으로 판단, 재고 차감은 출고 끝날 때.
4. 끝 상태에서 나가는 전이 없음. `TRANSPORTING`에서는 `SHIPPED` · `PARTIAL` · `HELD`만. `HELD → CANCELLED`는 `OPERATOR_ABORT`만(개발자 강제 종료), `HELD → FILLING_PAUSE`는 로봇 빈 값만.
5. 잠금 순서 SB-05: `bridge_session` → 7001 → `orders` → `trip` → 원장(상품 7003).
6. 끝 상태 · `HELD`의 `ReportOrder`는 브리지 `accepted=true` 뒤에만.
7. 해제는 다시 움직이게 하지 않음: 다시 배정은 [작업 시작]만.
8. 끝나지 않은 보류 건이 있는 Pode의 [다시 투입]은 거절(`REJECT_GUIDE` 첫 줄, 화면은 `REINSTATE_HOLD_NOTE`로 버튼 끔).

## 6. 결정 번호와 상태

| 번호 | 한 줄 | 상태 | 원본 |
|---|---|---|---|
| SB-01 | 늦은 보고 = 다른 세대 또는 번호 큰 비허용 전이 → `LATE_REPORT` | 확정(12-10 변경) | `docs/설계/서비스_브리지_기술_조사.md` 7장 |
| SB-02 | 끝 보고 accepted 뒤 `ReportOrder` | 제안(현행 유지) | 같은 문서 |
| SB-03 | 허용 전이 표 | 확정(12-05 · 08 · 09 변경) | 같은 문서, `transitions.py` |
| SB-04 · 05 | `trip_dispatch` · 잠금 순서 | 확정 | 같은 문서 |
| SB-06 | central 응답 기억 · 재시작 | 표는 "확정(11-24)", **11-28 정정 제안(메모)대로 구현됨** | 같은 문서 7장 SB-06 메모 |
| SB-13 | central 주문판 복구 목록(`list_board_trips`) | 표는 미룸, **메모: 제안 구현됨**(SB-06 정정과 함께 결정) | 같은 문서 7장 SB-13 메모 |
| SB-14 | 사용자 취소 | 미룸 — 손님 취소 기능 없음 | 같은 문서 |
| SB-17 | 관리 명령 `request_id` · 보내기 창 15초 | 결정(12-02) | 같은 문서 |
| Q-08 | 알림 화면 방식(쌓기 · 닫기) | 열림 | `docs/설계/백엔드_검토_목록.md` |
| D-14 | 결품 취소 사유 `NOTHING_TO_FILL` | 열림 | 같은 목록 |
| U7 · U9 | 마감 경고 기준 · 주기 | 열림 | 같은 목록 |

"열림"은 짐작해 구현하지 말고 사용자에게 묻는다(CLAUDE.md).

## 7. 흔한 함정

- `ifp_test`는 **운영 DB**이고, 시험 모드 DB는 `ifp_mode_test`다.
- 명령마다 지우는 대상이 다르다. 브리지 pytest(`conftest.py`)는 `IFP_PG_DSN`으로 접속해 임시 DB `sb_tmpl`과 시험별 `t_…`만 만들고 지운다. `setup_db`(`tools/setup_db.py`)는 `IPONIC_DB_DSN`이 가리키는 DB를, 이름이 `_test`로 끝나면 지우고 다시 만든다 → 운영 DB `ifp_test`도 통과한다. `IPONIC_DB_DSN=service=ifp_test`로 `setup_db`를 돌리지 말 것. 브리지 pytest는 `IFP_PG_DSN`(예 `service=ifp_test_admin`)을 쓰므로 그 DSN이 무엇을 가리키는지 먼저 확인.
- "주문"과 "운반 건"은 다르다. fleet · central 메시지의 `order_id` 칸 값은 `trip_id`다. central 주문판 상태 철자는 `CANCELED`(DB는 `CANCELLED`).
- "관리자 화면"(`/admin/`)과 "운영 화면"(`tools/ops`)은 다르다.
- 해제하면 다시 움직인다 → 틀림. 해제 · 보류 정리 · [다시 투입] · [작업 시작]은 다른 단계.
- 재고는 접수 때 준다 → 틀림. 접수는 가용 검사만, 차감은 `SHIPPED` · `PARTIAL` 때.
- [보충 불가](`resume_fill` + `mark_missing`)는 재고를 바꾸지 않는다. 보낸 뒤 화면이 반출 창(`openOutbound`, 머리 `OUTBOUND_TEXT.headTrip`)을 이어 열어 실제로 없는 수를 빼거나 [건너뛰기]를 고르게 한다. 결과는 작업대 대기면 남은 것을 마저 담고(`MARK_MISSING_TEXT.rest`), 재배정 대기(Pode 풀림)면 다시 배정해 담는다(`again`).
- [복구](`resume_arm`)는 팔 앱이 다시 켜져 담기가 기다릴 때(`ARM_RESTARTED` 알림)만 받는다. 일시정지만 푸는 용도 아님(명세 3.1).
- [수동 출고 완료]는 출고 팔 고장 · 락 풀림 · 교환 실패 때만(`REJECT_GUIDE`).
- `pc/central/README.md`의 "fleet은 NOT_READY에 다시 보내지 않고 … 5회차에서" 문장, 11-25 접수 설계의 "하지 않는 것", 기능 목록 CSV의 옛 날짜 메모는 낡았을 수 있음 — 코드로 확인.
- 로그인 없음: 주소의 `?account=`를 믿는 수준. 보안 기능처럼 쓰지 말 것.
- 고래밥 실물 집기 · 적재는 미완(`docs/RL_운영_실행_안내.md` 첫 인용, 12-24 기준 `stand_state` `ERROR` `PICK_LOAD_NOT_IMPLEMENTED`, PR #112). 기준 커밋까지 `arm/arm_stand_box`에 그 뒤 병합 없음. 세우기 노드는 비상정지를 직접 받지 않음(같은 문서 2-1).
- 수치(넘기기 응답 2초 · 5번째 실패부터 30초 쉼 · central 3초 · 보내기 창 15초 · 바구니 4 · 최대 8)는 **임시 값**이거나 설정값. 상수 위치: `core/dispatch.py`, `core/central_watch.py`, `app_setting`.

## 8. 시험 명령

| 명령 | 필요한 것 | 지우거나 쓰는 DB | 범위 | 못 보는 것 |
|---|---|---|---|---|
| `~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q` | `IFP_PG_DSN`(시험 관리 접속), ROS 없이 core 대부분 | 임시 DB `sb_tmpl` · `t_…`만 만들고 지움(운영 DB 아님). `IFP_PG_DSN`은 관리 접속(예 `service=ifp_test_admin`) | 접수 · 전이 · 재고 · 명령 · 보고 | 실제 fleet · 로봇 |
| `colcon test --packages-select central` (`~/iponic_ws`에서) | ROS 빌드 | 없음 | 주문판 · lifecycle | 브리지 DB |
| `PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q` | 없음 | 없음 | 주문 코어 판단 | ROS · 실물 |
| `pc/service_bridge/service_bridge/web/static/test/run_headless.sh` | 브라우저 | 없음 | 화면 말 · 버튼 표 | 서버 |
| `tools/sim/run_scenarios.sh <결과 폴더>` | 빌드, 도메인 분리 | 없음(브리지 대역) | 가짜 로봇 시나리오 PASS/FAIL | 진짜 브리지 · DB |

CI pytest는 ROS 없이 돈다: 로컬은 ROS가 source되어 `rclpy` import 누락을 못 잡으니 PR 전 ROS 없는 수집 확인(`docs/CI_안내.md`).

## 9. 확인 못 한 것

- 실행해 확인한 것은 없음(코드 · 문서 읽기만, 화면 모형은 `admin/index.html` 구조와 대조).
- 팔 장애 보류(`ARM_FAULT`, 로봇에 묶인 보류)에서 [일부 출고 강제 처리]와 [장애 처리 완료]의 권장 순서 — 사람용에서는 "둘 다 누름"으로 묶고 순서는 정하지 않음.
- `HELD →` 진행 상태(`ASSIGNED` · `FILLING` · `TRANSPORTING`) 전이가 실제로 쓰이는 경우 — 사람용 상태 그림에서 생략.
- (코드로 확인함) 비상정지 해제 때 바구니 확인 대기가 되는 Pode는 사유 ESTOP인 떨어진 보류의 Pode와 아직 판단 전인 Pode뿐이다(`orchestrator.estop_hold_robots`, 784행). 모든 Pode의 수동 복귀 요건이 아님. 사람용은 "[다시 투입] · 정지로 보류된 Pode만 · 바구니 확인 뒤"로 그림.
- 비상정지 장치 담당자, 비상정지 실물 범위(팔).
- 마감 내부 절차, fleet 교통 층은 깊게 읽지 않음.

## 10. 더 읽을 문서

| 문서 | 언제 |
|---|---|
| `docs/운영_화면_사용_안내.md` | 관제 PC에서 켜고 끄기 · 화면 조작 |
| `docs/설계/인터페이스_명세.md` 2 · 3장 | 상태 · 사유 코드, HTTP 본문, 관리 명령 접수 조건 |
| `docs/설계/서비스_브리지_기술_조사.md` 7장 | SB 결정 상태 |
| `docs/설계/백엔드_검토_목록.md` | 열린 항목 찾기(목록일 뿐, 원본으로 따라감) |
| `docs/superpowers/specs/2026-11-18-order-db-design.md` | 표 · 상태 · 원장 원본 |
| `docs/superpowers/specs/2026-11-27-order-core-fill-ship-design.md` | 담기 · 출고 단계 |
| `docs/superpowers/specs/2026-12-24-rl-order-remaining-design.md`, `docs/RL_운영_실행_안내.md` | 고래밥 갈래 |
| `docs/주행_관제_재시작_복구_안내.md` · `_AI_작업기록.md` | fleet 재시작 복구(원본) |
| `pc/central/README.md`, `pc/service_bridge/README.md` | 실행 · 서비스 목록(낡은 문장 주의) |
| `docs/기능_목록/기능_목록.csv` | 기능 번호 뜻(요구와 구현은 다를 수 있음) |
