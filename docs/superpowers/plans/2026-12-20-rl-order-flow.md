# RL 상품(`box_blue`) 주문 처리 — 계획 1: 브리지 · 주문 DB · 화면 Implementation Plan (v0.2)

> **기록(2026-12-25 덧붙임):** 이 계획은 PR #97로 구현해 `dev`에 병합했습니다. 본문은 그때 판(v0.2) 그대로 보관합니다. **Spec** 줄의 `참고사항/…` 초안은 gitignore된 개인 초안이라 저장소에 없고, 결정 내용은 PR #96 설계와 이 계획의 본문에 옮겨 두었습니다. 본문의 "병합 시점(12-20 결정 (가)): PR로만 두고 병합하지 않음"은 12-22 관제 배차 막음 계획(`2026-12-22-rl-order-flow-fleet-gate.md`, K-2)을 넣어 #97을 먼저 병합하는 것으로 바뀌었습니다. 상품 이름 "파란 상자"는 #127에서 "고래밥"으로 바뀌었습니다.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 주문에 RL 상품(`box_blue`)이 있으면 1개씩 따로 운반 건으로 나누고, 같은 주문의 일반 운반 건이 모두 끝난 뒤에 central로 넘기며(central 재시작 복원 포함), 마감 재확인 · 고객 · 관리자 화면이 그 단계를 바르게 다룬다.

**Architecture:** RL 상품 구분은 DB `product.handling`(값 `PICK` · `STAND_LOAD`) 한 곳에 둔다. 접수(`intake.py`)가 일반 운반 건 뒤에 RL 운반 건을 1개씩 붙인다. "아직 넘길 수 없는 RL 운반 건"을 뷰 `v_rl_trip_held` 하나로 정의하고, 넘기기(`dispatch.py` `head_item`)와 central 복원 목록(`board_trips.py` `list_board_trips`)이 같은 뷰로 그 건을 뺀다. 고객 상태 말은 뷰 `v_order_rl_wait`로 가려 "RL 상품 준비 중"을 보낸다. 주문 상태 요약 규칙 · 운반 건 상태 전이 · `v_close_blocking`은 바꾸지 않는다.

**Tech Stack:** Python 3.12 · psycopg 3 · PostgreSQL(DBML → `dbml2sql`) · 바닐라 JS(헤드리스 시험)

**Spec:** `참고사항/스프린트_7회차/설계의견_RL상품_주문처리_2026-12-20.md`(gitignore된 초안, 12-20 결정 1 ~ 7은 8장) + PR #96 `reports/스프린트_7회차/설계_RL상품_StandBox_적재_2026-12-19.md`(5판, 의견 문서가 바꾼 곳은 의견 문서가 우선)

**v0.2 (12-20):** Codex 읽기 전용 검토 반영 — central 재시작 복원 우회(Critical), 병합 시점(Critical, 사용자 결정 (가)), 마감 재확인(사용자 결정: 추천안), 실제 WS 경로 시험, 기존 시험 · 업그레이드 경로, 관리자 렌더러 위치, 안내 조건, 명령.

**병합 시점 (12-20 사용자 결정 (가)):** 이 계획의 브랜치는 끝나도 **PR로만 두고 dev에 병합하지 않는다.** 계획 2(주문 코어 RL 처리)가 끝나면 함께 병합한다. 그 사이 dev가 바뀌면 이 브랜치를 맞춘다(merge commit). 까닭: 계획 1만 들어가면 `box_blue`를 입고하는 순간 RL 운반 건이 기존 주행 관제에서 Pode에 배정되어 풀리지 않는 주문이 생김.

**다음 계획(이 계획 밖):** 계획 2 — 주문 코어 RL 처리기(`stand_kinds` 거르기 · 시작 조건 S-1 ~ S-7 · `StandBox` 결과 처리 · `stand_state` 확인), `[RL 바구니 준비]`(`rl_basket_ready` 명령 · `admin_action` `RL_BASKET_READY` · 버튼), `resume_fill` · `requeue_trip`의 RL 분기, 비상정지 취소, RL 운영 실행 인자, 주행 관제 재시작 목록(`list_open_trips`)의 RL 운반 건 처리 확인. 출고 팔 담당의 인터페이스 PR(contract 1.11, `StandBox` 칸 · `/fleet/rl_basket_ready` · `/arm_ship/stand_state`)이 병합된 뒤 쓴다.

## Global Constraints

- 12-20 사용자 확인: 시드 이름 "파란 상자", 시드 재고 0, 고객 받는 곳 안내 글, 화면 말 "RL 상품" · "RL 적재대"는 아래 값 그대로 확정.
- 브랜치(12-20 사용자 결정): `origin/dev`(지금 `96ad366`)에서 새 브랜치 `feat/rl-order-flow`를 만들고 PR #96 브랜치 `origin/docs/rl-standbox-design`(문서만 7개, `reports/스프린트_7회차/`)을 merge commit으로 합친 뒤 시작. 실행 방법은 서브 에이전트 방식. 작업 worktree `/home/ane/dev_ws/roscamp-work`(브랜치 전환 전 사용자에게 확인: 시험용 브랜치가 올라가 있고 `~/iponic_ws`가 가리킴).
- RL 상품 구분 칸: `product.handling text NOT NULL DEFAULT 'PICK'`, CHECK `ck_product_handling` `handling IN ('PICK', 'STAND_LOAD')`(결정 5).
- 상품 등록: 마이그레이션이 `box_blue`(`name` "파란 상자", `handling` `STAND_LOAD`, 재고 0)를 `ON CONFLICT (kind) DO NOTHING`으로 넣는다(운영 DB 등록 길). 시험 시드(`tools/seed.py`)도 같은 줄을 넣되 입고하지 않는다. 기존 다섯 상품 · `KINDS` · 재고 20은 그대로.
- 주문당 `box_blue` 개수 제한 없음. 품목 합 한도 `max_order_items`(8)에 함께 셈. 새 오류 코드 없음(의견 1장 P-9).
- 운반 건 순서: 일반 운반 건(지금 `split_trips` 그대로) 뒤에 `box_blue` 1개짜리 운반 건을 수량만큼. `seq`는 이어서 매김.
- "아직 넘길 수 없는 RL 운반 건": RL 운반 건이고, 같은 주문의 일반 운반 건 중 `SHIPPED` · `PARTIAL` · `CANCELLED`가 아닌 것이 있음. RL 상품만 든 주문은 해당 없음(바로 넘김).
- 마감 재확인(12-20 사용자 결정, 추천안): `fn_recheck_rejects()`가 "시작하지 않은 주문"에 더해 **끝나지 않은 운반 건이 모두 접수됨 RL 운반 건인 주문**도 보고, 부족 비교는 그 주문의 접수됨 운반 건 품목(`trip_item`) 합으로 한다. 읽기만 하고 거절하지 않는 지금 동작 그대로(관리자에게 "재고 재확인" 목록으로 보임).
- `v_in_flight`: 접수됨 RL 운반 건은 "진행 중"으로 세지 않는다(상자는 아직 작업대에 있음. 넣으면 바구니 준비를 기다리는 동안 수시 조정이 막힘).
- 고객 상태 말: `"RL 상품 준비 중"`(결정 6, 글자 그대로). 조건: 주문이 `RECEIVED` · 끝난 상태가 아니고, 끝나지 않은 RL 운반 건이 있고, 끝나지 않은 일반 운반 건이 없음. 진행 막대는 3단계("출고 중" 자리).
- 고객 받는 곳 안내(결정 7, 따로 건넴), 상태 말이 "RL 상품 준비 중"인 주문 카드 아래 한 줄:
  - 일반 상품이 1개 이상 출고됨(`qty_placed` 합 > 0): `"먼저 나온 상품은 출고대에서 받으세요. 남은 상품은 준비되면 RL 적재대에서 받습니다."`
  - 그 밖(RL만 든 주문 · 일반 전량 취소): `"상품은 준비되면 RL 적재대에서 받습니다."`
- 관리자 운반 건 줄: RL 운반 건이면 끝에 `"RL 적재대"` 표시(결정 7, 주문 번호는 운반 건 번호 앞부분으로 이미 보임).
- 화면 글에 내부 이름(`fleet` · `STAND_LOAD` · `box_blue` 코드)을 쓰지 않는다. 상품은 `name`으로 보인다.
- 바꾸지 않는 것: `transitions.py` 요약 규칙 · 전이 표, `v_close_blocking`, 상태 이력 사유 CHECK, 알림 코드, `contract.yaml`, `list_open_trips`(주행 관제 재시작 목록, 계획 2에서 따짐). 인터페이스 명세(고객 상태 말 · 받는 곳 칸 · 재고 줄 `handling`)는 고치지 않고, 출고 팔 담당의 명세 v0.27에 넣어 달라고 PR 본문에 적음.
- DB: `order_db.sql`은 손으로 고치지 않는다(`design/db/tools/gen_sql.sh`). 마이그레이션 `design/db/migrate/2026-12-21-rl-product.sql`은 두 번 돌려도 되게(`ADD COLUMN IF NOT EXISTS` · CHECK는 `DROP CONSTRAINT IF EXISTS` 뒤 `ADD` · `CREATE OR REPLACE VIEW` · `CREATE OR REPLACE FUNCTION` · `ON CONFLICT DO NOTHING`), 적용 순서는 `es04-estop` 뒤. 배포 순서 DB → 브리지, 정상 · 시험 모드 DB 둘 다.
- DB 시험은 `IFP_PG_DSN=service=ifp_test_admin`. 브리지 pytest를 두 개 동시에 돌리지 않는다. `ifp_test` · `ifp_mode_test` DB를 지우거나 마이그레이션하지 않는다. 포트 8000 · 8100을 시험에 쓰지 않는다. host psql 대신 컨테이너 psql(`docker exec -i db-pg-1 psql …`) 또는 venv psycopg.
- 커밋 메시지 끝: `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`. `design/*` · `docs/superpowers/*`가 든 커밋은 `git add`와 `git commit`을 따로 부른다(커밋 전 훅).
- 시험 명령:
  - 주문 DB: `IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest design/db/tests -q`
  - 브리지: `IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q`
  - 화면: `cd pc/service_bridge/service_bridge/web/static && bash test/run_headless.sh` → "결과: 통과 N · 실패 0"
  - ROS 없는 수집 확인(CI와 같게): `env -i HOME=$HOME PATH=/usr/bin:/bin IFP_PG_DSN=service=ifp_test_admin PYTHONPATH=pc/fleet_core ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q --collect-only`
  - 린트: `uvx 'ruff==0.17.6' check pc/service_bridge design/db`

## Review Focus

1. central이 재시작해 복원 목록을 받을 때, 아직 넘길 수 없는 RL 운반 건이 주문판에 오르면 안 된다(그 목록은 central에 못 넘긴 건도 넣음, `board_trips.py` `_read`). → Task 3 `test_board_trips_hides_held_rl` · `test_board_trips_shows_rl_after_general_done`
2. 넘기기 줄 맨 앞이 아직 넘길 수 없는 RL 운반 건일 때 뒤 주문이 막히면 안 된다. → Task 3 `test_head_skips_waiting_rl_trip`
3. 마지막 일반 운반 건이 출고되는 순간 주문 상태 코드는 `ASSIGNED` 그대로라 `order_changed`가 나지 않는다. 그 계정 WS가 그 순간 "RL 상품 준비 중"을 받고, 다시 접속한 스냅샷도 같아야 한다. → Task 4 `test_ws_rl_wait_on_last_general_ship`
4. 일반 출고 뒤 RL 대기 중 실사로 `box_blue` 재고가 줄면 마감 확정 결과의 재고 재확인 목록에 그 주문이 나와야 한다. → Task 1 `test_recheck_sees_rl_waiting_order`
5. 일반 운반 건이 `HELD`면 RL 운반 건은 기다리고, 같은 건이 `PARTIAL` · `CANCELLED`로 끝나면 바로 넘어가야 한다(같은 주문에서 결과가 뒤집힘). → Task 3 `test_rl_held_then_released`

---

### Task 1: 주문 DB — `handling`, RL 뷰, `v_in_flight` · 재확인, 상품 등록

**Files:**
- Modify: `design/db/order_db.dbml`(`product.handling`, 머리 판 v1.5)
- Regenerate: `design/db/order_db.sql`(`bash design/db/tools/gen_sql.sh`)
- Modify: `design/db/order_db_extra.sql`(CHECK, 뷰 `v_rl_trip` · `v_rl_trip_held` · `v_order_rl_wait`, `v_in_flight`, `fn_recheck_rejects`, 처음 설정 값 절에 `box_blue` 줄)
- Create: `design/db/migrate/2026-12-21-rl-product.sql`
- Modify: `design/db/README.md`(migrate 표 한 줄), `design/CHANGELOG.md`(`## 2026-12-21` 주문 DB v1.5)
- Modify: `pc/service_bridge/service_bridge/tools/seed.py`
- Test: `design/db/tests/test_rl_product.py`(새), 기존 `design/db/tests/test_in_flight.py` · `test_close.py`에 사례 추가
- Fix: 시드 변경으로 깨지는 기존 시험(`pc/service_bridge/test/test_snapshot_events.py`의 재고 목록 단언, `pc/service_bridge/test/test_web.py`의 마감 실사 픽스처 — 모든 상품을 20으로 세는 곳은 장부 수량(`book_qty`)을 읽어 세게)

**Interfaces:**
- Produces: `product.handling`; 뷰 `v_rl_trip(trip_id)`, `v_rl_trip_held(trip_id)`, `v_order_rl_wait(order_id, account_id, general_placed boolean)`; 바뀐 `v_in_flight`(칼럼 그대로) · `fn_recheck_rejects()`(시그니처 그대로); `seed()`의 `"products"`에 `"box_blue"` 키(재고 0).

뷰 정의(조건이 계획의 핵심이라 적어 둠. 끝난 상태 = `SHIPPED` · `PARTIAL` · `CANCELLED`):

```sql
CREATE OR REPLACE VIEW v_rl_trip AS
SELECT DISTINCT ti.trip_id FROM trip_item ti JOIN product p USING (product_id)
WHERE p.handling = 'STAND_LOAD';

CREATE OR REPLACE VIEW v_rl_trip_held AS
SELECT t.trip_id FROM trip t JOIN v_rl_trip r USING (trip_id)
WHERE EXISTS (SELECT 1 FROM trip g WHERE g.order_id = t.order_id
              AND g.trip_id NOT IN (SELECT trip_id FROM v_rl_trip)
              AND g.status NOT IN ('SHIPPED', 'PARTIAL', 'CANCELLED'));

CREATE OR REPLACE VIEW v_order_rl_wait AS
SELECT o.order_id, o.account_id,
       COALESCE((SELECT sum(ti.qty_placed) FROM trip g JOIN trip_item ti USING (trip_id)
                 WHERE g.order_id = o.order_id AND g.trip_id NOT IN (SELECT trip_id FROM v_rl_trip)), 0) > 0
         AS general_placed
FROM orders o
WHERE o.status NOT IN ('RECEIVED', 'SHIPPED', 'PARTIAL', 'CANCELLED')
  AND EXISTS (SELECT 1 FROM trip t JOIN v_rl_trip r USING (trip_id)
              WHERE t.order_id = o.order_id AND t.status NOT IN ('SHIPPED', 'PARTIAL', 'CANCELLED'))
  AND NOT EXISTS (SELECT 1 FROM trip t WHERE t.order_id = o.order_id
                  AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip)
                  AND t.status NOT IN ('SHIPPED', 'PARTIAL', 'CANCELLED'));
```

`v_in_flight`: 지금 정의의 `RECEIVED` 갈래에 `AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip)`를 더함. `fn_recheck_rejects()`: 고르는 주문 조건을 "운반 건이 있고, 끝나지 않은 운반 건이 모두 접수됨이고, 그 접수됨 운반 건이 모두 RL이거나 주문의 운반 건이 모두 접수됨"으로, 부족 비교 · 차감을 `order_item` 대신 그 주문의 접수됨 운반 건 `trip_item.qty_ordered` 합으로(모두 접수됨인 주문에서는 `order_item`과 같은 값이라 기존 결과 그대로).

- [ ] **Step 1: 실패하는 시험** — `design/db/tests/test_rl_product.py`(기존 `helpers.py` · 픽스처 모양):
  - `test_handling_default_and_check`: 새 상품 `handling == "PICK"`, `'X'`는 `CheckViolation`, 처음 설정 값으로 `box_blue`가 `STAND_LOAD` · 재고 0.
  - `test_rl_trip_held`: 주문에 일반 `-1` · RL `-2`. 일반 `TRANSPORTING`이면 `-2`가 `v_rl_trip_held`에 있음, 일반 `SHIPPED`(또는 `PARTIAL` · `CANCELLED`)면 없음. RL만 든 주문의 RL 건은 처음부터 없음.
  - `test_order_rl_wait`: 위 주문, 주문 상태도 요약대로 맞춰 둠. 일반 `TRANSPORTING`이면 없음, 일반 `SHIPPED`(placed 1)면 있음 · `general_placed` 참, 일반 `CANCELLED`(placed 0)면 `general_placed` 거짓, RL `SHIPPED`면 없음. 주문 `RECEIVED`면 없음.
  - `test_in_flight_skips_received_rl`(기존 `test_in_flight.py`에): 일반 `SHIPPED` · RL `RECEIVED`이면 RL 건은 `v_in_flight`에 없음. 일반 두 건 중 하나 `SHIPPED` · 하나 `RECEIVED`이면 지금처럼 있음.
  - `test_recheck_sees_rl_waiting_order`(기존 `test_close.py`에): 위 주문(일반 `SHIPPED` · RL `RECEIVED`, `box_blue` 재고 1)에서 `box_blue` 재고를 0으로 조정하면 `fn_recheck_rejects()`에 그 주문이 나옴. 재고 1이면 안 나옴. 기존 "시작하지 않은 주문" 사례 결과는 그대로.
- [ ] **Step 2: 실패 확인** — 주문 DB 시험 명령 → `handling` · 뷰 없음, `v_in_flight` · 재확인 사례 실패.
- [ ] **Step 3: 구현** — dbml 칸(`note: 'PICK = Phody 담기 · STAND_LOAD = 출고 팔이 세워 RL 바구니에 실음(RL 상품). CHECK'`) · `gen_sql.sh` · extra(뷰는 `v_reassign_wait` 뒤, 처음 설정 값 절에 `box_blue` INSERT) · 마이그레이션(위 Global Constraints 규칙, `COMMENT ON COLUMN`은 sql과 같은 글) · 시드(`RL_PRODUCTS = (("box_blue", "파란 상자"),)`, 입고 안 함, `KINDS`는 다섯 개 그대로) · README · CHANGELOG.
- [ ] **Step 4: 통과 확인** — 주문 DB 시험 → 실패 0. 브리지 전체 시험 → 시드 때문에 깨지는 기존 시험을 Files의 Fix 줄대로 고친 뒤 실패 0(`box_blue` 재고 0을 단언에 명시).
- [ ] **Step 5: 업그레이드 경로 확인** — 시험용 새 DB `ifp_rl_upgrade`(시험 뒤 지움)를 만들고 `git show 96ad366:design/db/order_db.sql` · `…order_db_extra.sql`을 적용, 기존 상품 다섯 개를 넣은 뒤, 마이그레이션을 **두 번** 적용(컨테이너 psql `-v ON_ERROR_STOP=1`). 확인: 기존 상품 `handling = 'PICK'`, `box_blue` 한 줄, CHECK 동작, 세 뷰 · `v_in_flight` · `fn_recheck_rejects()`가 새 정의. `ifp_test` · `ifp_mode_test`에는 돌리지 않음.
- [ ] **Step 6: 커밋** — `git add design/db/ design/CHANGELOG.md pc/service_bridge/service_bridge/tools/seed.py pc/service_bridge/test/` (바꾼 파일만) → 따로 `git commit -m "feat(db): RL 상품 구분 product.handling, RL 운반 건 뷰, v_in_flight · 재확인 RL 반영 (주문 DB v1.5)"`

### Task 2: 접수 — RL 상품을 1개씩 일반 운반 건 뒤에

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/intake.py`(`split_trips`, `_place`)
- Test: `pc/service_bridge/test/test_intake.py`

**Interfaces:**
- Consumes: Task 1 `product.handling`.
- Produces: `split_trips(items: Sequence[OrderLine], capacity: int, stand_ids: frozenset[int] = frozenset()) -> list[TripPlan]` — `stand_ids` 상품은 일반 나누기에서 빼고, 일반 운반 건 뒤에 수량만큼 `TripPlan(seq, (OrderLine(pid, 1),))`. 기본값이면 지금과 같음.

- [ ] **Step 1: 실패하는 시험**

```python
def test_split_rl_after_general():
    plans = split_trips([OrderLine(9, 3), OrderLine(1, 2)], 4, frozenset({9}))
    assert [(p.seq, p.items) for p in plans] == [
        (1, (OrderLine(1, 2),)), (2, (OrderLine(9, 1),)),
        (3, (OrderLine(9, 1),)), (4, (OrderLine(9, 1),))]

def test_split_rl_only():
    assert [p.items for p in split_trips([OrderLine(9, 2)], 4, frozenset({9}))] == [
        (OrderLine(9, 1),), (OrderLine(9, 1),)]
```
  DB 시험 `test_place_rl_order_makes_trips`: `box_blue` 3개 입고 뒤 일반 2 + `box_blue` 3 → 운반 건 4개, 뒤 3개는 각 `trip_item` 1줄 · 1개. (품목 합 9 → `OVER_MAX_ITEMS`는 지금도 통과하는 회귀 시험이므로 `box_blue`를 섞은 9개 사례 하나만 회귀로 둠.)
- [ ] **Step 2: 실패 확인** — 브리지 명령으로 `test_intake.py` → `split_trips` 인자 오류 · 운반 건 수 다름.
- [ ] **Step 3: 구현** — `_place`의 상품 확인 쿼리를 `SELECT product_id, handling FROM product …`로 바꿔 `stand_ids`를 만들어 넘김. 한도 · 재고 · 이력은 그대로.
- [ ] **Step 4: 통과 확인** — `test_intake.py` → PASS.
- [ ] **Step 5: 커밋** — `feat(bridge): 접수 — RL 상품은 1개씩 일반 운반 건 뒤에 나눔`

### Task 3: 넘기기 · central 복원 — 넘길 수 없는 RL 운반 건 빼기

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/dispatch.py`(`head_item`)
- Modify: `pc/service_bridge/service_bridge/core/board_trips.py`(`_read`에 인자, `list_board_trips`만 사용)
- Test: `pc/service_bridge/test/test_dispatch.py`, `pc/service_bridge/test/test_board_trips.py`(있으면 그 파일, 없으면 새로)

**Interfaces:**
- Consumes: Task 1 `v_rl_trip_held`, Task 2 운반 건 모양.
- Produces:
  - `head_item(conn)`: `WHERE`에 `AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip_held)`. 순서 그대로.
  - `_read(conn, hide_held_rl: bool = False)`: 참이면 같은 조건으로 뺌. `list_board_trips`는 `True`, `list_open_trips`는 지금처럼 `False`(복구의 "목록에 없으면 끝난 건" 판단을 바꾸지 않음, 계획 2에서 따짐).

- [ ] **Step 1: 실패하는 시험** (주문은 `place_order`, 상태는 기존 시험이 바꾸는 방법을 따르고 직접 UPDATE면 `orders.status`도 요약대로):
  - `test_head_skips_waiting_rl_trip`: 주문 A(일반 1 + RL 1)의 일반 건 넘김 확정, 주문 B(일반 1) 접수 → `head_item`은 B의 건.
  - `test_rl_held_then_released`: 위에서 A 일반 건 `HELD` → A의 RL 건이 아님. 같은 건을 `PARTIAL`로 → `head_item`은 A의 RL 건(B보다 이름). (다른 사례로 `CANCELLED`도.)
  - `test_rl_only_order_goes_at_once`: RL만 2개인 주문 → 그 주문 `-1`(회귀).
  - `test_board_trips_hides_held_rl`: A 일반 건 `TRANSPORTING`일 때 `list_board_trips` 결과에 A의 RL 건 없음, `list_open_trips`(지금 epoch) 결과에는 있음.
  - `test_board_trips_shows_rl_after_general_done`: A 일반 건 `SHIPPED` 뒤 `list_board_trips`에 A의 RL 건 있음.
- [ ] **Step 2: 실패 확인** — 브리지 명령으로 두 시험 파일 → `test_head_skips_waiting_rl_trip` · `test_board_trips_hides_held_rl` 등 실패.
- [ ] **Step 3: 구현** — 위 Interfaces 그대로.
- [ ] **Step 4: 통과 확인** — 두 파일 → PASS, 브리지 전체 → 실패 0.
- [ ] **Step 5: 커밋** — `feat(bridge): 넘기기 · central 복원 — RL 운반 건은 같은 주문 일반 운반 건이 끝난 뒤`

### Task 4: 고객 상태 말 "RL 상품 준비 중"

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/customer.py`(`status_text`, `rl_wait_of`)
- Modify: `pc/service_bridge/service_bridge/core/snapshot.py`(`_orders` · `customer_snapshot` · 관리자 스냅샷 호출부)
- Modify: `pc/service_bridge/service_bridge/core/events.py`(`route`)
- Modify: `pc/service_bridge/service_bridge/web/app.py`(사건 처리 L417-L450: 기존 `to_thread` DB 읽기 안에서 RL 대기 조회, DB 오류면 기존 "스냅샷 다시 보냄" 길)
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js`(`progressIndex`)
- Test: `pc/service_bridge/test/test_snapshot_events.py`, `pc/service_bridge/test/test_web.py`, `pc/service_bridge/service_bridge/web/static/test/words.test.js`

**Interfaces:**
- Consumes: Task 1 `v_order_rl_wait`.
- Produces:
  - `RL_WAIT_TEXT = "RL 상품 준비 중"`, `status_text(status: str, rl_wait: bool = False) -> str`.
  - `RlWait = tuple[int, bool]`(account_id, general_placed). `rl_wait_of(conn, order_id: str) -> RlWait | None`.
  - `_orders(...)`가 줄마다 `rl_wait: RlWait | None`을 더해 돌려줌. 고객 스냅샷 주문 줄에 `status_text`(RL 대기면 `RL_WAIT_TEXT`)와 RL 대기일 때만 `"rl_pickup": "WITH_GENERAL" | "RL_ONLY"`(`general_placed`로). 관리자 스냅샷은 지금 모양 그대로(새 칸 무시).
  - `route(event_type, seq, data, ts, rl_wait: RlWait | None = None) -> list[Outgoing]`: `order_changed`면 고객 줄에 RL 대기 말 · `rl_pickup` 반영. `trip_changed`이고 `rl_wait`가 있으면 관리자 줄에 더해 그 고객에게 `order_changed {order_id, status_text: RL_WAIT_TEXT, rl_pickup}`.
  - app: `order_changed`이거나 `trip_changed`이고 `data["status"]`가 끝난 상태일 때만 `rl_wait_of`를 부름.
  - JS `progressIndex("RL 상품 준비 중") === 3`.

- [ ] **Step 1: 실패하는 시험**
  - 단위: `test_status_text_rl_wait`, `test_route_trip_terminal_rl_wait`(`rl_wait=(7, True)` → 관리자 1줄 + 고객 7 `order_changed` 1줄, 말 `RL_WAIT_TEXT`, `rl_pickup` `"WITH_GENERAL"`; `None`이면 관리자 1줄만).
  - DB 스냅샷: `test_snapshot_rl_wait`(일반 `SHIPPED` placed>0 · RL `RECEIVED` → 고객 말 `RL_WAIT_TEXT`, `rl_pickup` `"WITH_GENERAL"`), `test_rl_only_received_is_plain`(RL만 든 주문 접수 직후 `"접수됨"`, `rl_pickup` 없음).
  - 실제 WS 경로(`test_web.py`의 기존 WS 시험 틀): `test_ws_rl_wait_on_last_general_ship` — 혼합 주문의 일반 건을 실제 보고 경로(`ReportTrip` 처리 함수)로 `SHIPPED` 커밋 → 그 계정 WS가 `order_changed` 말 `RL_WAIT_TEXT`를 받음, 다시 접속한 스냅샷도 같은 말.
  - JS `words.test.js`: `progressIndex("RL 상품 준비 중") === 3`.
- [ ] **Step 2: 실패 확인** — 브리지 · 화면 시험 → 해당 시험 실패.
- [ ] **Step 3: 구현** — 위 Interfaces 그대로. `_orders`는 `v_order_rl_wait`를 LEFT JOIN.
- [ ] **Step 4: 통과 확인** — 브리지 전체 · 화면 헤드리스 → 실패 0(관리자 스냅샷 모양 단언이 그대로인지 확인).
- [ ] **Step 5: 커밋** — `feat(bridge): 고객 상태 말 "RL 상품 준비 중" — 일반 운반 건이 끝나고 RL 운반 건만 남았을 때`

### Task 5: 화면 — 고객 받는 곳 안내, 관리자 RL 표시

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js`(안내 글 상수)
- Modify: `pc/service_bridge/service_bridge/web/static/customer/state.js`(주문 줄에 `rlPickup`) · `customer/app.js`(주문 카드 L84-L100)
- Modify: `pc/service_bridge/service_bridge/core/snapshot.py`(`stock()` 줄에 `handling`)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/state.js`(`columns()` L899-L932, 운반 건 줄 라벨)
- Test: `customer.test.js`, `admin.test.js`, `pc/service_bridge/test/test_snapshot_events.py` · `test_web.py`(재고 줄 정확한 키 단언)

**Interfaces:**
- Consumes: Task 4 `RL_WAIT_TEXT` · `rl_pickup`, Task 1 `handling`.
- Produces: `words.js` `RL_PICKUP_HINT = { WITH_GENERAL: "먼저 나온 상품은 출고대에서 받으세요. 남은 상품은 준비되면 RL 적재대에서 받습니다.", RL_ONLY: "상품은 준비되면 RL 적재대에서 받습니다." }`, `RL_PLACE_LABEL = "RL 적재대"`; `stock()` 줄 `{…, "handling": "PICK" | "STAND_LOAD"}`(스냅샷 · 고객 · 관리자 WS `stock` 모두); `columns()`가 운반 건 줄마다 `label`(RL이면 `RL_PLACE_LABEL`, 아니면 `""`)을 더해 돌려줌.

- [ ] **Step 1: 실패하는 시험**
  - pytest `test_stock_has_handling` + 재고 줄 키를 정확히 단언하는 기존 시험에 `handling` 더함.
  - `customer.test.js`: `rl_pickup` `WITH_GENERAL`이면 카드에 `RL_PICKUP_HINT.WITH_GENERAL`, `RL_ONLY`면 `RL_PICKUP_HINT.RL_ONLY`, 없으면 안내 없음.
  - `admin.test.js`: `columns()` 결과에서 모든 품목이 `STAND_LOAD`인 운반 건 줄 `label === "RL 적재대"`, 일반 줄 `""`. 기존 `headText` · `stockLine` 단언은 그대로 통과.
- [ ] **Step 2: 실패 확인** — 브리지 · 화면 시험 → 해당 시험 실패.
- [ ] **Step 3: 구현** — 고객: `state.js`가 `rl_pickup`을 `rlPickup`으로 옮기고, `app.js`가 카드 끝에 `h("p", "o-hint", RL_PICKUP_HINT[o.rlPickup])`. 관리자: `columns()`가 재고 목록의 `handling`으로 라벨을 만들고 `app.js` 렌더러가 줄 글 끝에 붙임. `style.css`에 `.o-hint` 한 줄(작은 회색 글, 기존 색 변수).
- [ ] **Step 4: 통과 확인** — 브리지 전체 · 화면 헤드리스 → 실패 0.
- [ ] **Step 5: 커밋** — `feat(web): RL 상품 받는 곳 안내(고객) · RL 적재대 표시(관리자)`

### Task 6: 마무리 확인과 PR 준비 (병합하지 않음)

- [ ] **Step 1:** 린트 명령 → 새 경고 없음(기존 경고는 그대로).
- [ ] **Step 2:** ROS 없는 수집 확인 → 수집 오류 0. 주문 DB · 브리지 · 화면 시험 마지막 실행 → 실패 0.
- [ ] **Step 3:** PR 본문 준비(올리기는 사용자가 요청할 때): **"계획 2와 함께 병합 — 이 PR만 병합하지 않음"**을 맨 위에, 마이그레이션 적용 순서(`es04-estop` 뒤, 정상 · 시험 모드 DB, DB → 브리지), `box_blue` 재고 0 · 입고 금지의 까닭, 명세 v0.27에 넣을 줄(고객 상태 말 · `rl_pickup` · 재고 줄 `handling`), 시험 결과. `ci-ros` 라벨은 붙이지 않음.
