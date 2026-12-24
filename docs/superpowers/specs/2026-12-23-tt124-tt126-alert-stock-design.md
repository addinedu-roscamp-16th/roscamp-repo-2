# 관리자 화면: 장애 알림과 로봇 상태 · 재고 목록과 입고 등록 설계 (TT-124 · TT-126)

- **판** v0.4 · 2026-12-24(목). v0.3에 통신이 끊긴 Pode의 [운행 복귀 확인](5-5)을 더했습니다.
- **쓴 사람** 주문·운영 관제 담당
- **기준 코드** `feat/sprint8-admin-map` `3cbd94b7`(PR #105 끝, 작업 브랜치 `feat/sprint8-alert-stock`이 이 커밋에서 시작). PR #104 · #100(TT-122 메뉴 분리)이 들어 있습니다. 줄 번호는 이 커밋 기준입니다.
  - 경로 줄임: `admin/…` · `common/…` · `test/…`는 `pc/service_bridge/service_bridge/web/static/` 아래, `web/…` · `core/…` · `ros/…`는 `pc/service_bridge/service_bridge/` 아래입니다.
- **근거**
  - 8회차 주문 · 운영 로드맵 v0.7 2장(TT-124) · 3장(TT-126), 개발 범위 검토(12-21) TT-124 · TT-126 절. 범위 검토는 git에 올리지 않는 `참고사항/`에 있어 필요한 내용을 본문에 옮겼습니다.
  - 주문 DB 설계(`docs/superpowers/specs/2026-11-18-order-db-design.md`)와 원장 제약 · 트리거(`design/db/order_db_extra.sql:93-106, 196-276`).
  - 재고 불일치 · 반출 설계 C-03(`docs/superpowers/specs/2026-12-09-sprint6-c03-stock-mismatch-design.md`).
  - 관리자 스토리보드 3 ~ 5번 탭(Pode · Phody · Phony 장애), 6번 탭(재고 · 이력).
- **사용자 결정(12-23)**
  - 두 일감을 함께 설계합니다. TT-125(결품 알림)는 이번 범위가 아닙니다.
  - 입고 사유는 정기 · 추가 · 기타(메모 필수)만 둡니다.
  - 반출 사유에 "입력 오류"를 더합니다. 잘못 넣은 입고 기록을 골라 그 수량 그대로 되돌립니다(DB는 그대로).
  - 카드로 옮겨 가기는 "옮겨 갈 대상을 잠시 기억" 방식(5장 가안)입니다.
  - 설계안은 하나, PR은 둘(TT-124 화면만 · TT-126 API · 명세 · 화면)입니다.
- **사용자 결정(12-24)**
  - 통신이 끊긴 Pode에도 [운행 복귀 확인]을 보여, 관리자가 그 Pode가 쥔 구역을 화면에서 풀 수 있게 합니다. PR ①에 넣습니다(5-5). 12-23 실물 시험에서 위치를 보고하지 못한 Pode 1이 작업대 구역(HALL · WORK_DOCK)을 쥔 채 Pode 3 주문이 Q2에서 기다렸고, 명령줄 안내로 풀었습니다.

## 1. 왜 하나

최종 연동 시험 예행에서 관리자가 장애를 보고 **바로 그 로봇 · 운반 건 · 상품 앞으로** 가서 기존 조치를 해야 합니다. 지금은 현황의 알림이 글뿐이라 메뉴를 바꿔 직접 찾아야 합니다. 또 Pode가 담는 중이어도 로봇 카드는 "대기"로 보여(O-02), 무엇을 하고 있는지 알 수 없습니다.

재고는 TT-122에서 재고 메뉴가 생겼지만 상품별 수가 한 줄 글뿐이고 입고 방법이 없습니다. 최종 시험에 "외부에서 상품을 들여온 뒤 담기 재개" 장면을 넣으려면 입고 등록이 필요합니다.

## 2. 목표 · 목표 아님 · 실패로 보는 것

| 구분 | 내용 |
|---|---|
| 목표 | 알림에서 대상 카드로 한 번에 이동 · 강조. 로봇 카드에 맡은 운반 건과 상태. 상품별 재고 표. 입고 등록(API · 화면). 반출 "입력 오류"로 잘못 넣은 입고 되돌리기. 통신이 끊긴 Pode가 쥔 구역을 화면에서 풀기(5-5) |
| 목표 아님 | 결품 알림 · 보충 결과(TT-125). 인터페이스(`interfaces/` · `contract.yaml`) 변경. 로봇의 "도킹 중" 같은 세부 단계(운반 건 상태에 없음). 재고 부족 기준 · 수시 조정. 입고 외 기록(반출 · 출고)의 입력 오류 정정. 통신은 살아 있고 고장도 없는 Pode의 구역 풀기(5-5) |
| 실패로 보는 것 | 옮겨 간 뒤 엉뚱한 카드가 강조됨. 같은 입고 요청을 다시 보내 원장에 두 줄. 마감 중 입고가 들어감. 실사 중 재고 수가 보임. 같은 입고를 두 번 정정. 통신이 끊긴 Pode에서 다른 Pode의 알림이나 예전 알림의 구역을 보냄 |

## 3. 지금 코드

| 항목 | 지금 | 자리 |
|---|---|---|
| 메뉴 전환 | 주소 뒤 표시(`#status` · `#orders` · `#robots` · `#stock` · `#test`). `hashchange`(`:687`) → `render()`(`:1232`) → 화면별 렌더 표(`:1263`) | `admin/state.js:1391` `resolveAdminPage`, `admin/app.js:655-687, 1232, 1263` |
| 카드 이동 · 강조 | 없음 | — |
| 알림 칸 | `alert_id, level, code, message, order_id, trip_id, robot_id, product_id, detail, created_at` | `core/snapshot.py:19-21` |
| 알림 그리기 | 현황에만. 제목 · 본문 · 원문 · 시각, 버튼 없음. `trip_id`는 쓰지 않음 | `admin/app.js:1321-1330`, `admin/state.js:585` `alertItems` |
| 로봇 칸 | `robot_id, fsm_state, fault, battery, x, y, yaw, trip_id, kind, fault_reason, mode, forced, lock`. 단계 칸 없음 | `ros/convert.py:146-158` |
| 로봇 카드 글 | fault → 바구니 확인 → `FSM_TEXT`(IDLE은 "대기"). 보조 줄은 `trip_id` 또는 배터리 | `common/words.js:57-77`, `admin/state.js:956` `robotCards` |
| 운반 건 | `s.trips`에 `trip_id, order_id, robot_id, status, hold_reason, pause_reason, items` | `admin/state.js:919` `columns` |
| 로봇 · 주문 카드 | 로봇은 `robotId`로, 주문 칸 카드는 `tripId`(없으면 `orderId`)로 키를 잡아 그림. 로봇 카드는 그릴 때마다 `className`을 통째로 씀. 주문 카드는 상태가 바뀌어 다른 칸으로 가면 새 요소 | `admin/app.js:1270` `renderRobots`, `:1143` `syncTrips`, `admin/render_list.js:2` |
| 현황 화면 | 로봇 요약 · 주문 요약 · 알림을 그릴 때마다 `replaceChildren`으로 새로 만듦 | `admin/app.js:1302-1330` |
| 화면 시험 | `run_headless.sh`가 시험 페이지만 띄움. `app.js`는 읽지 않음. DOM 도우미(`render_list.js`)는 `document.createElement`로 시험 | `test/admin.test.js:2342-2400`, `test/demo.test.js:9` |
| [운행 복귀 확인] | 버튼은 오류로 격리된 Pode(`fault == "ERROR"`)에만. 풀 구역은 그 Pode의 가장 늦은 격리 알림(`ROBOT_ISOLATED`) 글 끝 `holds [...]`에서 읽고, 못 읽으면 버튼을 끄고 "쥔 구역을 알 수 없음". 창을 연 뒤 구역이 바뀌면 다시 엶. 통신이 끊긴 Pode(`fault == "COMM_LOST"`)에는 버튼이 없음 | `admin/state.js:237-240, 262-273, 400-403, 447-450`, `common/words.js:267` `parseHolds`, `admin/app.js:70, 1284` |
| 주행 관제의 구역 풀기 | `/fleet/confirm_clear`는 Pode 상태를 따지지 않음. 거절은 남은 구간을 아직 달리는 중일 수 있을 때(`NOT_STOPPED`)와 구역을 쥐었는데 빈 목록을 보낼 때뿐. 받으면 보낸 구역을 풀고 Pode를 서비스 제외로 둠. 통신 끊김 사건 글은 `no state for N s, keeps [...]`이고 남은 구간을 달리면 끝에 `, drives on to <자리> (about N s)`가 붙음 | `pc/fleet_core/fleet_core/traffic/zone/health.py:36-39, 76-121`, `order_answers.py:249-255` |
| 재고 칸 | `{product_id, kind, name, stock_qty, available_qty}`. 실사(COUNTING) 중 화면이 수를 가림 | `core/snapshot.py:32-42`, `admin/state.js:1110` `stockText` |
| 재고 화면 | 한 줄 글, [반출], 마감 패널, 재고 이력 | `admin/index.html:79-84`, `admin/app.js:1333` |
| 반출 API | `POST /api/admin/stock/outbound`: `Idempotency-Key` UUID → 본문 검사 → `ADMIN_ROLES` 계정 → 가용 상한(넘으면 422 `OVER_AVAILABLE`) → 원장 넣기 → `stock` 알림. BUSY는 503 + `Retry-After` | `web/app.py:987-1014`, `core/stock.py:93-245` |
| 반출 사유 | `LOST, DAMAGED, EXPIRED, OTHER`. **입력 오류는 원래 기록을 가리켜야 해서 일부러 뺐다**는 주석 | `core/stock.py:91-93`, `common/words.js:346-350` |
| 원장 | INBOUND는 `change_qty > 0`, 사유 `REGULAR, ADDITIONAL, INPUT_ERROR, OTHER`. INPUT_ERROR ⇔ `corrects_ledger_id`. OTHER는 메모 필수. `request_id` UNIQUE | `design/db/order_db_extra.sql:93-106` |
| 원장 트리거 | 입고는 실사 시작(`counting_started_at`) 뒤 막음. INPUT_ERROR는 원래 기록과 상품 같고, 종류 반대(INBOUND ↔ OUTBOUND), 수량 정반대, 마지막 확정 마감 뒤 기록이어야 함. 같은 기록의 두 번 정정은 `corrects_ledger_id` UNIQUE가 막음 | `design/db/order_db_extra.sql:196-276`, `design/db/order_db.sql:29` |
| 재고 이력 API | `GET /api/admin/stock/ledger?account_id&product_id&before&limit` | `web/app.py:1026`, `core/stock_ledger.py` |

## 4. 방식 (사용자 12-23 선택)

| 결정 | 고른 안 | 고르지 않은 안 |
|---|---|---|
| 카드로 옮겨 가기 | **가.** 화면이 옮겨 갈 대상을 잠시 기억하고 주소는 메뉴만 바꿈. 그린 뒤 스크롤 · 강조 · 기억 지움 | 나. 주소에 대상을 넣음(`#robots?robot=pode1`). 새로고침에도 남지만 주소 판정과 기존 시험을 고쳐야 함 |
| PR | **가.** 설계 하나, PR 둘 | 나. PR 하나. 크기가 크고 명세 검토가 섞임 |
| 입고 정정 | **반출 사유 "입력 오류" + 입고 기록 고르기**, DB 그대로 | DB 규칙을 풀어 원래 기록 없이 받기(D-1 가 결정을 바꿈) |
| 입고 사유 | **정기 · 추가 · 기타** | 입고 쪽 "입력 오류"(잘못 넣은 반출 되돌리기)는 넣지 않음 |

## 5. TT-124 장애 알림과 로봇 상태 (PR ①, 화면만)

### 5-1. 옮겨 갈 대상 (`focus`)

- `admin/state.js`에 순수 함수로 둡니다.
  - `focusTarget(kind, id)` → `{ page, kind, id }`. `kind`는 `robot`(→ `robots`), `trip`(→ `orders`), `product`(→ `stock`).
  - `findFocus(s, target)` → 찾으면 `{ found: true, key }`, 못 찾으면 `{ found: false }`. 로봇은 `s.robots`의 `robot_id`, 운반 건은 `s.trips`의 `trip_id`, 상품은 `s.products`의 `product_id`로 찾습니다. 빈 값이면 못 찾음입니다.
- `admin/app.js`는 `pendingFocus` 하나를 둡니다.
  1. 버튼을 누르면 `pendingFocus = focusTarget(...)`, `location.hash = "#" + page`.
  2. 그 메뉴 렌더가 끝난 뒤 `applyFocus()`가 `findFocus`로 카드를 찾습니다.
     - 찾으면 그 카드(`data-focus-key`)로 `scrollIntoView({ block: "center" })`, 강조 클래스 `focus-flash`를 3초 붙였다 뗍니다. 포커스도 옮깁니다(`tabindex="-1"`).
     - 못 찾으면 그 메뉴 제목 아래에 "대상을 찾을 수 없습니다(이미 처리되었거나 목록에서 빠졌습니다)"를 5초 보입니다.
  3. 어느 쪽이든 `pendingFocus = null`.
  - 이미 그 메뉴에 있으면 주소가 바뀌지 않으므로 `applyFocus()`를 바로 부릅니다.
- 강조는 시간이 지나면 사라지는 테두리 · 배경입니다. 갱신으로 카드가 다시 그려져도 강조가 남아야 합니다. 지금 로봇 카드는 `className`을 통째로 쓰고, 주문 카드는 다른 칸으로 가면 새 요소가 되므로, 강조를 요소에 맡기지 않고 **강조 중인 키와 끝 시각을 기억해 매 렌더 끝에 다시 붙입니다**(v0.3).
- DOM을 다루는 부분(키로 카드 찾기 · 스크롤 · 포커스 · 강조 붙이기 · 다시 붙이기 · 안내 띄우기)은 `admin/focus.js`로 따로 두어 `render_list.js`처럼 시험합니다. `app.js`는 화면 시험이 읽지 않기 때문입니다(v0.3).
- 현황 화면의 알림 목록과 로봇 요약 카드는 키 기준 그리기로 바꿉니다(알림은 `alert_id`, 로봇은 `robot_id`). 새 버튼을 누르는 사이 갱신이 와도 누르던 버튼과 포커스가 남게 하려는 것입니다(v0.3).

### 5-2. 알림의 버튼

- `alertItems`가 항목마다 `targets`를 돌려줍니다. 순서는 로봇 → 운반 건 → 상품입니다.
  - `robot_id`가 있으면 [로봇으로]
  - `trip_id`가 있으면 [주문 관리로]
  - `product_id`가 있으면 [재고로]. 강조할 상품 줄(재고 표)이 PR ②에서 생기므로 **[재고로]는 PR ②에서 붙입니다.** PR ①은 `focus`의 `product` 종류까지 만들어 두고 버튼은 내지 않습니다.
- 현황의 알림 항목 아래에 버튼 줄을 붙입니다. 버튼 글은 `words.js`에 둡니다.
- 알림 제목에 대상 이름을 늘 앞에 붙입니다(예: "Pode pode1 · 통신 끊김"). 본문은 바꾸지 않습니다(본문에 같은 이름이 있어도 제목에서 빼지 않음). 장애 종류는 지금의 코드 말(`words.js:414-424`)을 씁니다.
- 현황의 로봇 요약 카드도 누르면 [로봇으로]와 같게 로봇 메뉴의 그 카드로 갑니다(스토리보드 3 ~ 5번 탭의 흐름).

### 5-3. 로봇 카드의 맡은 운반 건 (O-02)

- `robotCards(s)`가 로봇마다 `s.trips`에서 `robot_id`가 같은 열린 운반 건을 찾습니다(끝난 상태는 기존 `TERMINAL_TRIP` = `SHIPPED` · `PARTIAL` · `CANCELLED`, `admin/state.js:461`). 여럿이면 가장 최근 것 하나입니다.
- 찾으면 보조 줄을 "`<운반 건 상태 말>` · `<trip_id>`"로 씁니다(예: "담는 중 · T-1027-1"). 상태 말은 주문 관리와 같은 `adminStatusText`입니다. 못 찾고 로봇의 `trip_id`만 있으면 지금처럼 번호만 씁니다.
- 카드 큰 글(대기 · 이동 중 등)은 바꾸지 않습니다. 로봇이 보고한 상태와 맡은 일을 둘 다 보이는 것이 목표입니다.
- **열린 운반 건을 찾았을 때만** 로봇 카드에 [주문 관리로]를 붙여 그 운반 건 카드로 갑니다. 로봇이 보고한 `trip_id`만 있을 때는 번호 글만 쓰고 버튼은 붙이지 않습니다.
- 로봇 복귀 · 장애 처리 버튼은 지금 실행 조건과 확인 절차 그대로입니다.

### 5-4. 시험

- `test/admin.test.js`
  - `focusTarget` · `findFocus`: 셋 종류, 빈 값, 없는 값
  - `alertItems().targets`: 칸 조합별 버튼 목록과 순서, 제목 앞 대상 이름
  - `robotCards()`: 열린 운반 건 이어 붙이기, 끝난 운반 건 무시, 여럿이면 최근 것, 운반 건 없음, 보고한 번호만 있으면 버튼 없음
  - `admin/focus.js`(DOM): 찾으면 강조 · 포커스, 못 찾으면 안내, 3초 · 5초 뒤 사라짐, 다시 그려 `className`이 바뀌거나 요소가 바뀌어도 다시 붙음
- `app.js`의 흐름(버튼 → 메뉴 전환 → 렌더 뒤 강조)은 화면 시험이 읽지 않으므로 가짜 화면(`?demo=`)을 브라우저로 열어 손으로 확인합니다: 알림 [로봇으로] · 사라진 대상 · 로봇 카드 [주문 관리로] · 강조 중 갱신.
- 화면 높이 1366 × 768 손 확인: 긴 상태명과 운반 건 번호가 있는 현황(알림 버튼 줄 · 로봇 요약 새 문구), 로봇 메뉴

### 5-5. 통신이 끊긴 Pode의 [운행 복귀 확인] (12-24 추가)

**왜.** 주행 관제는 위치를 모르는 Pode가 쥔 구역을 풀지 않습니다. 그 Pode가 실제로 구역 안에 있을 수 있기 때문이고, 이 규칙은 그대로 둡니다. 구역이 비었는지는 현장의 사람만 확인할 수 있습니다. 사람이 확인했다고 알리는 길은 이미 [운행 복귀 확인](`confirm_clear`)이 있고 주행 관제도 Pode 상태와 상관없이 받는데, 화면이 격리된 Pode에만 버튼을 보여 통신이 끊긴 Pode는 명령줄로 풀어야 했습니다. 새 장치 없이 버튼을 보이는 조건만 넓힙니다.

- **버튼 조건.** `confirmClearable`을 `kind === "POD"`이고 `fault`가 `ERROR` 또는 `COMM_LOST`인 것으로 넓힙니다. 서비스 제외 · 바구니 확인 대기의 [다시 투입]이 먼저인 순서는 그대로입니다.
- **풀 구역.** 새 순수 함수 `clearZones(s, robotId)`가 그 Pode의 `fault`에 따라 읽을 알림을 고릅니다.
  - `ERROR`: 지금처럼 가장 늦은 `ROBOT_ISOLATED` 알림의 `holds [...]`(`isolationZones` 그대로).
  - `COMM_LOST`: 가장 늦은 `COMM_LOST` 알림 글의 `keeps [...]`. 끝에 `, drives on to <자리> (about N s)`가 붙어도 읽습니다(`common/words.js`에 `parseKeeps`). 코드 모양 · 8개 상한은 `parseHolds`와 같은 규칙입니다.
  - 알림이 없거나 못 읽으면 지금처럼 버튼을 끄고 "쥔 구역을 알 수 없음"을 보입니다.
  - 버튼 · 창 열기(`admin/app.js:1284`) · 창을 연 뒤 구역이 바뀌었는지 보는 곳(`:70`)이 모두 `clearZones`를 씁니다.
- **확인 창.** 통신이 끊긴 Pode면 지금 글 아래에 한 줄을 더합니다: "통신이 끊긴 Pode입니다. Pode가 이 구역 밖에 있는지 현장에서 눈으로 확인한 뒤 누르세요. Pode는 운행에서 빠지고, 고친 뒤 [다시 투입]으로 되돌립니다." 창 카드에 `fault`를 실어 고릅니다. 보내는 본문(`zone_ids`)은 지금과 같습니다.
- **거절.** Pode가 남은 구간을 아직 달리는 중일 수 있으면 주행 관제가 `NOT_STOPPED`로 거절하고, 화면은 기존 안내 표(`common/words.js` `may still be driving to the end of its base` 줄)의 글 "아직 움직이고 있을 수 있습니다. N초 뒤 다시 누르세요."를 씁니다. 새 거절 글은 없습니다.
- **현장 절차**(운영 화면 안내에 한 줄): Pode를 구역 밖으로 옮기거나 그 자리에 없음을 확인 → [운행 복귀 확인] → 다른 Pode가 지나감 → 그 Pode를 고친 뒤 [다시 투입].
- **넣지 않는 것.** 통신이 돌아온 뒤 위치를 다시 확인하는 동안(`fault == "RECOVERING"`)은 넣지 않습니다. 사용자 결정 범위가 "통신이 끊긴 Pode"이고, 이때 Pode는 다시 보고하며 움직일 수 있습니다. 통신은 살아 있고 고장도 없는데 구역을 쥐고 서 있는 Pode(12-23 11:47 `ROBOT_IDLE`, 위치 보고 대기 `WAIT_LOCALIZING`)는 알림이 없어 화면이 쥔 구역을 알 수 없습니다. 상태 메시지에 구역 칸을 더하려면 contract를 바꿔야 하므로 이번에는 넣지 않고, 로그 · 상태에 기다리는 까닭을 넣는 일은 주행 관제 담당께 넘깁니다(확인 필요 기록 3 · 5번).
- **시험**(`test/admin.test.js`): `COMM_LOST` Pode 카드에 버튼, 팔 · 고장 없는 Pode에는 없음. `clearZones`가 `fault`별로 알림을 고름(`COMM_LOST` Pode에 격리 알림만 있으면 `null`, 다른 Pode 알림 무시, 가장 늦은 알림). `parseKeeps`가 끝 `drives on to` 있음 · 없음 · 빈 목록 · 잘못된 코드를 가름. 확인 창 덧줄은 `COMM_LOST`일 때만. 기존 [운행 복귀 확인] 시험은 그대로 통과.

## 6. TT-126 재고 목록과 입고 등록 (PR ②)

### 6-1. 재고 표

- 재고 메뉴의 한 줄 글(`stockText`)을 상품별 표로 바꿉니다. 칸: 상품 이름 · 재고 · 가용 · [입고] · [반출].
  - 실사(COUNTING) 중에는 재고 · 가용 칸에 "—"와 지금의 숨김 문구(`STOCK_HIDDEN_TEXT`)를 씁니다.
  - 마감 중에는 [입고] · [반출]을 숨깁니다(반출은 지금 `outboundAllowed`와 같음).
  - 줄 키와 `data-focus-key`는 `String(product_id)`입니다(`syncKeyedChildren`이 키를 문자열 `dataset`에서 읽음). 5-1의 [재고로]가 이 줄을 강조합니다.
- 기존 [반출] 버튼(`stock-out`)은 표의 줄 버튼으로 옮깁니다. 줄 [반출]은 그 상품을 고른 채 반출 창을 엽니다. 마감 패널 · 재고 이력은 그대로입니다.
- 현황 등 다른 화면의 재고 글은 바꾸지 않습니다.

### 6-2. 입고 API

`POST /api/admin/stock/inbound` (반출 API와 같은 꼴)

| 항목 | 내용 |
|---|---|
| 머리 | `Idempotency-Key`: UUID(반출과 같은 `check_key`) |
| 본문 | `{ account_id, product_id, qty, reason, note }` |
| 본문 검사 | `qty ≥ 1`. `reason ∈ {REGULAR, ADDITIONAL, OTHER}`. OTHER면 메모 필수. 어기면 400 `BAD_REQUEST`. 모르는 칸 · 형이 다른 칸도 앱 공통 검사로 400 |
| 권한 | `current_account(conn, account_id, ADMIN_ROLES)` |
| DB | `db.current()`(운영 · 시험 모드에 맞는 DB) |
| 마감 | 열린 마감(`stock_close.status = 'IN_PROGRESS'`)이 있으면 409 `CLOSING`. DB 트리거는 실사 시작 뒤부터만 막으므로 API가 마감 전체에서 막습니다(로드맵 인수 기준 "마감 중 입고 차단"). 확인 자리는 마감 공유 잠금(7001) 뒤 · 상품 잠금 앞이라, 마감 시작(7001 배타)과 겹치면 마감이 커밋된 뒤 기다리던 입고가 409가 됩니다 |
| 기록 | 원장에 `entry_type=INBOUND`, `change_qty=+qty`, `reason`, `note`, `request_id=키` 한 줄 |
| 다시 보냄 | 같은 키가 이미 있으면 저장된 줄과 본문을 비교해 같으면 같은 `ledger_id`로 답하고 쓰지 않음, 다르면 409 `IDEMPOTENCY_CONFLICT`(반출과 같은 규칙) |
| 답 | 200 `{ ledger_id, stock_qty, available_qty }`(반출과 같은 꼴, v0.3). 다시 보냄이면 `ledger_id`는 처음 것, 수량은 지금 값 |
| 그 뒤 | `_send_stock()`으로 관리자 · 고객 화면에 새 수량(WS `stock`) |
| 바쁨 | 503 `BUSY` + `Retry-After`(반출과 같음) |

- 코드는 `core/stock.py`에 `INBOUND_REASONS`, `check_inbound`, `inbound()`를 둡니다. 반출의 키 경쟁 · 오류 가리기를 함께 씁니다.
- 인터페이스 명세 3.1 표의 반출 줄 바로 옆에 입고 줄을 넣고, 같은 커밋에서 판을 올립니다. 판 번호는 병합 순서에서 정합니다(RL 계획 2 PR #106이 v0.31을 씀).

### 6-3. 입고 창

- 재고 표 줄의 [입고]가 엽니다. 칸: 상품(고정) · 수량 · 사유(정기 입고 · 추가 입고 · 기타) · 메모(기타일 때 필수).
- 키는 반출 창과 같은 규칙(`outboundKey`)입니다. 등록되지 않았고 본문이 같으면 같은 키, 본문을 고치면 새 키입니다(같은 키에 다른 본문을 보내 409가 나는 일이 없음). 창을 닫으면 버립니다.
- 보내는 동안 칸과 버튼을 잠급니다(연타 막기). 운영 · 시험 모드가 바뀌면 반출 창처럼 창을 닫고, 늦게 온 답은 버립니다(`expireMode` · `modeEpoch`).
- 성공하면 "입고했습니다. 재고 N개"를 보이고 창을 닫습니다. WS로 표가 갱신됩니다.
- 거절 글: 마감 중 · 권한 없음 · 바쁨을 화면 말로 씁니다(내부 코드 이름을 쓰지 않음).

### 6-4. 반출 "입력 오류" (잘못 넣은 입고 되돌리기)

- **기존 결정과 다른 점:** C-03은 입력 오류를 반출 사유에서 일부러 뺐습니다(`core/stock.py:91-93`, `common/words.js:346`). 이번에 사용자 결정(12-23)으로 넣습니다. 범위는 **입고 기록 정정**만입니다.
- 반출 API 본문에 `corrects_ledger_id`(선택)를 더합니다.
  - `reason = INPUT_ERROR`이면 필수, 그 밖이면 없어야 합니다(400). INPUT_ERROR에 `trip_id`가 오면 400입니다.
  - 열린 마감이 있으면 다른 검사보다 먼저 409 `CLOSING`(입고와 같은 자리). 트리거에만 맡기면 가용 · 대상 검사에 먼저 걸려 다른 거절이 나가기 때문입니다(v0.3).
  - API 검사: 있는 기록이고, 같은 상품의 INBOUND 기록이고, `qty`가 그 기록 수량과 같고, 마지막 확정 마감 뒤 기록이고, 아직 정정되지 않았어야 합니다. 어기면 409 `NOT_CORRECTABLE`(없는 기록도 여기서 거절해 외래 키 오류로 넘어가지 않게 함). 마감 뒤 판정은 트리거와 같게 `created_at >= 마지막 확정 마감 finished_at`, 확정 마감이 없으면 모두 해당입니다.
  - 같은 키로 다시 보낼 때 비교하는 본문에 `corrects_ledger_id`를 넣습니다.
  - 두 번 정정은 DB `corrects_ledger_id` UNIQUE가 막습니다. 원장에 행 잠금은 쓰지 않고(추가만 하는 표, `lock_products` 설명과 같은 이유), 동시에 두 정정이 들어오면 UNIQUE 위반을 반출 키 충돌처럼 잡아 409 `NOT_CORRECTABLE`로 바꿉니다.
  - **가용 상한은 그대로 둡니다**(설계자 판단, 기존 반출 규칙을 따름). 잘못 넣은 입고의 일부가 이미 주문에 잡혀 가용이 원래 수량보다 적으면 422 `OVER_AVAILABLE`로 거절하고, 화면은 "주문에 잡힌 수량이 있어 지금은 되돌릴 수 없습니다. 주문이 끝난 뒤 다시 하거나 마감 실사로 맞춰 주세요"를 보입니다.
- 고를 기록 목록: `GET /api/admin/stock/inbound/correctable?account_id&product_id` → 그 상품의 마지막 확정 마감 뒤(위와 같은 판정) INBOUND 가운데 아직 정정하지 않은 것(`ledger_id, created_at, change_qty, reason, note`), 최근 순 최대 20개. 장부 수(`qty_after`)는 보내지 않습니다(실사 중 수 가림).
- 화면: 재고 줄에서 연 반출 창(운반 건 [보충 불가]에서 연 창은 아님)의 사유에 "입력 오류"가 보입니다.
  - 고르면 그 줄에 "바로잡을 입고 기록" 선택칸이 나오고, 위 목록을 읽어 "12-23 14:05 · 정기 입고 · 5개"처럼 보입니다.
  - 기록을 고르면 수량은 그 수로 고정됩니다. 고를 기록이 없으면 "바로잡을 입고 기록이 없습니다"를 보이고 등록을 막습니다.
  - 고른 기록 번호와 고정 수량은 반출 창의 줄 상태에 담아 전송 본문과 키 비교에 함께 넣습니다. 첫 정정이 커밋됐는데 답을 못 받으면 목록에서 그 기록이 빠지므로, 잠긴 줄은 목록을 다시 읽지 않고 처음 본문으로 다시 보냅니다.
  - 일반 반출 줄의 본문에는 `corrects_ledger_id`를 넣지 않습니다(기존 본문 · 시험 그대로). [보충 불가] 창의 여러 줄 · 가용 다시 읽기 · 빈 줄 건너뛰기도 그대로입니다.
- 명세 3.1에 반출 본문 칸 · 목록 API 줄을 같은 커밋에서 더합니다.

### 6-5. 시험

- 모두 `pc/service_bridge/test`(시험 DB, `IFP_PG_DSN` 필요)에 둡니다. `tests/service_bridge/unit`은 참조 구현만 경로에 올려 `service_bridge.core`를 읽지 못하므로 쓰지 않습니다(v0.3). 기존 `check_outbound` 시험도 같은 파일에 있습니다.
  - `check_inbound`: 수량 · 사유 · 메모. 반출 본문의 `corrects_ledger_id` 모양 검사
  - 입고 한 줄 · 답 수량 · `stock` 알림
  - 같은 키 다시 보냄 → 한 줄, 같은 `ledger_id`. 같은 키 다른 본문 → 409
  - 마감 열림 → 409 `CLOSING`. 마감 시작과 입고가 겹침(두 연결) → 마감 커밋 뒤 입고 409. 권한 없는 계정 → 거절
  - 입력 오류 반출: 정상 정정, 없는 기록, 수량 다름, 다른 상품 기록, 반출 기록, 마감 이전 기록, 마감 열림(→ `CLOSING`), 이미 정정함(다른 키 → `NOT_CORRECTABLE`), 같은 키 · 같은 기록 → 처음 결과, 같은 키 · 다른 기록 → `IDEMPOTENCY_CONFLICT`, UNIQUE 위반 변환(앞 검사를 지나 INSERT에서 충돌하는 경우), 가용 부족(재고를 낮춰 가용 < 기록 수량 → 422)
  - 정정 목록: 정정한 기록 빠짐, 마감 이전 빠짐, 마감과 같은 시각은 들어감, 확정 마감 없음
- 화면 시험: 재고 표(실사 중 숨김 · 숨김 문구, 마감 중 버튼 숨김), 입고 창 검사, 반출 창 입력 오류(선택칸 · 수량 고정 · 본문에 기록 번호 · 일반 줄 본문 그대로)
- 손 확인: 시험 모드에서 입고 → 관리자 표 · 고객 화면 수량 갱신 → 담기 재개 장면, 정정 반출, 모드 전환 중 입고 창. 1366 × 768: 재고 표(평시 · 실사 중), 정정 선택칸이 열린 반출 창

## 7. PR과 순서

| PR | 브랜치 | 내용 | 바뀌는 곳 |
|---|---|---|---|
| ① | `feat/sprint8-alert-stock`(이 설계 포함) | TT-124(5-5 포함) | 관리자 화면(`admin/` · `common/words.js` · CSS · 시험) |
| ② | ① 위에 쌓음 | TT-126 | `core/stock.py` · `web/app.py` · 인터페이스 명세 3.1 · 관리자 화면(재고 표 · [재고로] 포함) · 시험 |

- 둘 다 #105 위에 쌓습니다. 아래 PR(#100 · #104 · #105)이 병합되면 `dev`로 다시 올립니다.
- 인터페이스(`contract.yaml`)는 바꾸지 않습니다. DB 마이그레이션도 없습니다.
- **배포 조건(v0.3):** 입고 · 정정 목록은 웹 DB 계정이 `stock_close` · `stock_ledger`를 읽고 원장에 `INSERT ... RETURNING`할 수 있어야 합니다. 시험 DB는 같은 자격이라 시험으로는 확인되지 않습니다. 운영 · 시험 DB 계정 권한(Q-25의 `ifp_ops` · `ifp_ops_test` 원장 인계)을 PR ② 손 확인에서 실제 계정으로 확인합니다.

## 8. 남은 것 · 구현자에게 맡기는 것

| 항목 | 처리 |
|---|---|
| 강조 모양(색 · 3초) | 구현자. 기존 경고 색 체계 안에서 |
| 알림 제목에 이름 붙이는 글 | 구현자. 화면 말 규칙(내부 이름 · 전문 용어 쓰지 않음) |
| 스토리보드 6번 탭 차이점 메모 | 구현 PR에서 고침(재고 부족 기준 · 수시 조정 · 입고 입력 오류는 이번 범위 밖) |
| 명세 판 번호 | 병합 순서에서 정함 |
| 설계자 판단(검토자 확인 12-23) | ① 입력 오류 반출도 가용 상한 유지 ② [재고로]는 PR ② ③ 두 번 정정은 DB UNIQUE로, 행 잠금 없음 ④ 열린 운반 건은 `TERMINAL_TRIP` 기준 |
| 주행 관제 담당 확인(5-5) | 통신이 끊긴 Pode에 `confirm_clear`를 쓰는 것이 주행 관제 의도와 맞는지, 화면이 통신 끊김 사건 글의 `keeps [...]` 모양에 새로 기대도 되는지(지금까지는 격리 알림의 `holds [...]`만), `NOT_STOPPED`가 남은 구간이 있을 때만 걸리는 것이 맞는지 박정욱 님께 확인. 코드는 이미 받으므로 PR ①을 막지 않고 PR 본문에 질문으로 적음 |
| 설계자 판단(Codex 검토 12-23, v0.3) | ⑤ 입고 답은 반출과 같은 꼴(200) ⑥ 입고 창 키는 반출 창 규칙(본문이 바뀌면 새 키) ⑦ 강조는 키 · 끝 시각을 기억해 렌더마다 다시 붙임 ⑧ 현황 알림 · 로봇 요약은 키 기준 그리기 ⑨ 정정은 마감 확인을 먼저 ⑩ 화면 흐름은 DOM 도우미 시험 + 손 확인 |

## 변경 이력

| 판 | 날짜 | 내용 |
|---|---|---|
| v0.4 | 2026-12-24 | 커밋 전 검토 반영: 거절 글을 안내 표 글로 바로잡음, `RECOVERING` 제외를 적음, 박정욱 님 확인 질문 셋. 5-5 추가(사용자 12-24): 통신이 끊긴 Pode에도 [운행 복귀 확인], 풀 구역은 통신 끊김 알림의 `keeps [...]`, 확인 창 덧줄, 넣지 않는 것. 3장 지금 코드 두 줄, 2장 · 7장 · 8장 한 줄씩 |
| v0.3 | 2026-12-23 | Codex 검토 반영: 입고 답 200 · 반출과 같은 꼴, 입고 창 키 · 잠금 · 모드 전환, 강조 다시 붙이기 · `admin/focus.js`, 현황 키 기준 그리기, 제목에 이름 늘 붙임, 열린 운반 건만 버튼, 정정 마감 확인 먼저 · 없는 기록 · 마감 시각 경계, 반출 창 연결, 재고 줄 키 문자열, 시험 위치 · 경우 보강, 배포 권한 조건 |
| v0.2 | 2026-12-23 | 설계 검토(구현자 관점) 반영: 두 번 정정은 DB UNIQUE(행 잠금 뺌), 입력 오류 반출도 가용 상한, [재고로]는 PR ②, 열린 운반 건은 `TERMINAL_TRIP` |
| v0.1 | 2026-12-23 | 첫 판. 사용자 결정 다섯(두 일감 함께, 입고 사유 셋, 반출 입력 오류로 입고 정정, 대상 기억 방식, PR 둘) |
