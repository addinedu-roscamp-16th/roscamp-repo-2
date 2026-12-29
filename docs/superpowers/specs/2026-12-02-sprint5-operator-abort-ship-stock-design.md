# 스프린트 5 — 개발자 강제 종료 주문 쪽(#4)과 출고 재고 빼기(#6) 설계

- 날짜: 2026-12-02
- 작성: 주문·운영 관제 담당(AI 작성, 사용자 승인 대상)
- 브랜치: `feat/sprint5-order-manage` (`dev` + PR #28 · #29 · #30 포함)
- 근거: [주문·운영 로드맵](../../../reports/스프린트_5회차/주문-운영-로드맵.md) v1.7 — B절(D-05 ~ D-09, D-05a ~ D-05e), 구현 가이드 3장 #4 · #6 행, 7장, 8장. 주문 DB 설계 [2026-11-18-order-db-design.md](2026-11-18-order-db-design.md) "재고 차감" · "출고 차감이 재고 0 아래로 가면". [백엔드 검토 목록](../../설계/백엔드_검토_목록.md) E9 · E10.

## 1. 왜 하는가

- **#4:** 11-30 실물 시험처럼 양팔이 멈춰 담기가 진행되지 않으면, 지금은 fleet과 DB를 다시 켜야 시험을 이어 갈 수 있다. Phody 앱의 "개발자 강제 종료"(`FillBasket` 결과 `OPERATOR_ABORT`)를 받으면 주문 쪽이 그 운반 건을 바로 끝 상태로 보내, 다시 켜지 않고 시험을 이어 간다(로드맵 "B의 목적"). 팔 관제 쪽은 PR #30(박정욱 님)으로 이미 이 브랜치에 있다. 이 설계는 그 나머지인 주문 코어 · 보고 큐 · 브리지 · DB 몫이다.
- **#6:** 출고해도 재고가 줄지 않는다(11-30 "재고 그대로", 기능 OMS-06). 실제 브리지에 재고 빼기가 없고 가짜 central에만 있다.
- **기한:** 2026-12-04(금) 오전 Phody 함께 실물 시험(로드맵 #8) 전에 이 브랜치에 들어가 있어야 한다. 그 뒤 #7 스크립트, 그 뒤 #4 · #6 · #7을 `dev`에 PR(사용자 계획, 2026-12-02).

## 2. 목표 · 하지 않을 것 · 실패로 보는 것

**목표**
- G1. 담기 결과 `OPERATOR_ABORT`를 받으면 다시 담지 않고 끝낸다. 담은 합계 0 → `CANCELLED / OPERATOR_ABORT`, 1 이상 → 출고 뒤 `PARTIAL / OPERATOR_ABORT`(전량을 담았어도 PARTIAL, D-07 2026-12-02).
- G2. 운반 건이 SHIPPED · PARTIAL이 되는 순간, 브리지가 같은 트랜잭션에서 상품마다 담은 수만큼 재고 원장에 출고 줄(`SHIP`)을 쓴다.
- G3. 재고가 모자라도 출고 상태는 언제나 저장된다. 재고는 0까지만 빼고, 모자란 수는 `NEGATIVE_STOCK` 알림에 남긴다(E10 (b), 2026-12-02 사용자 결정).
- G4. 같은 운반 건 · 같은 상품을 두 번 빼지 않는다(E9).

**하지 않을 것 (이번 범위 밖)**
- 고객 알림의 "일부 출고 · 취소" 종류(`customer_notice` `kind`, Q-07). 강제 종료는 개발용 조치라서.
- 관리 명령 API · 관리자 버튼 · `force_partial` 처리(#5). 강제 출고 계열의 재고 빼기: #5는 `ReportTrip` 경로로 같은 함수(`ship_stock`)를 지나므로 따로 부르지 않는다(#5 설계 4.8, 2026-12-02). 강제 처리로 생긴 끝 상태도 fleet의 `ReportTrip` → `apply_report`를 지나 이 설계의 재고 빼기를 그대로 탄다.
- 늦은 보고(`LATE_REPORT`)의 "관리자 확인 뒤 차감"(설계 문서 :483). 확인 화면이 #5 · #12 몫이라 이번에는 알림만 남는다.
- 재고 부족 알림을 화면에 보이기(지금 관리자 화면 알림 칸은 고정 문구), 알림 자동 해결, 재고 바로잡기 화면, 출고 뒤 `LOW_STOCK` 다시 판단. #5 · #12.
- 가짜 central(`sim/fake_robots/fake_central_node.py`)의 재고 규칙 고치기. 박정욱 님 파일이라 메모만 남긴다(9장).
- DB 없는 브리지 대역(로드맵 6장). 별도 작업.

**실패로 보는 것 (돌아가도 틀린 것)**
- 브리지가 재고 문제 때문에 `ReportTrip`을 거절하거나 `DB_ERROR`를 되풀이해, fleet이 같은 보고를 끝없이 다시 보내는 것. 출고 상태가 저장되지 않으면 B의 목적과 반대다.
- 원장 행 없이 재고만 빠지는 것, 같은 출고가 두 번 빠지는 것.
- 강제 종료 뒤 남은 상품으로 담기를 다시 보내는 것(PR #30 약속 문서가 경고한 일).

## 3. 제약

- 원장(`stock_ledger`)에 넣는 것만이 재고를 바꾸는 길이다. BEFORE INSERT 트리거 `fn_ledger_before_insert`가 7001 공유 잠금을 잡고 `product.stock_qty`를 고친다(`design/db/order_db_extra.sql:151-234`). 직접 `UPDATE product`는 `fn_product_stock_guard`가 막는다.
- 원장 제약: `change_qty <> 0`, SHIP이면 `trip_id` 있음 · `change_qty < 0` · `reason` NULL, `qty_after >= 0`, `product.stock_qty >= 0`(`ck_product_stock_qty`).
- **원장에 `INSERT ... ON CONFLICT`를 쓰지 않는다.** BEFORE 트리거가 충돌 판정보다 먼저 재고를 바꿔, 행은 버려지고 재고만 빠진다(토의자 1 · 3).
- Q25-4(G2, 로드맵 #13, 5회차는 남는 시간에 따라): 나중에는 브리지 계정에 `product` 권한을 주지 않고, 원장 트리거를 `SECURITY DEFINER`로 바꿔 그 트리거로만 재고를 바꾼다(`docs/설계/설계_검토_사항.md:282-283`). 지금은 트리거가 DEFINER가 아니고(`order_db_extra.sql:151`) 브리지 계정이 권한을 다 가진다. 이 설계는 **지금과 G2 뒤 모두에서 돌도록** 상품 행을 `FOR UPDATE`로 잠그지 않는다(G2 뒤에는 그 권한이 없음). `SELECT stock_qty`는 접수(`intake.py`)도 쓰므로 G2 뒤에도 남는다. 트리거 DEFINER 전환은 이번 범위가 아니다. G2가 권한을 거둘 때 DEFINER 전환을 먼저 해야 한다는 점은 G2 몫이다(거꾸로 하면 원장 INSERT가 42501로 실패해 `DB_ERROR`가 되풀이됨).
- 브리지 보고 처리의 잠금 순서(SB-05): 7001 공유 → `orders` FOR UPDATE → `trip` FOR UPDATE(`pc/service_bridge/service_bridge/core/reports.py:51-56`). 출고 줄은 그 뒤 **`product_id` 순서로** 쓴다(교착 방지).
- `run_tx_guarded`는 잠금 대기 · 교착(55P03 · 40P01)을 한 번 다시 하고, 그래도 실패하면 `accepted=false, DB_ERROR`로 답해 fleet이 같은 번호로 다시 보낸다(`core/retry.py`).
- `commands.py`(`ReportOrderCmd`)는 박정욱 님 파일. `end_reason` 칸을 더하는 것은 F4-R8에서 동의받음(PR #30 설명).
- `sim/fake_robots/`는 박정욱 님 파일. 가짜 작업대 강제 종료 고장 종류는 "없다"는 답(F4-R6)을 받아 로드맵 7장대로 이쪽이 만든다.
- DB 정의(SQL 파일)를 바꾸면 시험 · 개발 DB를 다시 만들어야 한다(compose DB는 tmpfs).

## 4. 짓는 방법 (검토한 안)

### 4.1 #6 재고가 모자랄 때 (E10)

| 안 | 내용 | 판단 |
|---|---|---|
| (a) 설계 문서안 | 그 상품은 빼지 않고 출고 기록만 남김, `NEGATIVE_STOCK` 알림, 관리자가 맞춘 뒤 차감 | 원장 출고 줄 = 담은 수라 원장 뜻이 깨끗함. 하지만 장부가 실제보다 많이 남아 다음 주문이 계속 접수되고, 알림이 화면에 안 보이는 5회차에는 아무도 모름. "맞춘 뒤 차감"은 실사로 맞춘 다음 또 빼면 두 번 빠지는 함정(토의자 2) |
| **(b) 0까지만 빼기 (채택)** | 있는 만큼만 빼고(`SHIP` = −min(담은 수, 재고)), 모자란 수를 알림 `detail`에 남김. 바로잡기는 재고 실사로 덮음 | 장부가 0이 되어 다음 주문이 재고 부족으로 막히고 `LOW_STOCK`이 생겨 바로 드러남. 가짜 central과 같은 결과. 대가: 원장 출고 줄이 담은 수와 다를 수 있음 |
| (c) 보고 거절 | 재고 부족이면 `accepted=false` | 세 토의자 모두 반대. fleet이 끝없이 다시 보내고 출고 상태가 멈춤 |

토의자 3명(DB 정확성 · 운영 흐름 · 범위와 시험) 검토 뒤 사용자가 (b)를 골랐다(2026-12-02). **(b)에서 원장 `SHIP` 줄의 뜻은 "출고 때 장부에서 실제로 뺀 수"다.** 실제로 나간 수는 `trip_item.qty_placed`가 원본이고, 둘의 차이(모자란 수)는 `NEGATIVE_STOCK` 알림에 있다.

### 4.2 #6 재고 빼기를 어디서 하는가

| 안 | 판단 |
|---|---|
| **브리지 `apply_report` 안, 상태가 끝 상태로 바뀌는 같은 트랜잭션 (채택)** | 설계 문서가 정한 자리. 번호 비교 · 잠금 · 전이 검사를 그대로 탐 |
| DB 트리거(`trip` 상태 변경 때) | 트리거가 늘어나고, 재고 부족을 알림으로 돌리는 분기와 Python 쪽 오류 나누기가 어려움. 버림 |
| 별도 비동기 작업 | 출고와 재고가 어긋나는 틈이 생김. 버림 |

### 4.3 #4 강제 종료를 주문 코어에서 표시하는 방법

| 안 | 판단 |
|---|---|
| **주문 기록에 "강제 종료" 표시를 두고, 끝 보고 때 상태 · 사유를 정함 (채택)** | 출고는 교환(`ArmSwapResult`) 때 나므로 그때까지 표시가 남아야 함. `missing`을 "요청 − 담은 수"로 정하면 기존 `step` → `_finish_fill` 흐름을 그대로 탐 |
| 결과를 받자마자 별도 끝내기 흐름 | 출고 · 교환 흐름을 다시 만들어야 함. 버림 |

## 5. 설계 — #4 개발자 강제 종료 (주문 쪽)

### 5.1 주문 코어 (`pc/fleet_core/fleet_core/orders/orchestrator.py`)

- 주문 기록(`b`, 운반 건 하나)에 강제 종료 표시를 둔다(예: `aborted: bool = False`, 이름은 만드는 사람 몫).
- `ArmFillResult` 처리(지금 `:275-293`)에서 `success=False`이고 `reason == "OPERATOR_ABORT"`이면:
  - 담은 수는 지금처럼 `report.placed`를 더한다(`placed_confirmed`는 쓰지 않음).
  - `b.missing = items − placed`로 정한다. 쥔 상품(`uncertain`)은 담은 수에 없으므로 자연히 못 담음이 된다(D-05a).
  - `b.aborted = True`.
  - **`ArmFailedCmd`를 보내지 않는다.** (PR #30에서 팔 쪽도 재시도를 막았지만, 주문 쪽도 보내지 않는 것이 약속이다.)
  - 그 뒤 기존 흐름: `step`이 남은 것(items − placed − missing)이 없음을 보고 `_finish_fill`로 간다.
- `_finish_fill`: 담은 합계 0이면 `CANCELED` 끝 보고, 아니면 출고로. 지금 코드 그대로.
- 출고 때 끝 상태(`ArmSwapResult`, 지금 `:368`): `PARTIAL if b.missing or b.aborted else SHIPPED`. 전량을 담아도 강제 종료면 PARTIAL.
- `_report_final`: `ReportOrderCmd`에 `end_reason="OPERATOR_ABORT"`를 싣는다(`b.aborted`일 때만). SHIPPED는 사유 없음.
- 쥔 채 락 해제 표시(`ArmFillResult.held`)는 주문 쪽에서 따로 다루지 않는다. 팔 쪽이 `WARN FILL_ABORTED` 내용에 적는다(PR #30).
- **시간 초과 뒤 온 강제 종료 결과 (검토자 확인, 2026-12-02):** 팔 쪽은 시간 초과 때 목표를 취소하고 결과를 기다린다(`jobs.py:385-392`). 그 사이 결과가 오면 `ArmFillResult(reason=OPERATOR_ABORT)`를 넘긴 **다음** 같은 처리에서 `ArmFault`를 내 HELD로 보낸다(F4-R4, `jobs.py:138` · `next_after_fill`). 주문 코어의 `asked`는 아직 `fill`이라 결과를 받는다. 그래서:
  - 강제 종료 표시 전의 `missing`을 기억해 둔다.
  - 같은 운반 건에 `ArmFault`가 이어 오면 강제 종료 표시를 지우고 `missing`을 되돌린다. 그러면 HELD 뒤 [복구] · 강제 출고(#5)가 지금처럼 남은 상품을 본다.
  - 팔 쪽 파일(박정욱 님)은 고치지 않는다.

### 5.2 fleet 안의 명령 칸 (`pc/fleet_core/fleet_core/common/commands.py`)

- `ReportOrderCmd`에 `end_reason: str = ""`를 더한다. fleet 안에서만 쓰고 central로 가는 `ReportOrder` 요청에는 싣지 않는다(인터페이스 변경 없음).
- `OPERATOR_ABORT` 상수를 둘 곳은 만드는 사람 몫(팔 쪽 `fill_outcome.ABORT`와 같은 값).

### 5.3 보고 큐 (`pc/fleet_manager/fleet_manager/report_queue.py:181-189`)

- `ReportOrderCmd` → `ReportTrip` 변환에서:
  - `CANCELED` → `CANCELLED`, 사유는 `end_reason`이 있으면 그것, 없으면 지금처럼 `NOTHING_TO_FILL`.
  - `PARTIAL` · `SHIPPED` → 사유 `end_reason`(SHIPPED는 비어 있음).
  - `HELD` → 지금처럼 `hold_reason`.
- `adapters.trip_status`(`adapters.py:328`)도 같은 규칙으로 맞춘다(지금 시험에서만 부름, F4-R8).

### 5.4 브리지 · DB 사유

- `TRIP_REASONS`(`pc/service_bridge/service_bridge/core/transitions.py:13`)에 `OPERATOR_ABORT`를 더한다(14개).
- DB `ck_status_history_reason`(`design/db/order_db_extra.sql:39-41`)에 `OPERATOR_ABORT`를 더하고, `order_db.sql:282`의 칸 설명도 고친다.
- 허용 전이는 그대로 된다: `FILLING → CANCELLED`, `FILLING → TRANSPORTING → PARTIAL`.

### 5.5 가짜 작업대 · 시나리오 (`sim/fake_robots/`)

- 가짜 작업대 고장 종류에 강제 종료를 더한다(지금 `arm_fail` · `swap_partial`, `motion.py:324-340`, `fake_workcell_node.py:234`). 정해진 때 담기 목표를 `success=false, reason=OPERATOR_ABORT`, 그때까지 담은 수로 끝낸다. 쥔 상품(`uncertain`)을 실을 수 있으면 싣는다.
- 시나리오(`sim/fake_robots/scenarios/`): 담은 수 ≥ 1, 0개, 쥔 상품 있음. 기대: 0개는 취소, 나머지는 일부 출고, `WARN FILL_ABORTED` 사건, 끝난 뒤 작업대가 다시 열림. 가짜 central이 받는 `ReportOrder`에는 사유 칸이 없고 가짜 시나리오에서 브리지는 운반 건을 모르므로, **사유(`OPERATOR_ABORT`)는 시나리오가 아니라 단위 시험(주문 코어 · 보고 큐 · 브리지)으로 확인한다.**
- 고장 종류 이름 · YAML 칸 모양은 기존 `arm_fail`을 따르고, 정하는 것은 만드는 사람 몫.

## 6. 설계 — #6 출고 재고 빼기

### 6.1 어디서 부르는가

- `apply_report`(`reports.py`)에서 **상태가 바뀌고 새 상태가 SHIPPED · PARTIAL일 때만**, 이력 · 주문 요약을 쓴 같은 트랜잭션에서 부른다.
- 같은 상태 보고(`rep.status == cur`)에서는 부르지 않는다(E9 "같은 상태 경로는 차감하지 않음").
- 함수는 새 파일(예: `core/stock.py`)에 `ship_stock(conn, trip_id, order_id)` 같은 이름으로 둔다. 보고 객체가 아니라 운반 건 id를 받게 둔다(웹이 끝 상태를 직접 쓰는 길이 나중에 생겨도 다시 쓸 수 있게. 지금 #5 설계에는 그런 길이 없음).

### 6.2 상품마다 하는 일 (`product_id` 순서)

대상: 그 운반 건의 `trip_item` 가운데 `qty_placed > 0`인 행.

1. 이미 그 (운반 건, 상품)의 `SHIP` 줄이 있으면 건너뛴다(`SELECT EXISTS`). `ON CONFLICT`는 쓰지 않는다.
2. SAVEPOINT 안에서 `SHIP` 줄(`change_qty = −qty_placed`)을 넣는다.
3. `ck_product_stock_qty`(또는 예비로 `ck_stock_ledger_qty_after`) 위반이면 — 재고 부족:
   - SAVEPOINT로 되돌린다.
   - 지금 재고 `s`를 읽는다(`SELECT stock_qty`).
   - `s > 0`이면 새 SAVEPOINT에서 `change_qty = −s`, `note`에 "모자람 n"을 적어 넣는다. 그 사이 다른 출고가 재고를 줄여 다시 위반이면 1회 더 읽고 시도한다. 그래도 위반이면 일시적 충돌로 보고 밖으로 올린다(→ `DB_ERROR`, fleet이 다시 보냄. 다시 올 때는 1번이 이미 들어간 줄을 건너뛰지 않으므로 처음부터 다시 함).
   - `s = 0`이면 줄을 넣지 않는다(`change_qty <> 0`).
   - `NEGATIVE_STOCK` 알림을 연다(6.3).
4. 그 밖의 무결성 오류(SQLSTATE 23xxx)면 — 늘 같은 결과가 나는 오류이므로 SAVEPOINT로 되돌리고 `STOCK_SHIP_FAILED` ERROR 알림을 열고 다음 상품으로 간다. **출고 상태는 저장된다.** 버그일 수 있으므로 ERROR 로그도 남긴다.
5. 잠금 대기 · 교착 · 연결 오류 같은 일시적 오류는 잡지 않고 올린다(→ `run_tx_guarded`가 다시 하거나 `DB_ERROR`).

오류 나누기는 `CheckViolation`의 제약 이름(`e.diag.constraint_name`)과 표(`table_name`)로 한다. 트리거 정책의 `RAISE ... USING ERRCODE = 'check_violation'`은 제약 이름이 비어 있으므로 3번이 아니라 4번으로 간다(토의자 1. 시험으로 못 박음). 지금은 SHIP을 막는 트리거 정책이 없다.

구현 주의: SAVEPOINT(`with conn.transaction():`) 블록 **바깥**에서 예외를 잡아야 되돌림이 된다.

### 6.3 `NEGATIVE_STOCK` 알림

- 운반 건 · 상품마다 하나: `event_id = 'NEG:{trip_id}:{product_id}'`, 같은 번호가 이미 있으면 새로 열지 않는다(알림 표의 `event_id UNIQUE`, `ON CONFLICT (event_id) DO NOTHING` — 알림 표에는 써도 된다. 원장과 달리 BEFORE 트리거가 재고를 바꾸지 않음). 늦은 보고의 `LATE:...` 방식과 같다.
- `level='ERROR'`, `source='order_service'`, `order_id` · `trip_id` · `product_id` 채움.
- `detail`: 담은 수, 뺀 수, 모자란 수, 뺄 때의 재고, 보고 `(epoch, n)`, 끝 상태.
- 자동 해결 없음. 바로잡기는 재고 실사(수시 조정)로 덮고 알림을 손으로 닫는다(5회차는 SQL 절차, 9장).

### 6.4 재고 적음(`LOW_STOCK`) 다시 판단 — 이번에 하지 않음

- 설계 문서는 원장 기록마다 `LOW_STOCK`을 다시 판단하라고 하지만(:299), 기준값(`low_stock_threshold`) 기본이 0이고 seed도 바꾸지 않아 "기준 아래"가 생기지 않는다(검토자 확인). 지금 `LOW_STOCK` 알림은 접수 거절 횟수를 쌓는 용도다(`intake.py:190-203`).
- 재고가 0이 되면 다음 주문은 접수에서 재고 부족으로 거절되고, 그때 접수 쪽이 `LOW_STOCK`을 연다. (b)가 "바로 드러남"이라 한 것은 이 길이다.
- 출고 뒤 다시 판단 · 자동 해결은 기준값을 정하는 일과 함께 #12(마감 · 재고)로 미룬다.

### 6.5 끝난 운반 건의 같은 상태 보고

- 지금은 끝 상태(SHIPPED · PARTIAL · CANCELLED)에서도 같은 상태 보고가 더 큰 번호로 오면 수량(`qty_placed` · `qty_missing`)을 다시 쓴다(`reports.py:78-91`). 그러면 원장과 운반 건 수량이 어긋난다.
- 바꿈: **SHIPPED · PARTIAL**에서 같은 상태 보고가 **담은 수(`qty_placed`)가 다르면** 반영하지 않고 늦은 보고(`_late(..., "NOT_ALLOWED")`)로 돌린다. 담은 수가 같으면 지금처럼 번호(와 못 담은 수)만 고치고 `APPLIED`.
- CANCELLED는 바꾸지 않는다. 웹이 사용자 취소로 먼저 쓴 뒤 fleet이 같은 취소를 보내면 "번호만 갱신하고 ACK"(주문 DB 설계 :479)여야 하고, 원장과 어긋날 담은 수도 없다(검토자 지적).

### 6.6 가짜 central과 맞추는 곳 · 다른 곳

| | 브리지(이 설계) | 가짜 central(`_settle_stock`) |
|---|---|---|
| SHIPPED · PARTIAL에서 담은 수만큼 뺌 | 같음 | 같음 |
| 같은 끝 보고가 다시 와도 한 번만 | 같음 | 같음 |
| 모자라면 0에서 멈춤 | 같음 (+ `NEGATIVE_STOCK` 알림, 원장 줄) | 같음 (알림 · 원장 없음) |
| CANCELLED | 빼지 않음 | 담은 수만큼 뺌. 하지만 취소는 담은 수 0일 때만 나서 결과는 같음 |
| 못 담음(`missing`)이면 재고를 0으로 | 하지 않음 (재고 바로잡기는 관리자 실사 일) | 함 |

가짜 시나리오에서는 브리지가 모든 운반 건을 모르는 건(`NOT_FOUND`)으로 받으므로(로드맵 6장) 두 쪽이 같은 데이터를 다루지는 않는다. 비교는 단위 시험 기대값으로 한다.

## 7. 시험

**fleet (`pc/fleet_core`, `pc/fleet_manager`, pytest)**
- PR #30의 `test_orders_fill_ship.py::test_an_operator_abort_ends_the_fill_without_asking_again`의 `xfail(strict=True)` 표시를 지우고 통과.
- 주문 코어: 강제 종료 담은 수 ≥ 1 → 출고 뒤 `ReportOrderCmd(PARTIAL, end_reason=OPERATOR_ABORT)`; 전량을 담아도 PARTIAL; 0 → `CANCELED, end_reason=OPERATOR_ABORT`; 쥔 상품은 `missing`에 들어감; `ArmFailedCmd`가 나가지 않음; 강제 종료가 아닌 실패는 지금 동작 그대로.
- 시간 초과 뒤 강제 종료 결과 → `ArmFillResult` 다음 `ArmFault` → HELD, 강제 종료 표시 지워짐, `missing`이 표시 전 값(그 뒤 [복구]하면 남은 상품을 다시 물음).
- 보고 큐: CANCELED + `end_reason` → `CANCELLED / OPERATOR_ABORT`, `end_reason` 없음 → `NOTHING_TO_FILL`; PARTIAL + `end_reason` → 사유 실림; HELD 그대로.

**브리지 (`pc/service_bridge/test`, 실제 PG, `seeded` 재고 20)**
- 출고(SHIPPED) → 상품마다 SHIP 줄(−담은 수), `qty_after` 맞음, 담은 수 0인 상품은 줄 없음.
- 일부 출고(PARTIAL) → 담은 수만 뺌, 못 담음은 빼지 않음.
- 취소 · 보류 → 원장 줄 없음. `CANCELLED / OPERATOR_ABORT` 이력 사유가 저장됨(DB CHECK 통과).
- 같은 끝 보고 다시 옴(같은 번호 → DUPLICATE, 더 큰 번호 · 같은 수량 → APPLIED) → SHIP 줄이 늘지 않음.
- SHIPPED 같은 상태 보고가 담은 수가 다름 → 늦은 보고 알림, 수량 그대로. CANCELLED 같은 상태 보고는 못 담은 수가 달라도 `APPLIED`(알림 없음).
- 재고 부족: 재고 A=1(원장 반출로 낮춤)에서 A 2개 · B 1개 출고 → 상태 SHIPPED 저장, A는 −1 줄(`note` 모자람 1), B는 −1, A 재고 0, `NEGATIVE_STOCK` 1건(detail 모자람 1).
- 재고 0에서 출고 → 줄 없음, 알림 1건, 상태 저장.
- 같은 보고를 다시 보내도 `NEGATIVE_STOCK`은 1건.
- 미리 SHIP 줄이 있는 (운반 건, 상품) → 건너뜀, 상태 저장.
- 제약 이름 없는 23514(정책 RAISE 흉내)는 `STOCK_SHIP_FAILED`로 가고 상태는 저장됨.
- 다른 연결이 상품 행을 잠가 둠 → `DB_ERROR`, 풀린 뒤 다시 보내면 반영(기존 7001 시험 꼴, `test_reports.py:141`).
- 동시: 재고 1에서 두 운반 건이 각 1개를 동시에 출고 → 둘 다 SHIPPED, 원장 −1 줄 하나, 재고 0, `NEGATIVE_STOCK` 1건.
- 마감 진행 중 출고 → 빠짐(SHIP은 마감 중에도 받음).

**시나리오 (가짜 로봇, 시간이 되면)**
- 5.5의 강제 종료 시나리오 세 가지가 끝까지 돌고, 끝난 뒤 다음 주문을 받음.

**실물 (2026-12-04 Phody)**
- Phody 안내 문서의 시험 항목. 실제 브리지 · DB로 돌리므로 출고 때 재고가 빠지는지도 함께 본다.

## 8. 다른 문서 고칠 것

- 주문 DB 설계 `2026-11-18-order-db-design.md` "출고 차감이 재고 0 아래로 가면"(:481): (b)로 바꿈. SHIP 줄의 뜻, 상품마다 SAVEPOINT, 오류 나누기, 알림 번호, "맞춘 뒤 차감" 삭제(실사로 덮음).
- `docs/설계/백엔드_검토_목록.md` E9 · E10: 반영(#6)으로 표시.
- 로드맵: 3장 #6 행(가짜 central과 같은 곳 · 다른 곳), 8장 한계점 추가:
  - L-02: 재고 부족 알림 · 늦은 보고 알림은 관리자 화면에 보이지 않고, 바로잡기는 SQL로만(#5 · #12 전까지). 출고 뒤 `LOW_STOCK` 다시 판단 · 자동 해결도 없음(#12).
  - L-03: 마감 중 재고 부족이 생기면 수시 조정이 막혀 마감 확정을 못 함(V3와 부딪힘). #12 설계 때 정함.
- 개발자용 SQL 절차(재고 부족 바로잡기: 실사 · 수시 조정 줄 → 알림 닫기): `design/db/README.md` 또는 DB 접속 안내에 짧게.
- 기능 목록 OMS-06 메모(Google 시트, 사용자에게 수정 요청): "5회차 구현. 모자라면 0까지만 빼고 `NEGATIVE_STOCK`".
- 박정욱 님께 메모(6회차 협의 문서 또는 PR 설명): 가짜 central과 다른 점(6.6).

## 9. 만드는 사람에게 맡기는 것

- 이름: 주문 기록의 강제 종료 표시 칸, 브리지 재고 함수 · 파일, 가짜 작업대 고장 종류 이름, 시나리오 파일 이름.
- `NEGATIVE_STOCK` · `STOCK_SHIP_FAILED`의 `message` 문구와 `detail` 칸 이름(6.3의 값은 들어 있어야 함).
- 시험 파일을 새로 만들지 기존 파일에 넣을지.
- 커밋 나누기(권장: 주문 코어 · 보고 큐 → 브리지 사유 · DB 사유 → 재고 빼기 → 같은 상태 보고 → 가짜 작업대 · 시나리오 → 문서).

## 10. 이 설계에서 정한 것 (사용자 확인 대상)

검토자(만드는 사람 관점, 2026-12-02)의 질문 5개는 모두 아래처럼 정했다.

- 고객 알림 `kind`는 하지 않음.
- 끝 상태의 같은 상태 보고가 수량이 다르면 늦은 보고로 돌림.
- 출고 뒤 `LOW_STOCK` 다시 판단은 하지 않음(기준값 기본 0이라 생기지 않음, #12로). **(처음 안에서 바뀜)**
- 시간 초과 뒤 온 강제 종료 결과는 주문 코어가 이어 오는 `ArmFault`를 보고 표시를 되돌림(팔 쪽 파일은 고치지 않음).
- 끝 상태 같은 상태 보고 막기는 SHIPPED · PARTIAL의 담은 수만 봄. CANCELLED는 그대로.
- 원장 트리거 DEFINER 전환은 G2(#13) 몫. 이 설계는 상품 행을 잠그지 않아 그 전후 모두 돎.
- 시나리오는 상태 · `FILL_ABORTED`만 보고, 사유는 단위 시험으로 확인.
- 늦은 보고의 재고 빼기는 하지 않음(알림만).
- 재고 문제 아닌 무결성 오류도 알림으로 돌리고 출고 상태는 저장(토의자 1은 "버그이니 올려 보냄", 토의자 3은 "알림으로 돌림" — B의 목적에 맞게 3을 따름).
- 재고 부족 바로잡기는 "실사로 덮음"만. 설계 문서의 "맞춘 뒤 차감"은 지움.
- `NEGATIVE_STOCK`은 ERROR, 운반 건 · 상품마다 하나, 자동 해결 없음.
