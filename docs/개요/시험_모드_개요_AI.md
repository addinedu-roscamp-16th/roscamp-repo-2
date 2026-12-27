# 시험 모드 개요 (AI용)

- 기준: 커밋 `4b676099`(dev), 2026-12-27
- **원본이 아님.** 길 안내용 요약이다. 이 문서와 원본 문서 · 코드가 다르면 원본과 코드를 따른다. 구현을 설명할 때는 지금 코드를, 바꿀 것을 검토할 때는 결정 상태(`docs/설계/서비스_브리지_기술_조사.md` 7장 · `docs/설계/설계_검토_사항.md`)를 먼저 본다. 표에 "확정"과 메모의 "정정 제안"이 함께 있으면 둘을 구분해 적는다.
- 형제 문서: [주문_운영_시스템_개요_AI.md](주문_운영_시스템_개요_AI.md) · [서비스_브리지_개요_AI.md](서비스_브리지_개요_AI.md) · 사람용 [시험_모드_개요.html](시험_모드_개요.html)
- 낡음 확인: `git log 4b676099..HEAD --stat -- pc/service_bridge/service_bridge/core/mode_switch.py pc/service_bridge/service_bridge/tools/clone_test_db.py pc/service_bridge/service_bridge/core/admin_commands.py pc/service_bridge/service_bridge/web/app.py pc/fleet_manager/fleet_manager/mode_switch.py pc/fleet_manager/fleet_manager/mode_sync.py pc/central/central/lifecycle.py sim/fake_robots tools/sim docs/시험_모드_실행_안내.md`

## 0. 이 문서로 할 수 있는 일

범위: 정상 운영 ↔ 시험 모드 전환, 시험 모드 DB 복제 · 정리, 시험 주문, 강제 입력(고장 흉내), 가짜 로봇 시나리오, 전환 왕복 확인, 그리고 **발전 방향(전부 제안, 미결정)**.

발전 방향(9-2절, 사람용 8 ~ 16장)은 이 프로젝트를 벗어나 일반화한 이야기다: 설치 엔지니어가 서로 다른 설치 환경 · 연동 서비스에서 장애 대응을 "가정이 아니라 결과로" 확인하는 방향. 이 저장소의 파일은 그 씨앗으로만 적는다.

범위 밖 → 다른 문서:
- 주문 · 운반 건 상태, 재고, 알림 · 관리자 조치, 비상정지, 작업 모드(RUN/PAUSE)의 업무 뜻 → [주문_운영_시스템_개요_AI.md](주문_운영_시스템_개요_AI.md)
- 브리지의 DB 트랜잭션 · 잠금 순서 · 재시도 · 세대(epoch) 검사 · ws_event → [서비스_브리지_개요_AI.md](서비스_브리지_개요_AI.md)
- fleet 재시작 복구 → `docs/주행_관제_재시작_복구_안내.md` · `docs/주행_관제_재시작_복구_AI_작업기록.md` (여기서는 다루지 않음)

모드 셋 구분(세 문서 같은 문장): 운영 모드(`NORMAL`/`TEST`, 브리지가 원본이고 `/system/mode`로 알림, 쓰는 DB를 바꿈 → [시험 모드 개요](시험_모드_개요_AI.md)), 작업 모드(`RUN`/`PAUSE`, DB `run_state`, [작업 시작]/[서비스 정지]로 새 배정을 열고 닫음 → [주문-운영 개요](주문_운영_시스템_개요_AI.md)), 고래밥(RL) 운영(fleet 매개변수 `stand_enabled` → `docs/RL_운영_실행_안내.md`)은 서로 다른 값이다. 비상정지는 모드가 아니다.

**비슷한 것 셋 구분** (이름이 비슷해 가장 자주 섞임)

| 이름 | 무엇 | DB | 로봇 | 시작 방법 |
|---|---|---|---|---|
| 시험 모드 | 돌고 있는 시스템을 관리자 화면에서 TEST로 바꿈. 같은 브리지 · central · fleet | `ifp_mode_test`(운영 DB `ifp_test`를 `clone_test_db`로 복제) | **실물 그대로**(가짜를 붙였으면 가짜) | 관리자 화면 [시험 모드로](DEV), `POST /api/admin/system_mode` |
| pytest 시험 DB | 브리지 단위 · 통합 시험. 시험마다 틀 DB `sb_tmpl`을 복사한 임시 DB `t_xxxxxxxx` | `IFP_PG_DSN`(관리 연결, `service=ifp_test_admin`)으로 만들고 지움 | 없음(ROS 시험은 개인 도메인) | `pytest` (`pc/service_bridge/test/conftest.py`) |
| 가상 시나리오 | 가짜 로봇 + **DB 없는 브리지 대역**(`board_trips_stub`)으로 yaml 시나리오를 돌려 PASS/FAIL | 없음 | 가짜 로봇(`sim/fake_robots`) | `tools/sim/run_scenarios.sh <결과 폴더> [-- 이름...]` |

"지금 있는 것"을 적을 때 범위를 나눈다: **웹 시험 모드(실제 브리지 · 장부 · 로봇 경로)**에는 상황 · 나와야 할 결과 양식, 차례 자동 실행, 통과/실패 판정이 없다(강제 입력을 손으로 넣고 사람이 화면 · 장부를 봄). **가상 시나리오**에는 셋의 씨앗이 이미 있다: yaml `faults`(시각을 정해 자동 주입) · `expect`, `judge.py` `ScenarioJudge`, `run_scenarios.sh`의 PASS/FAIL. 전환 쪽에는 `switch_roundtrip_judge.py`가 있다. 사람용 6 · 16장이 이 구분을 따른다.

세 길은 **서로 이어져 있지 않다.** 시나리오 yaml의 `faults`/`expect`는 웹 시험 모드에서 읽지 않고, 시험 모드의 강제 입력 결과는 자동 판정되지 않는다.

## 1. 작업별 바로가기

| 고치려는 것 | 파일 · 함수 | 함께 고칠 것 | 시험 | 리뷰 · 협의 필요 |
|---|---|---|---|---|
| 전환 단계 · 완료 판정 · 60초 빠진 쪽 | `pc/service_bridge/service_bridge/core/mode_switch.py` `ModeSwitcher.begin` · `step` · `_do_switch` · `_confirm` · `on_mode_switched` | 설계 2장 · 3-3, 실행 안내 5절 `missing=` 표 | `test/test_mode_switch.py`, `service_bridge/tools/switch_roundtrip.py` | 사용자(브리지 담당) |
| 진입 · 해제 마감(C-13b) | `mode_switch.py` `entry_close_slot` · `exit_close_slot`(지금 `NotImplementedError`) | 마감 설계 5장 · 9-2, 실행 안내 7절 끝 줄 | `test_mode_switch.py` | 사용자 확정 필요(로드맵상 8회차로 옮김, 상태 확인 필요) |
| 전환 요청 API · 권한 | `web/app.py` `post_system_mode` · `post_system_mode_cancel` | 명세 3.1, IR-91 | 브리지 웹 시험 | contract 변경이면 명세 · 통신 규칙과 같은 커밋 |
| 시험 DB 복제 · 정리 | `service_bridge/tools/clone_test_db.py` `main` · `close_trips` | 실행 안내 2절 · 4절 | `test/test_clone_test_db.py` | — |
| 시험 주문 | `service_bridge/tools/prepare_test_orders.py` | 실행 안내 2절 ② | 해당 시험 | — |
| 강제 입력 키 · 값 규칙 | `core/admin_commands.py` `_FORCE_ROWS` · `check_force`, 사례 파일 `web/static/test/force_keys_cases.json`(화면도 읽음) | 명세 4.4 끝 "강제 입력 키" 표, fleet `fleet_manager/admin.py`, 로봇 쪽(`pode/pode_fsm/pode_fsm/admin.py`, 가짜 `sim/fake_robots/fake_robots/fake_admin.py` · `fake_arm_node.py`) | 브리지 pytest, `web/static/test/words.test.js` | fleet · 로봇 파일은 박정욱 님 PR 리뷰. Phody는 신초희 님, Phony는 채정민 님 |
| 시험 API 막기(404/403/409) | `web/app.py` `_test_mode_only` · `_place_test` · `post_test_force` · `post_test_charge_end` | 설계 3-6 | 브리지 웹 시험 | — |
| 시험 화면 글 | `web/static/common/words.js`(`FORCE_KEY_TEXT`, `TEST_BUTTON_LABEL`, `SWITCH_BUTTON_LABEL`, `TEST_BANNER_TEXT`), `admin/state.js` 시험 화면 절 | `words.test.js` | `web/static/test/run_headless.sh` | — |
| 가상 시나리오 추가 · 판정 | `sim/fake_robots/scenarios/*.yaml`, `sim/fake_robots/fake_robots/judge.py` `ScenarioJudge`(판정) · `scenario.py` · `scenario_monitor_node.py`(판정 줄), `tools/sim/run_scenarios.sh` | — | `run_scenarios.sh` | fleet 담당 영역(박정욱 님 PR 리뷰, 확인 필요) |
| 발전 방향 구현 | 아래 9-2절 표. **모두 제안(미결정)**, 코드에 넣기 전에 사용자 확정 | 기능 목록 OMS-21 · SCR-17 · COM-06 (시트 원본, 수정은 사용자에게 요청) | — | 사용자 |

## 2. 구성요소

| 이름 | 경로 | 책임 | 하지 않는 일 |
|---|---|---|---|
| 전환 절차 `ModeSwitcher` | `pc/service_bridge/service_bridge/core/mode_switch.py` | 운영 모드의 원본(P1). 6단계 phase 진행, 전환 상태는 메모리에만(P4) | 재시작 뒤 전환 이어 가기, 진입 · 해제 마감(빈 자리), ROS 호출(포트로 주입) |
| DB 묶음 `DbHolder` | `core/db.py` (`IPONIC_DB_DSN`, `IPONIC_DB_DSN_TEST`) | 모드별 DB 연결 묶음 교체, 같은 DB면 시작 거절 | — |
| 막는 운반 건 | `core/blocking.py` `blocking_trips` · `hard_blocking` | ② 대기 조건(재배정 대기는 뺌) | 자동으로 풀기(P5) |
| 웹 API | `web/app.py` | 전환 · 취소 요청, 시험 API, TEST에서 고객 주문 503 · 마감 409 | — |
| 시험 명령 표 | `core/admin_commands.py` `TEST_COMMANDS` · `_FORCE_ROWS` · `FORCE_KEYS` | 강제 입력 · 충전 끝내기를 일반 `COMMANDS`와 분리 | 로봇이 실제로 따르는지 판단(fleet · 로봇 몫) |
| 복제 도구 | `service_bridge/tools/clone_test_db.py` (주의: 저장소 최상위 `tools/`가 아님) | 운영 DB 덤프 → 시험 DB 재생성 → 정리(진행 건 취소 `OPERATOR_ABORT`, 넘기기 대기 비움, 열린 알림 닫음, 끝나지 않은 관리 명령 UNCONFIRMED, 작업 모드 정지) | 재고 · 원장 변경, 구조 차이 확인 |
| 시험 주문 도구 | `service_bridge/tools/prepare_test_orders.py` | `T-YYYYMMDD-NNNN` 주문, 끝에 정지 | 운영 DB에 넣기(같은 DB면 멈춤) |
| 전환 왕복 도구 | `service_bridge/tools/switch_roundtrip.py` · `switch_roundtrip_judge.py` | NORMAL↔TEST N회, central `SYNCING` 놓침을 OK/MISS/TIMEOUT/REJECTED로 | 로봇 · fleet 판정 |
| central 다시 맞추기 | `pc/central/central/lifecycle.py` · `central_node.py` | `/system/mode` 뒤 `SYNCING → RUNNING`, 주문판 다시 받음 | 모드 저장 |
| fleet 모드 동기 | `pc/fleet_manager/fleet_manager/mode_switch.py` · `mode_sync.py` (`switch_gaps`) · `admin.py` | `MODE_SWITCHED` 보고, TEST가 아니면 강제 입력 `NOT_TEST_MODE` 거절 | — |
| 가짜 로봇 · 판정 | `sim/fake_robots/` (`fake_admin.py`, `fake_arm_node.py`, `pode_goals.py`, `judge.py`, `scenario.py`, `scenario_monitor_node.py`), `scenarios/*.yaml` | 강제 입력 반영, 시나리오 `expect` 판정 | DB · 웹 시험 모드와 연결 |
| 통신 기록 | `pc/fleet_core/fleet_core/common/comm_log.py` (브리지 `ros/*`, fleet `report_queue.py` 등이 씀) | 서비스 호출의 결과 · 걸린 시간을 jsonl로(`comm_log_dir`, 기본 `~/iponic_logs/comm`) | 판정 |

## 3. 진입점

- 브리지 실행: `IPONIC_DB_DSN=service=ifp_test IPONIC_DB_DSN_TEST=service=ifp_mode_test python -m service_bridge.main --ros-args -p mode:=NORMAL` (켤 때 모드 = `mode` 파라미터)
- HTTP
  - `POST /api/admin/system_mode` (202, ①까지 하고 답) · `POST /api/admin/system_mode/cancel` (②에서만). TEST로는 DEV만, NORMAL로는 ADMIN · DEV
  - `POST /api/admin/test/force` · `POST /api/admin/test/charge_end` (TEST가 아니면 404 `UNKNOWN_COMMAND`, DEV 아니면 403 `NOT_DEV`, 전환 중 409 `MODE_SWITCHING`). 결과는 `GET /api/admin/commands/{request_id}`와 WS
  - TEST에서 고객 주문 → 503 `MAINTENANCE`, 마감 → 409 `TEST_MODE`
  - 전환 거절 409 `SWITCH_UNAVAILABLE{reason: NO_TEST_DB | TEST_DB_UNREACHABLE | SAME_DB}`
- 타이머: `BridgeNode` 1초 타이머가 `ModeSwitcher.step`을 부름(`SWITCH_TICK_SEC`)
- ROS: 브리지가 `/system/mode` 발행 → central · fleet. fleet `MODE_SWITCHED` 사건(올린 세대보다 큰 epoch) · `/central/state`로 완료 판정. 강제 입력 `/fleet/force_input`(`ForceInput`)
- 도구: `clone_test_db`, `prepare_test_orders`, `switch_roundtrip`, `ws_watch --admin`, `tools/sim/run_scenarios.sh`

## 4. 흐름별 호출 경로

전환 (phase 순서, 원본: `mode_switch.py` 머리 주석 · 설계 2장)
1. ① `PAUSING`: 웹 `post_system_mode → ModeSwitcher.begin → _begin_tx` (7001 잠금 → run_state 잠금 → 마감 · 전환 확인 → 출발 DB 정지) → 202
2. ② `WAITING`: `step → _read_waiting` 막는 운반 건 0 + central 정지 반영. **시간 제한 없음, [전환 취소]는 여기서만**
3. ③ `ENTRY_CLOSE`: 빈 자리(건너뜀)
4. ④ `SWITCHING`: `_do_switch → _pause_and_bump`(도착 DB 정지 + 세대 올림) → 리스너 교체 → 화면 다시 연결. 실패하면 `_fail` → `missing=["bridge"]`, 다시 시도 없음, 복구는 브리지 재시작
5. ⑤ `EXIT_CLOSE`: 빈 자리(건너뜀)
6. ⑥ `CONFIRMING`: T를 적고 `/system/mode` 발행 → `_confirm`(central `SYNCING→RUNNING`) · `on_mode_switched`(fleet). T부터 `CONFIRM_MISSING_SEC`(60초) 지나면 `missing` 표시
7. 끝: 전환 상태 비움. 작업 모드는 정지 그대로, 관리자가 [작업 시작]

정상 운영으로 돌아온 뒤([작업 시작] 전, 사람 절차): 로봇의 모드와 격리 · 강제 입력 상태를 확인하고, 기존 마감으로 실사한다(③ · ⑤ 마감이 빈 자리라 시험에서 쓴 실물 상품이 운영 DB 재고에 자동 반영되지 않음). 순서는 `docs/시험_모드_실행_안내.md` 6 ~ 7절.

강제 입력: 화면 시험 메뉴 → `post_test_force → _place_test → check_force` → `admin_action` → `CommandSender` → `/fleet/force_input` → fleet `admin.py`(대상 → `ESTOP` → `NOT_TEST_MODE` 순 거절) → 로봇 → `ReportCommand` → 화면. 로봇 거절은 `ROBOT_REJECTED` + detail.

복제(정상 운영 중에만, 사람이 직접. 이전 시험 DB는 지움. [시험 모드로] 버튼은 복제하지 않고 준비된 DB로 바꾸기만 함): `clone_test_db.main` → 대상 확인(같은 DB · 진행 중 마감 · 이름 `ifp_test` · `_test`로 안 끝남 → 멈춤) → 관리 DB로 DROP/CREATE → `IPONIC_PG_EXEC` 안에서 `pg_dump | pg_restore` → 정리 한 트랜잭션.

가상 시나리오: `run_scenarios.sh` → 시나리오마다 도메인 하나(81부터, 93 · 94 피함) → launch(가짜 로봇 + fleet) + `board_trips_stub` → `scenario_monitor_node`가 `expect`와 대조해 `scenario PASS|FAIL ...` 줄을 냄 → 스크립트가 모음.

## 5. 상태와 불변식

상태를 쥔 곳: 전환 상태 = 브리지 메모리(재시작하면 사라지고 켤 때 모드로). 운영 모드 = 브리지 원본, central · fleet은 따름. 강제 값 = 로봇(로봇 줄 `forced` 칸으로 보임, `set_mode(NORMAL)`에서 지움. Phody 강제 `ERROR`는 [복구]로만 풂).

불변식 (설계 1장 P1~P7에서)
1. 모드의 원본은 브리지 하나(P1, IR-73).
2. 출발 · 도착 DB 모두 정지 상태로 전환하고, 끝나도 정지. 배정은 [작업 시작]으로만(P2).
3. 같은 모드로 바꾸기는 아무것도 하지 않음(P3).
4. 전환 상태는 저장하지 않음(P4).
5. 막는 건은 보여 주기만, 자동으로 풀지 않음(P5).
6. 마감과 전환은 같은 잠금(7001)으로 상호 배타(P6).
7. 요청 하나는 처음 읽은 묶음(세대 · 모드 · DB)을 끝까지 씀(P7).
8. 정상 운영에는 시험 API가 없다(404). 시험 명령은 `TEST_COMMANDS`에만 있고 일반 명령 경로는 읽지 않는다.
9. 복제 대상은 `_test`로 끝나야 하고 운영 DB 이름(`ifp_test`)이면 안 된다.

## 6. 결정 번호와 상태

| 번호 | 한 줄 | 상태 | 원본 |
|---|---|---|---|
| COM-06 | 서비스 전체 시험 모드 | 기능 목록(낡은 메모 있음, 7절) | `docs/기능_목록/기능_목록.csv` |
| SCR-16 · SCR-17 | 모드 바꾸기 화면 · 강제 입력 화면 | 구현됨(화면 장면 이름과 실제 키는 다름) | 같은 csv, 설계 3-6 |
| OMS-21 | 모의 주문(시나리오 · 직접 주문) | 시나리오 실행은 미구현. 시험 주문은 명령줄 도구만 | 같은 csv |
| TM-01~07 · TM-13 | 7회차 시험 모드 일감 | 병합됨 | `docs/superpowers/specs/2026-12-16-sprint7-test-mode-design.md` |
| TM-08 | 실물 Pode 강제 입력 반영 | 코드에는 `nav_fail` 사용 경로 있음(`pode_fsm/order_fsm.py` `_take_nav_fail`), **실물 재확인 기록 없음** | `reports/스프린트_7회차/주문-운영-로드맵.md` |
| C-13b | 진입 · 해제 마감 | 빈 자리(`NotImplementedError`) | 같은 로드맵, 마감 설계 |
| Q-29 | [중단]이 받지 않는 보류 건 손 정리 | 결론 2(손 정리 SQL) | `docs/설계/설계_검토_사항.md`, 실행 안내 4절 |
| IR-73 · IR-91 · IR-63 | 모드 원본 · 전환 경로 · `NOT_TEST_MODE` | 통신 규칙 | `docs/설계/통신_규칙.md` |
| 발전 방향 전부 | 9-2절 표 | **제안(미결정)** | 이 문서(원본 없음) |

## 7. 흔한 함정

1. `ifp_test`는 **운영 DB**다. 시험 모드 DB는 `ifp_mode_test`. (`service_bridge/README.md`에도 `ifp_test`를 "시험 DB"라 부르는 줄이 남아 있다.)
2. `setup_db`는 이름이 `_test`로 끝나면 지우고 다시 만든다 → 운영 DB `ifp_test`도 통과해 **지워진다**. `IPONIC_DB_DSN=service=ifp_test`로 `setup_db`를 돌리지 말 것. 브리지 pytest는 `IPONIC_DB_DSN`이 아니라 `IFP_PG_DSN`으로 임시 DB(`sb_tmpl`, `t_xxxxxxxx`)를 만들고 지운다.
3. "시험 모드 = 시뮬레이션"이 아니다. 바뀌는 것은 DB와 시험 기능 허용뿐, 로봇이 실물이면 실제로 움직이고 실제 상품을 쓴다 → 복귀 뒤 마감(실사). 기능 목록 COM-06의 12-01 메모 "5회차 시험 모드는 시뮬레이션만"은 옛 내용.
4. 강제 입력의 '받음'(`ACCEPTED`)은 로봇이 그대로 동작했다는 뜻이 아니다. 12-17 실물 Pode는 받기만 하고 주행은 정상이었다(저장소 밖 로컬 기록). 지금 실물 동작은 확인 못 함 → "실물 고장 주입 가능"이라 쓰지 않는다.
5. 주입 지속 방식이 다르다: `nav_fail`은 n번 쓰면 사라지고, 가짜 출고 팔 `swap_fail`은 해제할 때까지 매번 실패(`fake_arm_node.py`). 화면에서 구분되지 않는다.
6. 복제는 브리지가 시험 모드일 때 돌리면 안 된다(`WITH (FORCE)`로 연결을 끊고 쓰는 중인 시험 DB를 지움). 도구의 이름 검사는 운영 DB 이름(`ifp_test`)만 막으므로, 시험 모드가 쓰는 `ifp_mode_test`는 보호하지 못한다. 막는 장치가 없어 사람이 지킨다(실행 안내 2절).
7. 복제 도구 경로는 `pc/service_bridge/service_bridge/tools/clone_test_db.py`다. 저장소 최상위 `tools/`에는 없다.
8. 진입 · 해제 마감은 자리만 있다. "전환하면 재고를 맞춰 준다"고 쓰지 말 것.
9. 다시 켠 뒤 · [전환 취소] 뒤 [작업 시작]은 기계로 막지 않는다(사람 확인 목록, 실행 안내 6절).
10. 60초는 요청 시각이 아니라 ⑥ 진입 시각 T부터 센다(②는 시간 제한 없음).
11. DEV 확인은 실수 방지 수준이다(로그인 없음, `account_id`를 믿음). 보안 장치로 쓰지 않는다.
12. 가상 시나리오의 `expect`가 PASS여도 웹 시험 모드 · DB 경로를 검증한 것이 아니다(DB 없는 대역).
13. 낡은 문장 주의: DB 설계의 "실사 수량으로 시험 DB를 채움"(지금은 복제), 스토리보드 장면 이름(배터리 · 장애물 · 집기 실패)과 실제 키(`nav_fail` 등) 차이.
14. 가상 시나리오 `force_nav_fail_3`(시작 0초, `nav_fail` 3)은 주문을 싣기 전에 격리되어 보류가 생기지 않는다(`expect` 출고 3 · 격리 1). `force_nav_fail_2`는 재시도 한도(2) 안이라 격리 0. "운반 중 이동 실패 → 보류"를 보려면 주입 시점을 주문을 실은 뒤로 잡아야 하며, 그런 시나리오는 아직 없다(사람용 11장 카드는 제안).

## 8. 시험 명령

| 명령 | 필요한 것 | 지우거나 쓰는 DB | 범위 | 못 보는 것 |
|---|---|---|---|---|
| `python -m pytest pc/service_bridge/test/test_mode_switch.py pc/service_bridge/test/test_clone_test_db.py pc/service_bridge/test/test_switch_roundtrip.py` | `IFP_PG_DSN=service=ifp_test_admin` | 임시 DB `sb_tmpl` · `t_xxxxxxxx`를 만들고 지움(운영 DB 아님) | 전환 단계 · 복제 · 왕복 판정 | 실제 central · fleet · 로봇 |
| `python -m service_bridge.tools.clone_test_db` (**정상 운영 중에만**, 이전 시험 DB 지움) | 관리 계정, `IPONIC_DB_DSN`(원본) · `IPONIC_DB_DSN_TEST`(대상), `IPONIC_PG_EXEC` 컨테이너 | **`ifp_mode_test`를 지우고 다시 만듦**, 원본은 읽기만 | 시험 전마다 | 구조 차이 |
| `python -m service_bridge.tools.prepare_test_orders --account <id> --items 코드:수` | 두 DSN | `ifp_mode_test`에 주문 쓰고 정지 | 시험 주문 | — |
| `python -m service_bridge.tools.switch_roundtrip --account <DEV> [--rounds 20]` | 돌고 있는 브리지(두 DB, NORMAL) · central · ROS 환경 | 두 DB에 정지 기록(전환마다) | central `SYNCING` 놓침 | fleet · 로봇 완료 |
| `tools/sim/run_scenarios.sh <결과 폴더> -- force_nav_fail_2` | 빌드(`fleet_manager fake_robots iponic_bringup service_bridge`), 도메인 81~ | 없음 | 가짜 로봇 고장 시나리오 PASS/FAIL | DB · 웹 · 실물 |
| `python -m service_bridge.tools.setup_db` | `IPONIC_DB_DSN` | **그 DB를 지움.** 예행 대안에서 `service=ifp_mode_test`로만 | — | 7절 2 참고 |

## 9. 확인 못 한 것 · 남은 일

### 9-1. 확인 못 한 것

- 실물 Pode에서 `nav_fail` · `ERROR`가 지금 실제 동작으로 이어지는지(12-17 뒤 기록 없음). 실물 Phody · Phony의 강제 입력 반영 범위도 같다.
- 진입 · 해제 마감(C-13b)의 8회차 진행 상태(기준 커밋에서는 빈 자리).
- 가상 시나리오 파일 · 판정 코드의 담당자(fleet 담당으로 추정, 출처 없음).
- 12-23의 "결과 모름 → SHIPPED"가 설계 의도인지.
- 실행해 확인한 것은 없다(코드 · 문서 읽기만).

### 9-2. 발전 방향 (전부 제안, 미결정)

목표 문장(사용자 생각을 풀어 씀): **설치 엔지니어가 서로 다른 설치 환경에서 장애 대응을 "가정이 아니라 결과로" 확인할 수 있게 한다.** 현장 정보 · 장애 시나리오를 정의하고, 현장에서 일으켜 시험하고, 합격 기준과 증거로 평가해 설치 결과 보고서로 넘기며, 설치 뒤에도 같은 묶음을 되풀이한다. 이 프로젝트 밖으로 일반화한 이야기이고, 일정 · 담당은 정해지지 않았다. 특정 제품 · 표준을 전제하지 않는다.

| 축 | 무엇 | 이 저장소의 씨앗(파일) | 필요한 것 | 확정 여부 |
|---|---|---|---|---|
| 현장 정보 정의 | 현장마다 다른 것을 한 장에: 설치 환경(망 · PC 배치 · 로봇 수와 종류 · 매장 배치 · 비상정지 장치 자리), 연동 서비스(매장 재고 · 결제 · 주문 채널 · 알림 받는 곳), 설정값(제한 시간 · 재시도 횟수 · 배터리 기준, 실측값과 나란히). 어떤 시나리오를 돌릴지 고르는 입력 | `docs/시험_모드_실행_안내.md`의 확인 목록, `pc/fleet_core/fleet_core/data/fleet_params.yaml` · `fleet_params_real.yaml`(기본 ↔ 실물 설정 차이), 운영 화면 실행 구성(`tools/ops/README.md`) | 현장 정보 양식, 설정값 ↔ 실측 대조 목록, 필수 프로그램 점검(예: 비상정지 장치 노드가 떠 있는지, 12-26) | 제안(미결정) |
| 장애 시나리오 정의 | 장애가 생기는 다섯 층(장치 · 통신 · 프로그램 · 연동 서비스 · 사람 조작)으로 고르는 시나리오 카드: 장애(언제 · 어디 · 무엇) · 나와야 할 결과(상태 · 알림 · 시간) · 사람 조치 · 합격 기준. 모든 현장의 표준 묶음 + 현장 정보로 더하는 현장 추가 | `sim/fake_robots/scenarios/*.yaml`의 `orders`/`faults`/`expect`(가상만). 장치(`no_plan` · `blocked` · `stuck` · `nav_abort` · `arm_fail`) · 사람 조작(`operator_force` · `operator_remove` · `operator_abort` · `operator_fault_resolved` · `operator_reinstate`) 위주, 통신은 `comm_loss` 하나 | 카드 형식(yaml 확장 여부), 프로그램 · 연동 서비스 층 카드(지금 없음), "운반 중 이동 실패" 같은 주문 실은 뒤 주입 카드(§7-14) | 제안(미결정) |
| 현장 시험 | 운영 장부와 분리된 시험 장부에서 로봇마다 실물 또는 가짜를 골라 묶음을 차례로 일으키고, 하나 끝날 때마다 되돌림. 실물이 움직이는 시험은 사람이 주변 안전을 먼저 확인 | `core/mode_switch.py` `ModeSwitcher`, `pc/service_bridge/service_bridge/tools/clone_test_db.py`(대상 이름 검사 · 정리), `core/admin_commands.py` `_FORCE_ROWS` + `web/app.py` 시험 API(손으로 하나씩), `service_bridge/tools/board_trips_stub.py` 옵션(`--list-delay` · `--list-reject` · `--list-no-reply` · `--list-wrong-epoch` · `--central-stuck`, 개발용) | 카드대로 차례 실행(OMS-21과 겹침), 시험 모드 경로의 통신 · 프로그램 · 연동 서비스 주입 수단(contract 영향 검토), 원상 복구 확인(고장 값 풀림 · 운영 장부 복귀 · 재고 실사) | 제안(미결정) |
| 평가 · 보고서 | 기록(상태 이력 · 알림 · 통신 기록 · 걸린 시간)을 합격 기준과 대조해 시나리오별 결과(통과 · 부분 · 실패 · 안 함+까닭)와 증거를 적은 설치 결과 보고서. '받음'이 아니라 상태 변화로 판정(12-17) | `sim/fake_robots/fake_robots/judge.py` `ScenarioJudge`, `tools/sim/run_scenarios.sh` PASS/FAIL(가상만), `service_bridge/tools/switch_roundtrip_judge.py` OK/MISS/TIMEOUT, `pc/fleet_core/fleet_core/common/comm_log.py` jsonl(`result`, `ms`), DB `status_history` · `alert` · `ws_event` | 시험 모드(DB 있는 길)와 판정기 연결, 보고서 양식과 저장 위치, 하지 않은 시험 · 남은 위험 칸 | 제안(미결정) |
| 설치 뒤 반복 | 업데이트 · 설정 변경 때 같은 묶음을 다시 돌리고 통과하면 운영으로. 현장끼리 결과를 견주고, 한 현장에서 찾은 장애는 표준 묶음에 더함 | 없음 | 묶음 · 결과 보관과 현장 간 비교 방법 | 제안(미결정) |

씨앗들은 서로 이어져 있지 않다(§0 끝 문단). 사람용 16장 표가 이 표를 줄인 것이다.

발전 방향의 근거가 된 관찰 (사람용 7 · 8장)
- 12-17 실물 Pode에 `nav_fail` · `ERROR` 주입 → '받음', 주행 정상. 같은 날 가짜 출고 팔 `swap_fail`은 동작. 저장소 밖 로컬 기록(7회차 실물 Pode 시험 모드 기록). 확인할 것: `pode/pode_fsm/pode_fsm/order_fsm.py` `_take_nav_fail`, `admin.py` `take_nav_fail`, 실물 배포 판.
- 12-23 실물 교환이 60초 제한에 취소, 운반 건은 `SHIPPED`, 바구니는 사람이 교체. 원인: 그날 판 기본 설정에 `swap_timeout_by_arm` 없음. 저장소 밖 로컬 기록(12-23 실물 시험 진행 기록). 지금은 `pc/fleet_core/fleet_core/data/fleet_params.yaml` `swap_timeout_by_arm: {arm_ship: 120.0}`(출고 팔만. 전체 `swap_timeout_s`는 60초 그대로, 12-23 기본 설정에 반영)(실측 65 · 66 · 82초, 12-19). "결과 모름인데 SHIPPED"가 설계 의도인지는 확인 필요.
- 12-18 · 19 가짜 환경이 운영 DB를 써서 꺼내지 않은 출고가 재고에 반영(`reports/스프린트_7회차/연동_테스트_보고서.md` 7장). 원칙 "가짜 환경은 시험 DB로만". 같은 보고서: 그 회차에 장애 주입은 하지 않음.
- 12-26 관제를 다른 PC에서 켜는 구성에서 비상정지 노드가 어느 컨테이너에서도 안 돎(운영 화면은 fleet 컨테이너 안에서 `estop_it.launch.py`로 함께 띄움). 호스트에서 따로 켰고, 상태 파일 때문에 해제 상태로 시작. 저장소 밖 로컬 기록(12-26 초안).

## 10. 더 읽을 문서

| 문서 | 언제 |
|---|---|
| `docs/시험_모드_실행_안내.md` | 시험 모드를 실제로 켜고 끌 때, `missing=` 대처, 손 정리 |
| `docs/superpowers/specs/2026-12-16-sprint7-test-mode-design.md` | 전환 절차 · P1~P7 · 강제 입력 설계 · 6장 한계 17개 |
| `docs/superpowers/specs/2026-12-16-sprint7-test-mode-followup-design.md`, `2026-12-17-sprint7-test-followup-design.md` | 시험 보완 판단 |
| `docs/설계/인터페이스_명세.md` 3.1 · 4.4 끝 | API 본문, 강제 입력 키 표(원본) |
| `pc/service_bridge/README.md` | 도구 명령 표, 통신 로그 파라미터, `board_trips_stub` 옵션 |
| `reports/스프린트_7회차/연동_테스트_보고서.md` | 실물 시험 결과 · 데이터 영향 |
| `reports/스프린트_7회차/주문-운영-로드맵.md` | TM-08 · C-13b 일정 결정 |
| `docs/관제_통합_시험_실행_안내.html` | 통합 시험 실행(관제 쪽) |
