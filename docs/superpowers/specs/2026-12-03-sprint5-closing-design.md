# 스프린트 5 #12 E 마감 (웹 · DB) 설계

- **2026-12-15 갱신.** [7회차 마감 완료 설계안](2026-12-15-sprint7-closing-design.md)에 검토 결과와 남은 논의를 모았습니다. C-1d는 사용자 결정에 따라 마감 중 [서비스 정지]와 [작업 시작]을 모두 차단합니다.
- **2026-12-03 사용자 결정.** 4장의 C-1a ~ C-1e, C-2 ~ C-12를 추천안대로 정했습니다. 5회차에는 설계를 확정했고, 당시 구현 일정은 6회차였습니다.
- **2026-12-08 사용자 결정.** 6회차 로드맵 U-10에 따라 마감 구현은 7회차로 옮겼습니다. 6회차에는 마감과 모드 전환(C-15)이 함께 쓸 부분을 앞당겼습니다(9장).
- 읽는 법: 이 문서의 "5회차 (범위 · 시험)"는 D-17 · D-18이 정한 "배정 보류(`SetAssignHold`) 없이 서비스 정지와 함께 쓰는 첫 마감"을 뜻합니다. 그 구현을 6회차로 옮겼을 뿐 범위는 바꾸지 않았습니다. 본문의 "6회차로 미룸"은 "#12 첫 구현 뒤로 미룸"으로 읽습니다(4장 각 "결정:" 줄에 적음).
- 작성: 2026-12-03 · 사전 조사: [`docs/superpowers/plans/2026-12-03-sprint5-closing.md`](../plans/2026-12-03-sprint5-closing.md) (PR-1 병합 전 · #9 구현 전에 쓴 메모)
- 로드맵: `reports/스프린트_5회차/주문-운영-로드맵.md` v1.15 E 절(줄 번호는 v1.15 기준. 같은 브랜치의 v1.16에서 5회차 범위 · #12 설계만 5회차가 더해짐)(D-17 · D-18), 3장 #12 행, 4장 #12 행, 8장 L-03 · L-05
- 근거 표기
  - `dev:` = `origin/dev` `76fa9d8` (PR-1 · PR-2 병합. `4ffa8df` 뒤의 커밋 둘은 `pode/` 파일뿐)
  - `rm:` = #9 작업 트리 `/home/ane/dev_ws/roscamp-repo-2-run-mode` (`feat/sprint5-run-mode` `32b3dc0`, dev에 병합 전). #12는 이 위에 쌓으므로 줄 번호는 `rm:`을 먼저 적습니다. `order_db_extra.sql`은 `rm:`이 `dev:`보다 6줄 뒤입니다(`run_state` 줄).
  - [DB] = `docs/superpowers/specs/2026-11-18-order-db-design.md`, [마감토의] = `2026-11-25-close-review-discussion.md`(U · A · B), [종합] = `2026-11-25-bridge-close-cross-review.md`(E · V), [#9] = `rm:docs/superpowers/specs/2026-12-03-sprint5-run-mode-design.md`
- 읽기만 했습니다. DB 접속 · 시험 실행은 하지 않았습니다. 확인하지 못한 것은 8장에 모았습니다.

## 1. 의도와 5회차 범위

**의도:** 관리자가 마감을 시작하면 새 배정이 멈추고, 진행 중 운반 건이 끝나면 실사를 열고, 센 수량으로 장부를 맞춰 확정한 뒤 이어 갑니다(OMS-18, 로드맵 E "목표" `rm:` 로드맵 331행).

**5회차 범위 (D-17 · D-18에서 정한 것):**
- 웹 · DB만 합니다(D-18 구현 범위, 로드맵 346행 · 674행). central · fleet `SetAssignHold`와 브리지 `/bridge/close_state` 발행은 6회차입니다.
- 마감 API: **202 + WS**(V6, 365행).
- 마감 전이 넷(시작 · 실사 열기 · 확정 · 취소)은 **7001 배타**, 실사 저장 · 원장 · `apply_report` · 주문 접수는 7001 공유(V2, 358행).
- `stock_count` 입력, **재실사 이력 표**(U5), **실사 저장 때 `book_qty` 찍기**(U1)(369행 부근).
- 확정을 막는 것: 재고 영향 알림 + 열린 `NEGATIVE_STOCK` 전부(V3).
- 확정 뒤 늦은 보고는 차감하지 않고 메모(U6).
- 5회차에는 배정 보류가 없으므로 **서비스 정지(`run_mode PAUSE`, #9)와 함께 쓰는 마감**으로 시험합니다(로드맵 674행, 3장 #12 행 500행).
- 나뉜 주문의 남은 운반 건(배정 전)은 마감 중 함께 보류하고 확정 뒤 이어서 배정합니다(D-18 ②, 351행).

**범위 밖:**
- `SetAssignHold` · `CloseState` · `GetCloseState` 구현(6회차, contract `rm:interfaces/fleet_interfaces/contract.yaml:59` · `:96` · `:97` 모두 `not_in_fake`).
- 수시 조정 화면 · API(D-18 ③, Q-14 열림).
- 시험 모드 진입 · 해제 마감(`TEST_ENTRY` · `OPS_RESUME`, D 절 6회차). 2026-12-08: 6회차 모드 전환은 마감 없이 하고, 진입 · 해제 마감은 7회차 마감 구현과 함께 붙임(9-2).
- 차이 허용 한도 · 승인([마감토의] A12 "미룸").
- 영속 DB · 백업(5회차는 임시 DB, 로드맵 v0.44).
- 일정: v1.15 진행 순서는 "#9 마무리 → #10 → #12"였고(`rm:` 로드맵 510행) #12는 "남은 시간에 따라, 넘치면 6회차"였습니다(517행). 2026-12-03 사용자 결정으로 5회차 범위를 핵심만으로 줄였습니다(까닭: 시험 모드 개발이 6회차로 감). #12는 5회차에 설계 확정까지만 하고 구현은 6회차에 합니다. #13도 6회차입니다. #16(fleet 재시작 복구)과 #15(시험 모드 장애 입력)는 6회차(차주)에 "개발 요청" 문서 하나로 묶어 담당자에게 요청합니다. 5회차 시연에는 마감 구현이 들어가지 않습니다.

## 2. 지금 상태 (dev + #9 기준)

| 영역 | 있는 것 | 없는 것 |
|---|---|---|
| DB 표 | `stock_close`(`hold_acked_at` · `counting_started_at` · `release_acked_at` 칸, `rm:design/db/order_db.sql:127-139`), `stock_count`(`:141-154`, `diff_qty` 생성 칼럼 `rm:design/db/order_db_extra.sql:116-118`), 진행 중 마감 하나(`:104`) | 재실사 이력 표(U5). `stock_close.last_ledger_id`([마감토의] A7) |
| DB 뷰 | `v_in_flight`: 진행 중 다섯 상태 + "시작된 나뉜 주문의 남은 RECEIVED 건"(`rm:order_db_extra.sql:144-151`) | 마감만 쓰는 "배정된 건" 판단 |
| 원장 트리거 | 7001 공유(`:169`), 마감 중 반출 · 수시 조정 거절 · 실사 연 뒤 입고 거절(`:171-181`), `CLOSE_ADJUST`는 배타 잠금 확인(`:191-198`) | `ledger_id`를 잠금 뒤에 매기기 · `clock_timestamp()`(B1 · E11) |
| 마감 트리거 `fn_close_guard` | 시작 때 7001 배타를 **트리거가** 잡음(`:280`), 실사 열기 = `hold_acked_at` + `v_in_flight` 0(`:294-301`), 확정 = 7001 배타(`:304`) + 검사 다섯(`:305-327`), 끝난 마감 얼림(`:284-292`) | 실사 열기 · 취소의 7001. "앱이 먼저 잡고 트리거는 확인만"(A1) |
| 실사 트리거 `fn_count_guard` | 실사를 연 진행 중 마감에만 행, `TEST_RUN`은 `OPS_RESUME`만(`:336-357`) | `book_qty` 찍기(U1 · A5). 지금은 앱이 넣은 값을 그대로 씀 |
| 재확인 | `fn_recheck_rejects()` 읽기 전용(`:361-389`) | 거절을 쓰는 코드(브리지 0건) |
| 알림 | `NEGATIVE_STOCK` · `STOCK_SHIP_FAILED`(`dev:pc/service_bridge/service_bridge/core/stock.py:99` · `:110`), `LATE_REPORT`(`rm:.../core/reports.py:177-195`) | 알림 닫기 API(PR-3도 "보기만", [#5 설계] 35행 · 329행) |
| NOTIFY | `stock_close`가 바뀔 때 `{t, id, status}`(순번 없음, `rm:order_db_extra.sql:420-425` · `:462-463`) | 브리지가 받음: 지금은 버림(`rm:.../web/listener.py:66-69`, `dev:` 같은 줄) |
| `admin_action` 값 | `CLOSE_START` · `CLOSE_CONFIRM` · `CLOSE_CANCEL`(`rm:order_db_extra.sql:58`) | 실사 열기 · 알림 닫기 값([종합] 6장 2번) |
| 작업 모드 (#9) | `run_state`(`rm:order_db.sql`, [DB] 4.17), `set_run_mode`(`rm:.../core/run_mode.py:42-57`, 주석 "#12(마감)도 이 함수를 쓴다" `:47`), `RunModeSync` · `RunModeSender`(`applied`는 메모리에만, `run_mode.py:103-160`, `ros/run_mode_sender.py:132-143`), 정지 중 주문 503 `SERVICE_PAUSED`(`rm:.../web/app.py:274-285`) | 마감과 묶는 것 전부([#9] 6장 4번 "#12 때 보완") |
| 웹 API · 화면 | 없음(`grep stock_close` → 브리지 코드 0건, 시험 `test_stock.py:312` 하나) | 마감 API · WS · 관리자 화면 |
| 시험 | DB 시험 `rm:design/db/tests/test_close.py`(24개), `test_in_flight.py`(5개), 도우미 `helpers.py:69-92` | 브리지 · 화면 마감 시험 |

## 3. 결정과 코드의 어긋남

이전 메모의 셋(G-1 ~ G-3)은 지금도 맞습니다. G-4 ~ G-9는 새로 찾은 것입니다.

| # | 어긋남 | 근거 | 이전 메모와 |
|---|---|---|---|
| G-1 | **실사를 열 수 없음.** 트리거는 `hold_acked_at`을 요구하는데 5회차에 그 값을 쓰는 곳이 없음. `SetAssignHold`는 central · 브리지 어디에도 없음 | `rm:order_db_extra.sql:295-297`, [DB] 4.10 350행 | 같음. 다만 #9로 "central이 `PAUSE`를 반영함"을 브리지가 알게 되어(`RunModeSync.is_applied`) 채울 길이 생김 → C-1b |
| G-2 | **D-18 ②와 `v_in_flight`.** 남은 RECEIVED 건이 "진행 중"으로 세어져 실사가 안 열림. PAUSE에서는 fleet이 새로 묶지 않으므로(`rm:pc/fleet_core/fleet_core/orders/orchestrator.py:8-9`) 남은 건이 끝나지 않아 **영영** 막힘. 시험도 옛 규칙을 단언함 | 뷰 `rm:order_db_extra.sql:144-151`, `test_close.py:52-59`, `test_in_flight.py:34`, [DB] 4.12 386행 · 5절 마감 1 546행("남은 운반 건만 남긴다"는 옛 R-17 규칙) | 같음, 더 확실해짐 |
| G-3 | **U1 · V2가 트리거 · 설계와 다름.** ① `book_qty`: 결정은 "실사 저장 때 트리거가 찍음"인데 트리거는 찍지 않고 확정이 `book_qty IS NULL`만 거절. 설계 4.11은 "확정 순간", README는 "확정 때 `book_qty` 기록" ② 7001: 결정(A1)은 "앱이 첫 문장에서 배타, 트리거는 확인만, 넷 모두"인데 트리거가 시작 · 확정에서 직접 잡고(행 잠금 뒤라 역순, [마감토의] 2장 3번), 실사 열기 · 취소는 잡지 않음 | `rm:order_db_extra.sql:280` · `:304` · `:317-319` · `:336-357`, [DB] 373행 · 549행, `rm:design/db/README.md:67`, 도우미 `helpers.py:76-92`(잠금 없이 확정) | 같음. 고칠 범위를 구체로 적음 → C-4 |
| G-4 | **확정을 막는 알림(V3)이 어디에도 없음.** 확정 트리거는 알림을 보지 않음. 또 V3를 정한 뒤(12-01) #6이 `STOCK_SHIP_FAILED`(재고를 빼지 못한 출고)를 더해 V3 범위에 없음 | `rm:order_db_extra.sql:303-327`, `dev:stock.py:105-114` | 새로 |
| G-5 | **마감 중 주문 접수.** OMS-18은 "배정은 멈추고 접수는 받음". #9는 정지 중 새 주문을 503 `SERVICE_PAUSED`로 거절(6장 6번 결정). 5회차 마감을 정지와 함께 쓰면 접수가 막힘 | `rm:.../web/app.py:274-285`, [#9] 307행 | 새로 (#9가 남긴 숙제) |
| G-6 | **확정 뒤 재확인(D-2 가)의 취소를 central에 알릴 길이 없음.** central 주문판은 fleet의 `ReportOrder`로만 줄어듦. 원래 설계는 재개 `SetAssignHold`의 목록(E4 ③ "목록 + 기준값")이 주문판을 맞췄음. PAUSE에는 목록이 없음. DB만 취소하면 `RUN` 뒤 fleet이 그 건을 묶고, 브리지는 `CANCELLED → ASSIGNED`를 `LATE_REPORT`로 남기며 로봇은 실제로 담음 | `rm:pc/central/central/central_node.py:70-80` · `:82-110`, `CancelOrder`는 contract에만(`contract.yaml:94`, 구현 0건, Q-01 열림), [DB] 550행 | 새로. 6회차: 취소 길은 Q-01 사용자 안(2026-12-03, `/fleet/assignments` 구독)으로 붙임. 그때까지는 C-3 (가) |
| G-7 | **화면으로 가는 길이 없음.** 마감 NOTIFY를 브리지가 버림. `work_state`의 "마감 진행" 칸은 명세 표에만 있고 `data` 칸은 미정(Q-07 "남은 것") | `rm:.../web/listener.py:66-69`, `rm:docs/설계/인터페이스_명세.md:111` · `:128`, `rm:.../core/snapshot.py:79-82` | 새로 |
| G-8 | **재실사 이력 표(U5 "지금 둠")가 없고**, `admin_action`에 실사 열기 · 알림 닫기 값이 없음 | `rm:design/db/order_db.sql`(표 없음), `rm:order_db_extra.sql:49-62` | 새로 |
| G-9 | **풀 수 없는 HELD가 실사를 막음.** `v_in_flight`에 HELD가 들어가고(E6 "막는 것이 옳다"), `ARM_FAULT` 보류는 `force_partial` · 강제 종료 스크립트로 끝낼 수 있으나 `FLEET_RESTART` · `ROBOT_FAULT` 보류는 받지 않음(#5 Q9 · Q7). #16 전에는 SQL 말고 길이 없음 | `rm:order_db_extra.sql:147`, 로드맵 527행 · L-05 632행, `rm:.../tools/abort_trip.py:78-86` | 새로 (막힘 이유 표시로 다룸, 5장). 6회차: #16 · #15 개발 요청 결과에 따라 다시 봄 |

**G-9 보충 (지금 코드에서 실제로 일어나는 일):** `HELD(FLEET_RESTART)`는 실사를 영영 막지는 않습니다. 지금은 fleet을 다시 켜면 그 운반 건이 보류로 남지 않고 처음부터 다시 묶이며(로드맵 8장 L-05), 브리지가 `HELD → ASSIGNED`를 허용하므로(`rm:pc/service_bridge/service_bridge/core/transitions.py:33`) HELD가 풀립니다. 다만 ① 다시 묶는 것은 `RUN`일 때뿐이라(`PAUSE`에서는 새로 묶지 않음, `orchestrator.py:8-9`) 마감 중(`PAUSE`)에는 그대로 막혀 있고, 마감 취소 → `RUN` → 그 건이 끝남 → 다시 마감 순서가 됩니다. ② 다시 묶인 건은 옛 바구니의 상품을 세지 않아 장부 재고가 실제보다 높게 끝납니다(L-05). 이 차이는 실사가 바로잡습니다. ③ `ROBOT_FAULT` 보류는 L-05 경로가 아니므로 이 방법으로 풀리지 않습니다(#15 몫). #16이 들어오면 재시작 뒤에도 HELD가 유지되므로 `force_partial`로 끝내는 길로 바뀝니다.

## 4. 정할 것

중요한 순서입니다. 각 항목의 앞 안이 추천입니다. 표의 "파일"은 모두 사용자 파일입니다(7장). **2026-12-03 사용자가 C-1a ~ C-1e, C-2 ~ C-12를 모두 추천안으로 정했습니다.** 다른 안의 설명은 근거 기록으로 남겨 둡니다.

### C-1. 5회차 마감 절차 (서비스 정지와 함께) `[결정 2026-12-03: 추천안]`

#### C-1a. 마감 시작이 정지(`PAUSE`)를 스스로 보낼지

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 시작 트랜잭션이 `run_state`를 `PAUSE`로 함께 씀** | 버튼 하나. 7001 배타 → `stock_close` → `run_state` `FOR UPDATE` → `admin_action` 두 줄(`CLOSE_START`, `SERVICE_PAUSE` `payload.via="close"`, `request_id` NULL) → 커밋 → 보내기 깨움 | 중. `run_mode.py`의 `_set`에서 "같은 키 확인"을 떼어 바깥 트랜잭션에서 부를 수 있게 나눔. 잠금 순서 7001 → stock_close → run_state(#9 쓰기는 run_state만 잡아 교착 없음) | `core/run_mode.py`, 새 `core/close.py`, `web/app.py` |
| (나) 관리자가 먼저 [서비스 정지]. 시작은 `PAUSE`가 아니면 409 `NOT_PAUSED` | 버튼 둘, 순서를 관리자가 지킴 | 작음 | `core/close.py`, `web/app.py`, 화면 안내 |
| (다) 정지와 묶지 않음 | 마감 중에도 새 배정이 계속됨 → 진행 중이 0이 되지 않아 실사를 못 엶 | — | 버림 |

결정: (가) 시작 트랜잭션이 `run_state`를 `PAUSE`로 함께 씀.

**추천 (가).** 6회차에 `SetAssignHold`로 바꿀 때 "시작 = 보류 보냄" 자리가 그대로 남습니다. (나)는 싸지만 정지를 잊으면 마감이 끝없이 기다립니다.

#### C-1b. `hold_acked_at`을 무엇으로 채울지

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) central이 `PAUSE`를 반영했을 때 브리지가 적음 + 10초 기다림** | `RunModeSender`의 1초 주기에서 `(지금 boot_id, PAUSE)`가 반영됐고 진행 중 마감의 `hold_acked_at`이 비었으면 `UPDATE … WHERE status='IN_PROGRESS' AND hold_acked_at IS NULL`(E1: 짧은 갱신, 7001 없음, 0줄이면 로그만). 실사 열기는 `hold_acked_at + 10 s` 뒤에만(V5 보완안: `report_retry_max_s` 10 s, `rm:pc/fleet_core/fleet_core/data/fleet_params.yaml:34`). 마감 전부터 `PAUSE`였어도 같은 주기가 채움 | 중. DB 읽기 한 줄 · 쓰기 한 줄, 시험 | `ros/run_mode_sender.py`, `core/run_mode.py` 또는 `core/close.py` |
| (나) 관리자 [보류 확인] 버튼이 `now()`를 적음 | 사람이 로봇 화면을 보고 누름 | 작음 | `core/close.py`, 화면 |
| (다) 시작 때 `now()`로 채움 | V5 빈틈(보류 직전에 묶인 건의 늦은 ASSIGNED)을 그대로 둠. 실사 중 늦은 ASSIGNED는 확정 검사의 `v_in_flight`가 막음 | 가장 작음 | `core/close.py` |

결정: (가) central이 `PAUSE`를 반영했을 때 브리지가 `hold_acked_at`을 적고, 실사 열기는 그 뒤 10초부터. 10초 검사는 API에 상수 하나로 둠(이 항목의 추천 그대로).

**추천 (가).** 칸의 뜻("central이 보류를 반영한 시각", [DB] 350행)과 V5 보완안을 그대로 지킵니다. central이 그 뒤 다시 켜져도 (가-2)로 `PAUSE`부터 받으므로(`[#9]` 4.1) 보류가 풀리지 않습니다. 10초 검사를 API에 둘지 트리거에 둘지는 계획 때 정합니다(추천: API, 값은 상수 하나).

#### C-1c. 끝난 뒤 자동으로 재개할지

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 확정 · 취소 트랜잭션이 시작 전 값으로 되돌림** | 시작 때 `CLOSE_START.payload.run_mode_before`에 적고, 끝날 때 그 값이 `RUN`이면 `RUN`. `release_acked_at`은 되돌린 값이 central에 반영될 때 C-1b와 같은 주기가 적음(되돌릴 것이 없으면 끝날 때 바로 적음) | 작음 | `core/close.py`, `ros/run_mode_sender.py` |
| (나) 되돌리지 않음. 관리자가 [작업 시작] | 확정 화면에 "작업 시작을 누르세요" | 가장 작음. `release_acked_at`은 5회차에 비어 있음(설계 354행 "비어 있으면 다시 보냄"과 다름을 적음) | 화면 |
| (다) 항상 `RUN` | 마감 전에 정지였어도 배정이 시작됨 | 작음 | — |

결정: (가) 확정 · 취소 트랜잭션이 시작 전 값(`run_mode_before`)으로 되돌림.

**추천 (가).** E 목표 "끝나면 이어 간다"와 맞고, 정지였던 운영을 마감이 몰래 켜지 않습니다.

#### C-1d. 마감 중 작업 모드 변경 (2026-12-15 갱신)

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 작업 모드 변경을 서버에서 거절. 화면 버튼도 끄고 사유를 표시** | 마감이 진행 중이면 [작업 시작]과 [서비스 정지]의 새 요청을 모두 409 `CLOSING`로 거절. 마감 시작이 쓰는 내부 PAUSE는 C-1a에 따름 | 쓰기 경로·화면·동시 요청 시험 | `core/run_mode.py`, `web/app.py`, `static/admin/` |
| (나) 화면에서만 끔 | 다른 화면 · 스크립트로 `RUN`이 들어가면 실사 중 배정이 다시 시작 | 가장 작음 | 화면 |
| (다) 막지 않음 | 위와 같음 | — | — |

**결정 (2026-12-15, 사용자).** [작업 시작]을 막는 기존 결정에 [서비스 정지] 차단을 추가합니다. 거절 코드는 반출이 이미 쓰는 409 `CLOSING`을 재사용합니다(12-15 사용자, 7회차 설계 8장 ②). 마감 중에는 두 버튼을 끄고, 서버도 새 `RUN` · `PAUSE` 요청을 거절합니다. 동시 요청 처리 순서는 [7회차 마감 완료 설계안 3절](2026-12-15-sprint7-closing-design.md#3-작업-모드-변경과-마감-종료)에 적습니다.

#### C-1e. 마감 중 주문 접수 (G-5)

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 정지와 같이 503 `SERVICE_PAUSED`** | 5회차는 마감 중 접수가 막힘. OMS-18 비고에 "5회차는 서비스 정지로 대신해 접수도 막힘"을 시트 수정 요청 | 없음(#9 그대로) | 로드맵 · 시트 요청 |
| (나) 마감이 건 정지 동안만 접수 | `post_order` 조건에 "진행 중 마감 + `run_mode_before`가 RUN"을 더함. 안내 문구 하나 더. 받은 주문은 central에 넘어가나 묶이지 않음 | 중. 화면 · 시험 · 명세 | `web/app.py`, `core/snapshot.py`, 고객 화면 |

결정: (가) 마감 중 주문도 정지와 같이 503 `SERVICE_PAUSED`. OMS-18과 다르므로 시트 수정 요청이 남음(7장 "확정 뒤 남는 바깥 일"). 구현이 6회차로 옮겨도 첫 구현은 `PAUSE` 바탕이라 이 결정이 그대로 적용됨. OMS-18대로 돌아가는 것은 `SetAssignHold`가 들어온 뒤.

**추천 (가).** (나)로 받은 주문은 확정 뒤 재고가 모자라도 취소할 길이 없습니다(G-6, C-3). 6회차 `SetAssignHold`에서 OMS-18대로 돌아갑니다.

### C-2. D-18 ②(나뉜 주문의 남은 건)와 `v_in_flight` `[결정 2026-12-03: 추천안]`

`v_in_flight`는 실사 열기 · 확정(`fn_close_guard`)과 수시 조정 막기(`fn_ledger_before_insert` `:184-189`)가 같이 씁니다. 브리지 코드는 쓰지 않습니다(grep 0건). [DB] 4.12는 "결품 사전 확인"도 쓴다고 적었으나 구현은 찾지 못했습니다.

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 마감 검사만 따로: 새 뷰 `v_close_blocking`(ASSIGNED · FILLING · FILLING_PAUSE · TRANSPORTING · HELD)** | 실사 열기 · 확정은 새 뷰로, `v_in_flight`는 그대로(수시 조정 · 4.12 뜻 유지). 남은 RECEIVED 건은 PAUSE라 묶이지 않고, 확정 뒤 RUN에서 배정됨 | 작음. 뷰 하나, `fn_close_guard` 두 줄, `test_close.py:52` 뒤집기, 설계 4.12 · 5절 마감 1 · 2 고침 | `order_db_extra.sql`, `design/db/tests/test_close.py`, [DB] |
| (나) `v_in_flight`에서 남은 RECEIVED 건을 뺌 | 수시 조정 막기도 바뀜(아직 안 담은 건이라 막을 까닭은 없음) | 작음. 그러나 수시 조정 규칙(Q-14 열림)에 닿음 | 같음 + `test_in_flight.py` |
| (다) 그대로 두고 남은 건이 끝날 때까지 `RUN` 유지 | OMS-18 원래 규칙(R-17). PAUSE로는 남은 건만 골라 배정할 수 없어 5회차에 못 함 | — | 버림 |

결정: (가) 마감 검사만 새 뷰 `v_close_blocking`으로, `v_in_flight`는 그대로.
- 2026-12-08: 뷰는 6회차 모드 전환(C-15)에서 먼저 만들어 전환 조건에 씁니다. `fn_close_guard` 두 줄과 시험 뒤집기는 7회차 마감 구현에서 합니다(9-1).

**추천 (가).** 바뀌는 곳이 마감에만 머물고 열린 Q-14를 건드리지 않습니다. 확정 뒤 재확인(`fn_recheck_rejects`)은 시작된 주문을 보지 않으므로(`test_close.py:157`) 남은 건이 재고 부족이면 담기 결품 · `NEGATIVE_STOCK`으로 드러납니다. 이 한계를 설계에 적습니다. OMS-18 · CEN-13 비고 시트 수정은 로드맵 721행에 이미 있습니다.

### C-3. 확정 뒤 대기 주문 재확인 (G-6) `[결정 2026-12-03: 추천안]`

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 5회차는 계산만. 취소하지 않고 확정 답 · 화면에 "재고가 모자랄 수 있는 대기 주문"을 보임** | D-2 (가)의 취소를 6회차(재개 목록 맞추기)로 미룸. 모자라면 담기 결품 흐름(`OUT_OF_STOCK`)과 `NEGATIVE_STOCK`(0까지만 뺌)이 처리 | 작음 | `core/close.py`, 화면, [DB] 5절 · 로드맵 한계 한 줄 |
| (나) DB 취소 + central `cancel_order` 서버를 만들어 주문판에서 뺌 | PAUSE라 그 건은 묶이지 않았으므로 빼도 안전. fleet은 주문판에서 사라진 id를 지움(`orchestrator.py:178-188`). contract `CancelOrder`를 처음 씀 | 큼. central 서버 · 브리지 클라이언트 · 다시 보내기 · 시험, Q-01(취소 판단 주인, 열림)과 겹침 | `pc/central/`, `ros/`, 명세 |
| (다) DB만 취소 | central에 남아 RUN 뒤 로봇이 담음 | — | 버림 |

결정: (가) 첫 구현은 계산만 하고 취소하지 않음. 표의 "6회차로 미룸"은 "#12 첫 구현 뒤, Q-01 사용자 안(2026-12-03)으로 취소 길을 만든 뒤"로 읽음(G-6).

**추천 (가).** (나)는 열린 Q-01을 먼저 정해야 하고 5회차 크기를 넘습니다.

### C-4. U1 · V2를 트리거에 넣는 방법 (G-3) `[결정 2026-12-03: 추천안]`

U1 · V2는 정해졌습니다. 정할 것은 "토의 합의(A1 · A3 · A5 · E7 · E12)대로 트리거 · 설계 · 시험을 고칠지"입니다.

**① `book_qty`**

| 안 | 바뀌는 것 | 비용 |
|---|---|---|
| **(가) `fn_count_guard`가 `INSERT`와 `UPDATE OF counted_qty`에서 `NEW.book_qty := stock_qty`, 그 밖의 갱신은 `OLD.book_qty` 유지(A5)** | 앱이 넣은 값은 무시. 같은 수로 다시 세도 새로 찍힘. 확정의 `stock_qty = counted_qty` 검사(`:323-327`)가 "실사 뒤 이동" 감지기가 됨. `in_transit_qty = 0` 강제 | 작음. 트리거 · 시험 5개 안팎, 도우미 고침 |
| (나) 앱(브리지)이 같은 트랜잭션에서 찍음 | DB가 막지 않음 | 작음 |
| (다) 확정 순간 유지(U1 되돌림) | F3 구멍(실사 뒤 출고) 남음 | 없음 |

**② 7001**

| 안 | 바뀌는 것 | 비용 |
|---|---|---|
| **(가) 앱이 네 전이의 첫 문장에서 `pg_advisory_xact_lock(7001)`, 트리거는 확인 함수 하나(`fn_assert_lock_7001`, `CLOSE_ADJUST`와 같은 방식 `:191-198`)로 확인만. 실사 저장은 7001 공유(E7)** | 역순 잠금 위험이 사라짐. `hold_acked_at` · `release_acked_at` 갱신은 대상에서 뺌(A1) | 중. 도우미 `start_close` · `open_counting` · `confirm_close` · `_confirm`과 시험 다수 |
| (나) 트리거가 네 전이 모두에서 직접 잡음 | 시험 손질이 적음. 역순 위험은 남음 | 작음 |
| (다) 지금대로 | 실사 열기 · 취소가 잠금 없이 됨 | 없음 |

결정: ① (가) `fn_count_guard`가 `book_qty`를 찍음, ② (가) 앱이 네 전이의 첫 문장에서 7001을 잡고 트리거는 확인만.

**추천 ① (가), ② (가).** 둘 다 토의 합의안이고 V2 결정 문구("마감 전이 넷은 7001 배타")와 맞습니다.

### C-5. 확정을 막는 알림의 범위 (G-4) `[결정 2026-12-03: 추천안]`

| 안 | 바뀌는 것 | 비용 |
|---|---|---|
| **(가) V3 + `STOCK_SHIP_FAILED`** | 열린 `NEGATIVE_STOCK` 전부, 재고 영향 `LATE_REPORT`(보고 상태 SHIPPED · PARTIAL이고 담은 수 > 0인 `NOT_ALLOWED` · `INVALID_REPORT`, [종합] E2), 열린 `STOCK_SHIP_FAILED`(장부에서 빼지 못한 출고)가 있으면 409 | 작음. 확정 사전 검사(앱, A9) |
| (나) V3만 | `STOCK_SHIP_FAILED`는 경고만 | 작음 |
| (다) 경고만 | V3 되돌림 | 가장 작음 |

결정: (가) V3 + 열린 `STOCK_SHIP_FAILED`.

**추천 (가).** `STOCK_SHIP_FAILED`도 원장에 없는 실물 차이라 `NEGATIVE_STOCK`과 같은 까닭(B2)이 맞습니다. 실사 중 늦게 온 ASSIGNED(E6)는 확정 검사의 진행 중 0건이 이미 막습니다.

### C-6. `NEGATIVE_STOCK`을 마감 안에서 닫기 (L-03) `[결정 2026-12-03: 추천안]`

마감 중에는 수시 조정이 막혀(`rm:order_db_extra.sql:176-177`) README의 바로잡기(`rm:design/db/README.md:73-81`)를 쓸 수 없습니다.

| 안 | 바뀌는 것 | 비용 | 파일 |
|---|---|---|---|
| **(가) 확정 요청에 처리 목록을 실어 확정 트랜잭션 안에서 닫음** | 본문 `alerts: [{alert_id, resolution}]`. 5회차 처리 코드는 "차감 안 함" 계열만(`COUNTED_ALREADY` 실사에 반영됨 · `NO_STOCK_IMPACT`, [종합] E2). 알림 `RESOLVED` + `admin_action`(`alert_id` 칸, 새 값 `ALERT_RESOLVE`, `payload.resolution`). 실사 수량이 실물을 담으므로 따로 조정하지 않음 | 중. Q-08(알림 해결 조건, 열림)에 닿음 | `core/close.py`, `order_db_extra.sql`(action 값), 화면 |
| (나) 실사를 열기 전에는 수시 조정 허용 | 트리거 완화. 실사 직전 장부를 바꾸게 됨 | 작음, 그러나 마감 규칙이 늚 | `order_db_extra.sql` |
| (다) L-03 그대로: 마감 취소 → SQL 바로잡기 → 다시 마감 | 바꾸지 않음 | 없음 | 로드맵 L-03 |

결정: (가) 확정 요청에 처리 목록을 실어 확정 트랜잭션 안에서 닫음("차감 안 함" 계열만, 확정 화면에서 마감 대상 알림만). 열린 Q-08과 닿으므로 이 설계는 추천안을 전제로 하고, Q-08 상태는 6회차 구현 전에 사용자에게 확정을 물음(7장).

**추천 (가).** [종합] E3("확정 화면에서 닫는다, 기본 차감 안 함")과 같습니다. "[차감하고 다시 세기]"(A6)는 원장 SHIP을 손으로 넣는 일이라 5회차에서 뺍니다. Q-08이 열려 있으니 "확정 화면에서만, 마감 대상 알림만 닫음"으로 좁혀 묻습니다.

### C-7. V6 "202 + WS"를 5회차에 어떻게 읽을지 `[결정 2026-12-03: 추천안]`

| 안 | 바뀌는 것 | 비용 |
|---|---|---|
| **(가) #9와 같은 모양: 요청 안에서 DB 트랜잭션을 끝내고 202, 막히면 409 `CLOSE_BLOCKED`(까닭 목록), 잠금 대기 초과는 503 `BUSY`(같은 키로 다시), central 반영(보류 · 재개)은 WS로** | `POST /api/admin/run_mode`(`rm:app.py:355-381`)와 같은 틀 | 작음 |
| (나) 정말 비동기: 202 먼저, 일꾼이 처리, 결과는 WS `close_result` + `GET` | 관리 명령(#5)과 같은 틀 | 큼(일꾼 · 결과 저장 · 조회 API) |
| (다) V6 되돌려 동기 200 | [종합] V6 5:3 다수안 | 작음, 결정 뒤집기 |

결정: (가) #9와 같은 모양. 요청 안에서 트랜잭션을 끝내고 202, 막히면 409, central 반영은 WS.

**추천 (가).** 5회차 마감 전이에는 기다릴 ROS 호출이 없습니다(정지 반영은 따로 도는 `RunModeSender` 몫). 확정 트랜잭션 시간이 HTTP 2초(IR-50)를 넘는지는 시험으로 잽니다.

### C-8. WS 모양 (Q-07 남은 것) `[결정 2026-12-03: 추천안]`

| 안 | 바뀌는 것 |
|---|---|
| **(가) `work_state`에 `close` 칸** | `{system_mode, central, run_mode, run_mode_applied, close}`. `close` = 없으면 `null`, 있으면 `{close_id, phase, started_at, hold_acked_at, counting_started_at, in_flight: [trip_id…], blockers: [code…]}`. `phase`: `WAIT_HOLD` · `WAITING` · `COUNTING` · `CONFIRMED` · `CANCELLED`(끝난 것은 다음 마감 전까지). 브리지가 `stock_close` NOTIFY를 받으면 다시 읽어 보냄. 명세 111행 "마감 진행"과 맞음 |
| (나) 새 상태 type `close_state` | `work_state`를 넓히지 않음. 화면 코드 길이 하나 더 |

결정: (가) `work_state`에 `close` 칸.

**추천 (가).** 실사 행(상품별 센 수 · 사유)은 WS로 보내지 않고 관리자 스냅샷 `close.counts`와 저장 답으로만 줍니다. 앞서 센 값 · 장부 값은 보이지 않습니다(A5 블라인드).

### C-9. 시험 모드에서 마감 `[결정 2026-12-03: 추천안]`

| 안 | 바뀌는 것 |
|---|---|
| **(가) `system_mode=TEST` 서버는 마감 API를 409 `TEST_MODE`로 거절** | [DB] 562행 "시험 DB에서는 하지 않음" 그대로. pytest는 NORMAL 앱으로 시험 |
| (나) 허용 | 설계와 다름. 시험 DB를 지우고 다시 만드는 흐름과 섞임 |
| (다) DEV만 허용 | 역할 규칙이 하나 늚 |

결정: (가) `system_mode=TEST` 서버는 마감 API를 409 `TEST_MODE`로 거절.

**추천 (가).** 5회차 손 시험은 NORMAL 모드의 임시 DB로 합니다.

### C-10. U7 화면 차이 경고 기준 `[결정 2026-12-03: 추천안]` (팀 확인 남음)

| 안 | 바뀌는 것 |
|---|---|
| **(가) 차이가 있는 상품이 3개 이상이면 "다시 세기 권고" 경고(막지 않음), 값은 상수 하나** | [마감토의] P3 안. 팀 확인 전 임시 값 |
| (나) 5회차는 경고 없음 | 화면이 단순 |
| (다) 상품별 차이 비율 기준 | 값을 정할 근거가 아직 없음 |

결정: (가) 차이 상품 3개 이상이면 "다시 세기 권고" 경고(막지 않음), 값은 상수 하나. 팀 확인 전 임시 값이며, 팀 확인은 6회차 구현 전에 함(7장).

**추천 (가).** 화면 값이라 나중에 바꾸기 쉽습니다.

### C-11. U9 마감 주기 · 차이 사유 목록 `[결정 2026-12-03: 추천안]` (팀 확인 남음)

- 주기: **(가) 제한 없음, 관리자가 원할 때(`MANUAL`)** / (나) 하루 한 번(DB에 날짜 규칙 추가) / (다) 운영 종료와 엮음(6회차, COM-06과 함께). **추천 (가)**: 스키마가 이미 시각으로만 판단합니다([DB] 361행).
- 사유 목록: **(가) 지금 일곱 값 유지**(`COUNT_DIFF` · `RECOGNITION_ERROR` · `DAMAGE_FOUND` · `LOST` · `INPUT_ERROR` · `TEST_RUN` · `OTHER`, `rm:order_db_extra.sql:74-75`) / (나) 팀 의견대로 바꿈(CHECK · 화면 · 시험). **추천 (가)** 후 팀 확인. 화면에서 `TEST_RUN`은 숨깁니다(`MANUAL`에서 트리거가 거절).

결정: 주기 (가) 제한 없음(`MANUAL`), 사유 목록 (가) 지금 일곱 값 유지. 팀 확인은 6회차 구현 전에 함(7장).

### C-12. "합의 · 반영 전" 항목을 5회차에 넣을지 `[결정 2026-12-03: 추천안]`

로드맵 374행은 E1 · E6 일부 · B1 · E11을 "지키기만 함"으로 둡니다.

| 안 | 넣는 것 |
|---|---|
| **(가) E1(커밋 → 통보) · E6(막힌 이유 표시) · E12(실사 저장 `Idempotency-Key`) · U5(재실사 이력 표) · A8(read committed 단언)만. B1 · E11 · A7(`ledger_id` 자리 · `clock_timestamp()` · `last_ledger_id`)은 6회차, 한계 L-nn으로 적음** | 원장 트리거를 건드리지 않음 |
| (나) 모두 넣음 | 원장 트리거 · 새 칸 · 바로잡기 제한 비교가 바뀜. 시험 많이 늚 |

결정: (가) E1 · E6 · E12 · U5 · A8만 넣음. B1 · E11 · A7은 표에 "6회차"라 적었으나 구현이 6회차로 옮겼으므로 "#12 첫 구현 뒤"로 미루고 한계 L-nn으로 적음.

**추천 (가).** 실사 중에는 입고 · 반출 · 바로잡기가 막혀 시각 경계 빈틈이 좁습니다([마감토의] 2장 4번). 근거는 추정이라 6회차 전에 시험으로 확인합니다.

## 5. 추천안을 모두 골랐을 때의 흐름

```
[마감 시작] (관리자, Idempotency-Key)
  웹 POST /api/admin/close
    트랜잭션: 7001 배타 → 진행 중 마감 없음 · NORMAL 확인 → INSERT stock_close(IN_PROGRESS)
              → run_state FOR UPDATE, 이전 값 기억 → PAUSE → admin_action CLOSE_START(payload.run_mode_before)
              + SERVICE_PAUSE(via=close) → 커밋                                       (C-1a, C-4②)
    → 202 {close_id, phase: WAIT_HOLD, run_mode: PAUSE}. 보내기 깨움
  DB: stock_close NOTIFY → 브리지 listener → work_state.close 다시 보냄                 (C-8)
  브리지 RunModeSender: SetRunMode(PAUSE) → central accepted → applied
    → 1초 주기: UPDATE stock_close SET hold_acked_at = now() WHERE IN_PROGRESS AND NULL (C-1b)
  central: 주문판 PAUSE. fleet: 묶인 건만 출고까지, 새로 묶지 않음(남은 나뉜 건 포함)
  화면: WAIT_HOLD → WAITING(남은 운반 건 · 막힌 이유: HELD FLEET_RESTART 등 G-9)
  고객 주문: 503 SERVICE_PAUSED                                                          (C-1e)

[실사 열기] (hold_acked_at + 10 s 뒤, v_close_blocking 0건)
  웹 POST /api/admin/close/{id}/counting: 7001 배타 → 검사 → counting_started_at → admin_action → 커밋
    막히면 409 CLOSE_BLOCKED {reasons: [HOLD_NOT_ACKED | HOLD_SETTLING{wait_s} | IN_FLIGHT{trip_ids}]} (C-2)

[실사 저장] (여러 번, 두 명이 나눠서)
  웹 PUT /api/admin/close/{id}/counts (Idempotency-Key): 7001 공유 → UPSERT stock_count
    트리거가 book_qty 찍음, 재실사 이력 한 줄, 같은 키면 다시 찍지 않음                   (C-4①, E12, U5)
    → 202 {items: [{product_id, counted, has_diff}]}

[확정]
  웹 POST /api/admin/close/{id}/confirm {account_id, alerts: [{alert_id, resolution}]}
    트랜잭션: 7001 배타 → 사전 검사(진행 중 0 · 모두 셈 · 차이 사유 · stock_qty ≠ book_qty 목록
              · 막는 알림 중 본문에 처리 없는 것)                                            (C-5)
              → 알림 닫기 + admin_action ALERT_RESOLVE                                     (C-6)
              → 차이 행만 CLOSE_ADJUST → status CONFIRMED(트리거 최종 검사)
              → fn_recheck_rejects() 읽기만                                                 (C-3)
              → run_state 되돌림(run_mode_before) → admin_action CLOSE_CONFIRM → 커밋       (C-1c)
    → 202 {status: CONFIRMED, adjusted: [...], recheck_short: [order_id…], run_mode}
    막히면 409 CLOSE_BLOCKED {reasons: [IN_FLIGHT | NOT_COUNTED | NO_REASON | STOCK_MOVED | OPEN_ALERTS]}
  브리지: SetRunMode(RUN) → applied → release_acked_at
  화면: stock · work_state.close(CONFIRMED) · alert_resolved(PR-3 뒤) · order_changed 없음

[취소] POST /api/admin/close/{id}/cancel {account_id, note}: 7001 배타 → CANCELLED → 되돌림 → 커밋
[작업 시작] · [서비스 정지] 마감 중이면 409 CLOSING                              (C-1d, 12-15 갱신)
```

API 공통: `ADMIN` · `DEV`만(403), `Idempotency-Key` UUID 필수(400), 같은 키 다른 본문 409 `IDEMPOTENCY_CONFLICT`, 잠금 대기 503 `BUSY` + `Retry-After: 1`, TEST 모드 409 `TEST_MODE`. 같은 키로 다시 오면 처음 답(전이는 `admin_action.request_id`, 실사 저장은 이력 표의 키).

이름(`/api/admin/close…`, 코드 `CLOSE_BLOCKED` · `HOLD_SETTLING` 등, `phase` 값)은 모두 초안이며 명세 3.1 · IR-91 절차로 코드보다 먼저 적습니다. `contract.yaml`은 바뀌지 않습니다(ROS 인터페이스 변경 없음).

## 6. 시험 계획 초안

| 층 | 파일 | 볼 것 |
|---|---|---|
| DB 트리거 | `design/db/tests/test_close.py` · `test_in_flight.py` · `test_constraints.py` · `test_schema.py` | 남은 나뉜 RECEIVED 건은 실사 열기 · 확정을 막지 않음(`:52` 뒤집기), ASSIGNED · HELD는 막음. `v_in_flight`와 수시 조정 막기는 그대로. `book_qty`: 넣을 때 찍음 · 같은 수 다시 저장하면 다시 찍음 · 사유만 고치면 유지 · 앱 값 무시 · 실사 뒤 SHIP이면 확정 거절 후 다시 세면 통과. 7001: 잠금 없는 시작 · 실사 열기 · 확정 · 취소 거절, 잡으면 통과, 실사 열기와 `apply_report` 동시에 교착 없음. 재실사 이력 행. 새 `admin_action` 값. 도우미 `start_close` · `open_counting` · `confirm_close`가 7001을 먼저 잡게 고침. `SHOW transaction_isolation` |
| 브리지 core (ROS 없음) | 새 `pc/service_bridge/test/test_close.py` | 시작이 `stock_close` · `run_state` · `admin_action` 두 줄을 한 트랜잭션에. 이미 진행 중 409. 같은 키 처음 답. `run_mode_before` 되돌림(RUN · PAUSE 둘 다). 실사 열기 409 세 가지와 통과. 실사 저장 같은 키 재전송은 다시 찍지 않음. 확정 409 까닭 다섯, 알림 처리와 함께면 통과, `CLOSE_ADJUST`는 차이 행만, 재확인은 목록만 내고 주문은 그대로. 취소 |
| 브리지 보내기 (ROS) | `test_run_mode_sender.py`에 더함 | `PAUSE` 반영 + 진행 중 마감이면 `hold_acked_at` 한 번, 이미 있으면 그대로, central `LOST`면 안 씀, 재개 반영 때 `release_acked_at` |
| 웹 | `test_web.py`에 더함 | 403 · 400 · 409 · 503 · TEST 409. 마감 중 [작업 시작]과 [서비스 정지] 모두 409 `CLOSING`. 마감 중 주문 503 `SERVICE_PAUSED`. `stock_close` NOTIFY → `work_state.close`. 스냅샷 `close` · `counts` |
| 동시성 | `test_close.py`(브리지) | 확정 중 출고 보고 → `lock_timeout` → `accepted=false` 뒤 같은 번호로 다시 보내면 반영. 확정 트랜잭션 시간 측정(HTTP 2초) |
| 화면 | `web/static/test/admin.test.js` | `phase`별 버튼 · 막힌 이유 글, 블라인드 입력, U7 경고, 알림 처리 고르기, [작업 시작] · [서비스 정지] 끔 |
| 손 시험 (한 바퀴) | 실행 안내에 절차 추가 | seed `RUN` → 나뉜 주문 하나(첫 건 출고) + 보통 주문 하나 → 마감 시작 → `PAUSE` 반영 · `hold_acked_at` → 10초 → 실사 열기(남은 건 있어도) → 저장 → 확정 → `RUN` → 남은 건 배정. 가짜 fleet(`tools/fake_fleet.py`)이 `PAUSE`를 지키는지 확인 필요(8장) |
| 기존 | 전체 | DB 시험 · 브리지 시험 · 가짜 시나리오 11개가 그대로 통과 |

## 7. 담당 · 협의

- **추천안대로면 팀원 파일을 고치지 않습니다.** 고칠 파일: `design/db/`(`order_db_extra.sql` · `order_db.dbml` · `order_db.sql` · `README.md` · `tests/`), `pc/service_bridge/`(`core/close.py` 새 파일, `core/run_mode.py`, `core/snapshot.py`, `ros/run_mode_sender.py`, `web/app.py` · `listener.py`, `static/admin/`), 문서(명세 3.1, [DB] 4.10 · 4.11 · 4.12 · 5절, `docs/설계/재고_마감_기술_조사.md`, 백엔드 검토 목록 상태 칸, 로드맵). 모두 주문 · 운영 관제 담당(사용자) 몫입니다.
- C-3 (나)를 고르면 `pc/central/`(사용자 파일)과 명세가 바뀝니다. fleet은 고치지 않습니다(사라진 id 처리 `orchestrator.py:178-188`, 주문 코어 = 사용자 파일).
- 기대는 동작(고치지 않음): PAUSE에서 새로 묶지 않음(`orchestrator.py:8-9`)과 보고 다시 보내기 상한 10 s(`fleet_params.yaml:34`)는 주문 코어 · `report_queue` 쪽이라 사용자 파일입니다. Pode(AMR) 주행 관제 담당(박정욱 님) 협의는 필요 없다고 봅니다. 팔(`arm/`)은 PAUSE 처리가 없습니다(`arm/jobs.py:111-116`은 `STOP`만).
- **팀 확인:** U7(C-10) · U9(C-11)는 현장 운영 의견이 필요합니다. 묻는 문서는 이 초안의 C-10 · C-11 두 표만 떼어 쓰면 됩니다.
- **시트 수정 요청(사용자 → Google 시트):** OMS-18 · CEN-13 비고(D-18 ②, 로드맵 721행에 있음), C-1e (가)로 정했으므로 "첫 마감 구현은 마감 중 접수 막힘", C-3 (가)로 정했으므로 "첫 마감 구현은 재확인 취소 없음".
- **PR-3(#5-2 알림 목록)과 겹침:** `order_db_extra.sql`의 `fn_notify_change`(PR-3은 alert 가지, #12는 stock_close 가지)와 `admin_action` CHECK, `web/app.py` · `core/snapshot.py` · `static/admin/`. PR-3은 5회차에 #9 · #10 위(`feat/sprint5-mode-gate`에서 딴 브랜치)에 먼저 들어갑니다(2026-12-03). #12 구현(6회차)은 PR-3 위에서 시작하고, `fn_notify_change`는 PR-3의 alert 가지 뒤에 stock_close 가지를 더합니다.
- #10(모드 게이트)은 구현됨(`feat/sprint5-mode-gate`, 2026-12-03). 이 문서와 겹치는 파일은 없습니다.

### 확정 뒤 남는 바깥 일 (2026-12-03)

추천안으로 확정해도 이 문서 밖에서 처리할 일입니다. 모두 6회차 구현 계획 전에 끝내는 것이 목표입니다. 2026-12-08: 시트 요청 · Q-08 · C-10 · C-11 팀 확인은 6회차 주에 처리합니다(9-3). 나머지(Q-01 · Q-07 · C-12 한계)는 7회차 구현 때 합니다.

- **시트 수정 요청 (사용자가 함, 한 번에):** 기능 목록은 Google 시트가 원본입니다. 다음 셋을 함께 요청합니다.
  - OMS-18 · CEN-13 비고: D-18 ②(로드맵 721행)
  - OMS-18 비고(C-1e): 마감 중 주문 503 `SERVICE_PAUSED`는 "마감 중에도 접수는 받음"과 다르므로 "첫 마감 구현은 서비스 정지로 대신해 접수도 막힘, `SetAssignHold` 뒤 원래대로"
  - C-3: "첫 마감 구현은 재확인 취소 없음"
- **C-6 · Q-08 (사용자에게 물음):** C-6 (가)는 열린 Q-08(관리자 알림 길 · 알림 해결 조건)과 닿습니다. 이 설계는 추천안("확정 화면에서만, 마감 대상 알림만, 차감 안 함 계열로 닫음")을 전제로 하고, `docs/설계/설계_검토_사항.md` Q-08의 상태는 6회차 구현 전에 사용자에게 확정을 묻습니다. 짐작해 Q-08을 닫지 않습니다. (2026-12-03 사용자: Q-08은 #12 구현 전에 정함)
- **C-10 · C-11 팀 확인:** 임시 값(차이 상품 3개 · `MANUAL` · 사유 일곱 값)으로 확정했고, 현장 운영 의견은 6회차 구현 전에 팀에 묻습니다. 의견이 다르면 C-10은 상수, C-11 사유 목록은 CHECK · 화면 · 시험을 고칩니다.
- **Q-01 취소 길 (2026-12-03 사용자 안):** central과 브리지가 fleet의 배정 상태판 `/fleet/assignments`를 구독해 취소를 판단합니다(브리지는 DB에서 모두 접수됨인지, central은 배정판에 없는지 보고 주문판에서 뺌). fleet 파일은 고치지 않습니다. fleet이 묶는 순간과 겹치는 짧은 틈은 막지 않고 주의로 둡니다(`docs/설계/설계_검토_사항.md` Q-01, 상태 제안). 6회차에 G-6 · C-3 (나)의 취소를 이 길로 붙입니다.
- **#16 · #15 개발 요청 (6회차, 문서 하나):** G-9(풀 수 없는 HELD)는 #16(fleet 재시작 복구) · #15(시험 모드 장애 입력) 결과에 달립니다. 두 항목은 "개발 요청" 문서 하나로 묶어 6회차에 담당자에게 요청합니다(담당은 로드맵 3장 #16 · #15 행). 결과가 나오면 G-9와 C-3을 다시 봅니다. Q-01 사용자 안은 fleet이 내는 `/fleet/assignments`에 기대므로, 그 토픽을 계속 내 달라는 것만 알립니다.
- **Q-07 남은 것 갱신 (구현 때):** C-8 (가)가 `work_state.close` 칸 모양을 정했습니다. `설계_검토_사항.md` Q-07 "남은 것"에서 마감 진행 칸을 지우고 명세 3.1에 넣는 일은 6회차 구현 커밋에서 합니다(인터페이스를 바꾸는 커밋에서 명세를 함께 고치는 규칙).
- **C-12 한계 · 로드맵 (구현 때):** 넣지 않는 B1 · E11 · A7은 6회차 구현 때 로드맵 8장 한계(L-nn)로 적습니다. C-5의 `STOCK_SHIP_FAILED`(V3 범위 넓힘)도 그때 로드맵 D-17 줄에 더합니다.

## 8. 확인 필요

- ~~5회차 끝 날짜 · 시연에 마감이 들어가는지(이전 메모 1번).~~ **해소 (2026-12-03):** 5회차에 마감을 구현하지 않으므로 시연에 들어가지 않습니다.

아래는 모두 **6회차 구현 계획 전에 확인**합니다.

- `RunModeSync.is_applied`가 "central이 `PAUSE` 주문판을 냈다"까지 뜻하는지. [#9] 4.2는 "바뀌었고 RUNNING이면 바로 다시 냄"이라 SYNCING 중 반영은 주문판 발행 전일 수 있습니다. 그때는 `hold_acked_at`을 RUNNING에서만 적어야 하는지 계획 때 central 코드로 확인합니다. 2026-12-08: 모드 전환도 같은 질문에 기대므로 6회차 C-15 설계 때 확인합니다(9-1).
- 보류 직전에 묶인 건의 `ASSIGNED` 보고가 10초 안에 오는지. `report_retry_max_s`는 "간격의 상한"이라 여러 번 실패하면 더 늦을 수 있습니다(그래도 확정 검사가 막음).
- [DB] 4.12의 "결품 사전 확인"이 `v_in_flight`를 쓰는 코드가 어디에 있는지(브리지에서 못 찾음).
- 가짜 fleet(`tools/fake_fleet.py`)이 `PAUSE`를 지키는지(파일에 `PAUSE` · `run_mode` 0건). 손 시험을 진짜 fleet으로 할지 정해야 합니다. 2026-12-08: 지금 위치는 `pc/service_bridge/service_bridge/tools/fake_fleet.py`이고 여전히 0건입니다. 6회차 C-15에서 정지 처리를 더하므로 손 시험은 가짜 fleet으로 할 수 있게 됩니다(9-1).
- 확정 트랜잭션이 HTTP 2초 안에 끝나는지(상품 수 · 대기 주문 수에 달림).
- 관리자 스토리보드 7번 탭의 담당과, 화면 글을 이번에 고칠지(#9는 스토리보드 용어를 #14로 미룸).
- `alert.code`에 CHECK가 없는 것을 확인했습니다(`rm:order_db_extra.sql:45-47`은 level · status만). 새 코드를 더해도 DB는 막지 않습니다.

## 9. 6회차에 앞당기는 것과 7회차로 두는 것 (2026-12-08)

2026-12-08 사용자 결정입니다. 마감 구현은 6회차 로드맵 U-10대로 7회차(다음 회차)로 미룹니다. 6회차에는 구현하지 않고, 앞당길 수 있는 것만 추천안대로 합니다. 4장의 결정은 바꾸지 않습니다.

### 9-1. 6회차 모드 전환(C-15)에서 함께 만드는 것

모드 전환(D-16, 6회차 로드맵 C-15)도 마감처럼 "서비스 정지 → 진행 건이 끝나기를 기다림"으로 움직입니다. 그래서 C-15에서 아래 다섯 가지를 마감도 그대로 쓰게 만듭니다. 이름 · 자리는 C-15 설계 문서에서 정합니다.

| 상황 | 6회차 C-15에서 하는 것 | 7회차 마감에 남는 것 |
|---|---|---|
| `v_in_flight`는 시작된 나뉜 주문의 남은 RECEIVED 건도 셉니다. 정지(`PAUSE`) 중에는 fleet이 그 건을 묶지 않으므로, 모드 전환이 이 뷰로 기다리면 끝나지 않습니다. G-2와 같은 문제입니다. | C-2 (가)의 뷰 `v_close_blocking`(ASSIGNED · FILLING · FILLING_PAUSE · TRANSPORTING · HELD)을 만들고 전환 조건에 씁니다. 기존 트리거 · 뷰는 고치지 않습니다. | `fn_close_guard` 두 줄을 새 뷰로 바꾸고 `test_close.py:52`를 뒤집음 |
| 모드 전환 화면의 "진행 주문 n건 대기"와 마감 화면의 기다리는 중(남은 운반 건 · 막힌 이유, G-9)은 같은 계산입니다. | 남은 운반 건과 막힌 이유(HELD 사유 등)를 내는 공용 함수를 브리지 core에 만듭니다. | 마감 API의 기다리는 중 표시와 409 `CLOSE_BLOCKED`의 `IN_FLIGHT{trip_ids}`가 이 함수를 씀 |
| 전환 중에 마감을 시작하거나 마감 중에 전환하면 정지 · 재개가 꼬입니다. 마감 확정은 시작 전 값(`run_mode_before`)으로 되돌리고(C-1c), 전환은 스스로 정지를 겁니다. | C-15 설계 문서에 두 가지를 적습니다. ① 전환 상태를 마감이 읽을 수 있는 곳에 둡니다. ② 진입 · 해제 마감이 들어갈 단계 자리를 둡니다(9-2). 서로 막는 코드는 넣지 않습니다(6회차에는 마감이 없음). | 마감 시작은 전환 중이면 거절, 전환 시작은 마감 중이면 거절. 거절 코드는 그때 명세에 먼저 적음(IR-91) |
| 가짜 fleet(`pc/service_bridge/service_bridge/tools/fake_fleet.py`)에 `PAUSE` · `run_mode` 처리가 없습니다(8장). 이대로는 모드 전환의 기다림도 가짜로 시험할 수 없습니다. | 정지 중에는 새로 묶지 않게 고칩니다. 주문·운영 관제 담당 파일입니다. | 6장 손 시험을 가짜 fleet으로 할 수 있음 |
| `RunModeSync.is_applied`가 central이 정지 주문판을 낸 것까지 뜻하는지 모릅니다(8장). central은 SYNCING 중에도 작업 모드를 바꿔 두고, RUNNING일 때만 바로 다시 냅니다(`pc/central/central/central_node.py:112-128`). | C-15 설계 때 central 코드로 확인합니다. 전환도 "central이 정지를 반영함"에 기대기 때문입니다. | 확인 결과로 C-1b의 `hold_acked_at` 조건(RUNNING에서만 적을지)을 정함 |

- **전환 조건과 마감 조건의 차이:** 6회차 전환 조건은 이 뷰 그대로여서 재배정 대기(로봇 없는 FILLING_PAUSE)도 전환을 막는다고 적었으나, 6회차 로드맵 U-12(정함 2026-12-08)와 fleet 문서 F-19가 재배정 대기를 진행 건에서 빼기로 했습니다(브리지 조건 검사 C-15). 이 문장은 그 전 판의 기록입니다. 재배정 대기를 되살리는 길(`hello.py` 부분, C-04 · C-01)이 조정 시 일정안(로드맵 4-4-2)에서 다음 주로 가면 그만큼 늦어질 수 있습니다. 그때 공용 함수가 마감과 전환을 나눠야 합니다. 마감에서 재배정 대기를 막을지는 정하지 않았습니다. 7회차 구현 계획 때 사용자에게 묻습니다.
- **6회차 C-15에 더해지는 품:** 뷰 하나(DB 시험 포함), 공용 함수 하나, 가짜 fleet 정지 처리입니다. 일정이 넘쳐도 가짜 fleet 정지 처리는 가장 늦게 뺍니다. 이것이 없으면 C-15를 가짜로 시험할 수 없습니다.

### 9-2. 마감 없는 모드 전환 (6회차 한계)

- [DB] 5절은 모드 전환에 마감을 붙입니다. 시험 모드에 들어갈 때 정상 DB에서 `TEST_ENTRY` 마감을 확정하고, 그 실사 수량으로 시험 DB의 재고를 만듭니다. 시험 모드를 풀 때 정상 운영은 `OPS_RESUME` 마감 진행 중(배정 보류)으로 켜집니다. 5회차 로드맵 D-16a(2026-12-01)는 이것을 "진입 · 해제 때의 마감 강제는 E(마감)와 함께 정한다"고 미뤄 두었습니다.
- 6회차 모드 전환은 마감 없이 합니다. 그래서 두 가지를 받아들입니다.
  - 시험 진입 전 정상 DB의 재고와 실물이 어긋나도 사람이 맞춥니다. 시험 DB 재고는 지금처럼 시험 DB를 만들 때 넣습니다.
  - 시험 모드를 풀면 정상 운영이 배정 보류 없이 바로 켜집니다. 시험 중 실물이 바뀌었으면 사람이 확인한 뒤 [작업 시작]을 누릅니다.
- 7회차 마감 구현에서 진입 · 해제 마감을 붙입니다. DB에는 이미 `stock_close.close_kind`의 `TEST_ENTRY` · `OPS_RESUME`와 `fn_count_guard`의 `TEST_RUN` 규칙이 있습니다.

### 9-3. 6회차 주에 처리하는 바깥 일 (사람 일)

| 상황 | 6회차 주에 하는 것 |
|---|---|
| 시트 수정 요청 셋이 남았습니다. OMS-18 · CEN-13 비고(D-18 ②), 마감 중 주문 접수 막힘(C-1e), 재확인 취소 없음(C-3)입니다. | 7장의 글로 한 번에 요청합니다(사용자 → Google 시트). |
| Q-08(관리자 알림 길 · 해결 조건)이 열림입니다. 사용자는 "#12 구현 전에 정함"이라고 했습니다(2026-12-03). C-6이 이 추천안을 전제로 합니다. | 6회차 주에 사용자에게 확정을 묻습니다. 짐작해 닫지 않습니다. 6회차 로드맵 U-04(받는 길만 먼저 닫음)와 같이 봅니다. |
| C-10(U7 화면 차이 경고 기준) · C-11(U9 마감 주기 · 사유 목록)은 팀 확인이 남았습니다. | 12-10(수) 팀원 개발 시작 때 C-10 · C-11 두 표를 보여 주고 묻습니다. |

### 9-4. 7회차로 두는 것

- **DB 층 고침:** G-2의 트리거 쪽, G-3(C-4: `book_qty` 찍기, 7001 잠금 순서), G-8(재실사 이력 표, `admin_action` 새 값), 도우미 고침입니다. 결정은 끝났고 담당 파일 안의 일이지만 세 가지 까닭으로 미룹니다.
  - 12-12 4차 연동 시험 전에 DB 스키마를 바꾸는 위험이 있습니다.
  - 6회차 줄 B · C(C-04 · C-05)가 `admin_action` CHECK를 고치면 같은 줄과 겹칩니다.
  - 6회차 일정이 이미 가득합니다.
  - 7회차 첫 일감으로 둡니다.
- **구현 계획:** 12-12 시험 뒤 여유가 있으면 이 문서로 씁니다. 여유가 없으면 7회차 첫날 씁니다.
  - 순서는 DB → 브리지 core → 브리지 보내기 → 웹 → 화면입니다.
  - 각 단계에 6장 시험을 붙입니다.
  - 9-1에서 확인한 결과를 반영합니다.
- **API · 거절 코드 · `work_state.close` 칸을 명세에 적는 일:** "인터페이스를 바꾸는 커밋에서 명세를 함께 고친다"는 규칙대로 7회차 구현 커밋에서 합니다(IR-91, Q-07 갱신 포함).
