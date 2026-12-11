# C-01 ④ 관리자 화면 · 관리 명령 구현 계획 (PR 2)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 로봇에서 떨어진 보류(되살린 보류 · 치움 · 격리 `ROBOT_FAULT` 보류)를 관리자가 화면 버튼으로 끝내도록, 브리지가 `force_ship` · `requeue_trip` · `reinstate` 명령을 열고, 운반 건 자료에 `held_from` · `revived`를 싣고, 접수 때 5-1 표로 맞지 않는 명령을 거절하며, 웹이 같은 표로 버튼을 고르고 Pode 카드에 "바구니 확인 대기"와 [다시 투입]을 보인다.

**Architecture:** 운반 건 한 줄의 화면 자료를 DB 함수 `trip_event_data(trip_id)` 하나로 모아 트리거(`trip_changed`) · 스냅샷 · 접수 검사가 함께 쓴다. `held_from`은 `status_history`의 마지막 "보류에 들어간 줄", `revived`는 보고 번호 `(report_epoch, report_n)`와 `bridge_session.epoch`로 계산한다. 5-1 표는 브리지 `core/hold_buttons.py`와 웹 `holdButtons` 두 곳에 있고, 같은 사례 파일(JSON) 하나로 두 시험이 같음을 지킨다.

**Tech Stack:** Python 3.12(service_bridge, pytest), psycopg 3, PostgreSQL(plpgsql · SQL 함수 · CHECK · 마이그레이션), rclpy(명령 송신 시험), 바닐라 JS ES 모듈(관리자 화면, headless chromium 시험).

**Spec:** `docs/superpowers/specs/2026-12-10-sprint6-c01-recovery-design.md` (4판, 사용자 승인 3판 + 12-10 진행 순서 안내). 이 계획이 맡는 곳: 4-3(웹 표시), 5-1 표, 5-3(명령 열기 · DB · 직전 상태 · 되살림), 5-4, 7장 PR 2 시험.

## Global Constraints

- 브랜치: `feat/sprint6-c01-admin` (`feat/sprint6-c01-recovery`에서 만듦, PR 1 `feat/sprint6-c01-core`와 나란히). push · PR은 사용자가 말할 때만.
- **선행: ① 브랜치(`feat/sprint6-c01-bridge`)의 contract 1.8 `robot_status: [BASKET_CHECK]` 커밋.** 이 계획은 문자열 `"BASKET_CHECK"`만 쓰고 contract를 읽지 않는다. C-09a(`feat/sprint6-c09a-report-event`)가 먼저 병합되면 `words.js` `ALERT_CODE_TEXT` · 명세 3.1에서 겹칠 수 있으니 그때 다시 맞춘다.
- **contract 칸 · 타입 · 이름을 더하지 않는다**(설계 4-3). `held_from` · `revived` · `fault_reason`(웹 로봇 줄) · 본문 `basket`은 웹 칸(명세 3.1)일 뿐이다. 새 contract 이름이 필요해지면 멈추고 사용자에게 묻는다.
- **주문 코어(`pc/fleet_core`) · fleet 노드(`pc/fleet_manager`) 코드는 고치지 않는다.** PR 1과 공유하는 것은 설계 5-1 표뿐이다. 그래서 `pseudocode.md`도 고치지 않는다.
- 5-1 표(이 PR의 규칙 원본, 브리지 · 웹 같음). "떨어진 보류" = `status='HELD'`이고 `revived`이거나 `hold_reason='ROBOT_FAULT'`. 담은 수 = 품목 `qty_placed` 합(브리지는 `uncertain`을 모름, 주문 코어가 다시 보고 `ORDER_STATE`로 거절).
  - `force_ship`: `held_from='TRANSPORTING'` 또는 `hold_reason='ROBOT_FAULT'`
  - `requeue_trip`: `held_from`이 `TRANSPORTING`이 아니고 담은 수 0
  - `force_partial`: `held_from`이 `TRANSPORTING`이 아니고 담은 수 1 이상
  - 떨어진 보류가 아니면(로봇에 묶인 보류 · 보류 아님) 브리지는 이 세 명령을 검사하지 않고(지금처럼 fleet이 판단, IR-60), 웹은 지금 버튼 그대로(HELD → [일부 출고 강제 처리]).
- `held_from` = 그 건의 `status_history` 가운데 `to_status='HELD' AND from_status IS DISTINCT FROM 'HELD'`인 마지막 줄(`history_id` 최대)의 `from_status`. 지금 상태가 `HELD`가 아니면 null(hold_reason과 같은 꼴). 그런 줄이 없으면 null.
- `revived` = `status='HELD' AND report_epoch IS NOT NULL AND (report_epoch < E OR report_n = 0)`, `E` = `bridge_session`의 `node='fleet'` 줄 `epoch`. 세션 줄이 없으면 false. 늘 true/false(null 아님). 근거(① 코드 `core/hello.py:94-152`): 새 `boot_id` Hello는 진행 중 건을 `HELD`로 바꾸며 번호를 `(E, 0)`으로 두고, 이미 `HELD`였던 건(`ACTIVE`에 없음)은 옛 번호 `(E' < E, n)`로 남긴다. 새 fleet의 첫 보고는 `(E, 1)`부터라 `report_n = 0`은 Hello만 만든다.
- 접수 거절: 떨어진 보류에 표에 없는 명령이면 `PlaceError(409, "ORDER_STATE", "보류 직전 상태 · 담은 수로는 받을 수 없는 명령", {"allowed": [...]})`, `admin_action` 줄을 쓰지 않고 깨우지 않는다. 같은 키로 다시 온 요청은 이 검사보다 먼저 처음 답을 준다.
- 새 관리 명령: `force_ship`(`TripCommand`, `FORCE_SHIP`), `requeue_trip`(`TripCommand`, `REQUEUE_TRIP`), `reinstate`(`Reinstate`, `REINSTATE`, 대상 `PODES`, 본문 `basket`은 `EMPTY` · `NONE` 필수, 다른 명령에 오면 400).
- 마이그레이션: `2026-12-10-c01-trip-hold-view.sql`(함수) · `2026-12-10-admin-action-requeue-trip.sql`(CHECK). 둘 다 `BEGIN; … COMMIT;`, 머리 주석에 "이미 있는 DB용 · 본문은 `order_db_extra.sql`과 같게 · 배포 순서 DB → 브리지 → fleet". 앞선 마이그레이션(`2026-12-09-c03-trip-notify.sql` 등) 뒤에 적용.
- 문서 · 주석 · 커밋 메시지는 한국어. 새 사람 이름을 쓰지 않는다. 고치지 않는 파일: `interfaces/`, `pc/fleet_core/`, `pc/fleet_manager/`, `reports/`, 다른 `docs/superpowers/plans/*`, `docs/기능_목록/기능_목록.csv`, drawio.
- DB 비밀번호 파일(`~/.pgpass`, `design/db/secrets/` 등)은 열지 않는다. bare `git stash` 금지.
- 커밋: 파일 경로를 하나씩 `git add`(`-A` · `.` 금지). 커밋마다 앞에 **커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)**. 훅이 decision-scout를 요구하면 돌리고 `[사용자 결정 필요]`가 나오면 멈춰 보고. 메시지 끝 줄 `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>`.
- 인터페이스 명세(`docs/설계/인터페이스_명세.md`) 3.1을 바꾸는 작업은 같은 커밋에서 고친다. 판은 첫 커밋에서 v0.18(머리 · 8장 이력 한 줄)로 올리고, 뒤 작업은 같은 이력 줄에 덧붙인다(PR 1과 판이 겹치면 늦게 병합하는 쪽이 올림).
- 시험 명령(worktree 뿌리에서):
  - 브리지(약 4분, 시작 기준 589 passed): `source /opt/ros/jazzy/setup.bash && source /home/ane/dev_ws/roscamp-repo-2/install/setup.bash && PYTHONPATH=$PWD/pc/fleet_core:$PYTHONPATH IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest pc/service_bridge/test -q -p no:cacheprovider` (파일 하나만이면 끝 경로를 바꿔 씀. 이하 "브리지 명령")
  - DB: `IFP_PG_DSN=service=ifp_test_admin ~/venv/iponic/bin/python -m pytest design/db/tests -q -p no:cacheprovider` (이하 "DB 명령")
  - 화면: `bash pc/service_bridge/service_bridge/web/static/test/run_headless.sh` → 끝 줄 `결과: 통과 N · 실패 0` (이하 "화면 명령")
  - fleet_core 시험(`cd pc/fleet_core && python3 -m pytest -q`)은 이 PR이 fleet_core를 고치지 않으므로 돌리지 않는다. 브리지 시험과 한 pytest 실행에 섞지 않는다(conftest 이름 충돌).

## Review Focus

1. **같은 키로 다시 보냈는데 그 사이 건 상태가 바뀜**(첫 202를 잃었고 fleet이 이미 처리해 `SHIPPED`이 됐거나 `revived`가 바뀜): 처음 답(202, 같은 `request_id`)을 줘야 하고 `ORDER_STATE`가 되면 안 된다 → Task 4 `test_replay_is_answered_before_the_hold_check`.
2. **재시작 전에 이미 보류였던 건**(`ARM_FAULT`, 옛 번호 `(E', n)`): 건 줄은 안 바뀌어도 Hello 뒤 `revived`가 true가 되므로 열린 관리자 화면에 새 버튼이 떠야 한다 → Task 2 `test_restart_announces_older_holds_as_revived`.
3. **브리지가 본 담은 수는 0인데 주문 코어에는 `uncertain`이 있음**: 브리지는 `requeue_trip`을 받아 보내고(SENT), fleet의 `ORDER_STATE` 거절이 카드에 "거절: 상태가 맞지 않음(ORDER_STATE)"으로 보이며 버튼은 그대로 남는다 → Task 4 `test_requeue_with_zero_placed_is_sent_core_decides_uncertain`, Task 6 `admin: 접수 409 ORDER_STATE는 거절로 보임`.
4. **보류 중 사유만 바뀜**(`FLEET_RESTART` → `ROBOT_FAULT`, HELD → HELD 줄): `held_from`은 보류에 들어가기 전 상태 그대로여야 한다(`HELD`가 되면 버튼이 틀림) → Task 1 `test_trip_changed_held_from_skips_reason_only_rows`.
5. **[다시 투입]을 같은 키 · 다른 `basket`으로 다시 보냄**, 또는 `basket` 없이 보냄: 409 `IDEMPOTENCY_CONFLICT` · 400 `BAD_REQUEST`, 줄을 더 쓰지 않음 → Task 3 `test_reinstate_same_key_other_basket_is_409`, `test_reinstate_without_basket_is_400`.

---

## 파일 구조

| 파일 | 할 일 |
|---|---|
| `design/db/order_db_extra.sql` | `trip_event_data` 함수, `fn_notify_change` 운반 건 가지가 그 함수를 씀, CHECK에 `REQUEUE_TRIP` |
| `design/db/migrate/2026-12-10-c01-trip-hold-view.sql` · `2026-12-10-admin-action-requeue-trip.sql` | 이미 있는 DB용 바꿈 파일 |
| `design/db/tests/test_notify.py` · `test_constraints.py` | 새 칸 · 마이그레이션 시험 |
| `pc/service_bridge/service_bridge/core/snapshot.py` | `TRIP_JSON_SQL` → 함수 호출 |
| `pc/service_bridge/service_bridge/core/hello.py` | 옛 세대 보류에 `trip_changed` 한 줄씩 |
| `pc/service_bridge/service_bridge/core/hold_buttons.py` (새) | 5-1 표 |
| `pc/service_bridge/service_bridge/core/admin_commands.py` | 새 명령 셋, `basket`, 접수 검사 |
| `pc/service_bridge/service_bridge/web/app.py` | 본문 `basket` |
| `pc/service_bridge/service_bridge/ros/convert.py` · `command_sender.py` | `Reinstate` 요청, 로봇 줄 `fault_reason` |
| `pc/service_bridge/service_bridge/web/static/common/words.js` · `admin/state.js` · `admin/app.js` · `common/demo_scenes.js` | 버튼 · 확인 창 · 로봇 카드 · 장면 |
| `pc/service_bridge/service_bridge/web/static/test/hold_buttons_cases.json` (새) | 5-1 표 사례(파이썬 · JS 시험이 함께 읽음) |
| 문서: 명세 3.1, `docs/superpowers/specs/2026-11-18-order-db-design.md` 4.9 · 4.14, `design/db/README.md`, `pc/service_bridge/README.md` | 해당 작업과 같은 커밋 |

---

### Task 1: 운반 건 자료 함수 `trip_event_data` · `held_from` · `revived`

**Files:**
- Modify: `design/db/order_db_extra.sql:419-475` (`fn_notify_change` 앞에 함수, 운반 건 가지 448-457을 `ev_data := trip_event_data(NEW.trip_id);`로)
- Create: `design/db/migrate/2026-12-10-c01-trip-hold-view.sql` (`CREATE OR REPLACE FUNCTION trip_event_data …` + `CREATE OR REPLACE FUNCTION fn_notify_change() …` 본문 전체, `2026-12-09-c03-trip-notify.sql`과 같은 꼴)
- Modify: `pc/service_bridge/service_bridge/core/snapshot.py:14-24` (`TRIP_JSON_SQL = "trip_event_data(t.trip_id)"`, 주석은 "DB 함수 하나를 트리거와 함께 씀")
- Modify: `docs/설계/인터페이스_명세.md` 3.1 `trip_changed` 줄 · 관리자 스냅샷 문단, 머리 v0.18 · 8장 이력
- Modify: `docs/superpowers/specs/2026-11-18-order-db-design.md` 4.14 · 머리 고침 이력, `design/db/README.md` `migrate/` 줄
- Test: `design/db/tests/test_notify.py`, `pc/service_bridge/test/test_snapshot_events.py`

**Interfaces:**
- Produces: SQL `trip_event_data(p_trip_id text) RETURNS jsonb LANGUAGE sql STABLE` — 지금 칸(`trip_id, order_id, status, robot_id, items, hold_reason, pause_reason`)에 `held_from`(text|null) · `revived`(boolean)를 더한 객체, 없는 건이면 NULL. 세션 줄은 `node = 'fleet'`(주석: `core/hello.py` `NODE`와 같은 값). Task 2 · 4가 이 함수를 부른다.
- Produces: 웹 칸 `held_from: str|null`, `revived: bool` (스냅샷 `trips` 줄과 `trip_changed` data 같음). Task 6 · 7이 쓴다.

- [ ] **Step 1: 실패하는 시험 쓰기**

`design/db/tests/test_notify.py` (기존 `make_account` · `make_product` · `make_order` · `last()` 꼴):

```python
def test_trip_changed_held_from_skips_reason_only_rows(conn):
    # FILLING → HELD(ARM_FAULT, 번호 (1,3)), 이어서 HELD → HELD(ROBOT_FAULT, 번호 (1,4)) 이력 · 갱신
    assert last()["held_from"] == "FILLING" and last()["hold_reason"] == "ROBOT_FAULT"

def test_trip_changed_held_from_is_null_without_history_or_when_not_held(conn):
    # 이력 없이 HELD로만 바꿈 → held_from None. 그 뒤 ASSIGNED → None

@pytest.mark.parametrize("status, epoch, n, revived", [
    ("HELD", 1, 5, True), ("HELD", 2, 0, True), ("HELD", 2, 1, False),
    ("HELD", None, None, False), ("FILLING", 1, 5, False)])
def test_trip_changed_revived_follows_report_numbers(conn, status, epoch, n, revived):
    # bridge_session ('fleet', 2, 'b') 넣고 건을 (status, epoch, n)으로 갱신
    assert last()["revived"] is revived

def test_trip_changed_revived_is_false_without_session(conn):
    # 세션 줄 없음, HELD (1, 0) → False

def test_trip_hold_view_migration_applies_on_current_schema(conn):
    # 마이그레이션 파일을 그대로 실행(이미 함수가 있는 새 DB) → 오류 없음,
    # 그 뒤 HELD 갱신 사건에 held_from · revived 키가 있음
```

`pc/service_bridge/test/test_snapshot_events.py`:

```python
def test_admin_snapshot_trip_held_from_and_revived(conn, seeded):
    # Hello로 epoch 1 → 건을 TRANSPORTING (1,2) → HELD (1,3)+이력(TRANSPORTING→HELD, ROBOT_FAULT)
    # → 두 번째 Hello(다른 boot_id)로 epoch 2
    trip, = [t for t in snap["trips"] if t["trip_id"] == tid]
    assert trip["held_from"] == "TRANSPORTING" and trip["revived"] is True
```

이 건의 마지막 사건과의 비교는 Task 2 몫이다(세대만 오른 건은 Task 2 전에는 사건이 없음). 사건과 같은 모양은 기존 `test_admin_snapshot_shape`(모든 `trips` == 마지막 사건)가 지킨다.

- [ ] **Step 2: 실패 확인**

Run: DB 명령 끝에 `design/db/tests/test_notify.py`, 브리지 명령 끝을 `pc/service_bridge/test/test_snapshot_events.py`로
Expected: `KeyError: 'held_from'` · 마이그레이션 파일 없음(`FileNotFoundError`).

- [ ] **Step 3: 구현**

- `order_db_extra.sql`: `fn_notify_change` 앞에 `trip_event_data`. 본문은 지금 운반 건 가지의 `jsonb_build_object`에 두 칸을 더한 것:
  - `'held_from', CASE WHEN t.status = 'HELD' THEN (SELECT h.from_status FROM status_history h WHERE h.trip_id = t.trip_id AND h.to_status = 'HELD' AND h.from_status IS DISTINCT FROM 'HELD' ORDER BY h.history_id DESC LIMIT 1) END`
  - `'revived', t.status = 'HELD' AND t.report_epoch IS NOT NULL AND COALESCE((SELECT t.report_epoch < s.epoch OR t.report_n = 0 FROM bridge_session s WHERE s.node = 'fleet'), false)`
  - 함수 위 주석: 두 칸의 뜻(Global Constraints 문장), "트리거 · 스냅샷 · 관리 명령 접수가 함께 씀(C-01 ④)".
- 트리거의 운반 건 가지: `ev_data := trip_event_data(NEW.trip_id);` (없는 건이면 NULL → 지금처럼 사건 없음).
- 마이그레이션은 위 두 함수를 `CREATE OR REPLACE`로(새 DB에 다시 실행해도 됨). 머리 주석 3줄은 Global Constraints 문구.
- `snapshot.py`: 위대로. `admin_snapshot`의 SQL은 그대로.
- 명세 3.1 `trip_changed` 줄에 `held_from`(정의 · 사유만 바뀐 줄 건너뜀) · `revived`(보고 번호 규칙, 웹 칸이며 contract 변경 없음), 스냅샷 문단에 "`trips` 줄도 같음". 머리 v0.18 · 이력 "C-01 ④, contract 변경 없음(1.8)".
- order-db 설계 4.14에 함수와 두 칸, README `migrate/` 줄에 새 파일(적용 순서: c03-trip-notify 뒤).

- [ ] **Step 4: 통과 확인**

Run: DB 명령(전체) · 브리지 명령(전체)
Expected: 실패 0. 기존 `test_admin_snapshot_shape`(스냅샷 == 사건)도 통과.

- [ ] **Step 5: 커밋**

DB 원본 · 스키마 변경 작업이다. **커밋 전 spec-reviewer 점검도 함**(명세 · DB 설계도 고침).
커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add design/db/order_db_extra.sql design/db/migrate/2026-12-10-c01-trip-hold-view.sql design/db/tests/test_notify.py design/db/README.md pc/service_bridge/service_bridge/core/snapshot.py pc/service_bridge/test/test_snapshot_events.py "docs/설계/인터페이스_명세.md" docs/superpowers/specs/2026-11-18-order-db-design.md
git commit -m "feat(db): 운반 건 자료 함수 trip_event_data — held_from · revived (C-01 ④)"
```

---

### Task 2: Hello 뒤 옛 세대 보류에 `trip_changed`

**Files:**
- Modify: `pc/service_bridge/service_bridge/core/hello.py:94-152` (`_hold_active` 끝에서 새 함수 호출, 모듈 머리 주석 한 줄)
- Modify: `docs/superpowers/specs/2026-11-18-order-db-design.md` 4.14 한 줄(같은 고침 이력 줄에 덧붙임)
- Test: `pc/service_bridge/test/test_hello.py`

**Interfaces:**
- Consumes: Task 1 `trip_event_data`.
- Produces: `_announce_old_holds(conn, epoch: int) -> None` (`hello.py`) — `INSERT INTO ws_event (type, data) SELECT 'trip_changed', trip_event_data(trip_id) FROM trip WHERE status = 'HELD' AND report_epoch < %s ORDER BY trip_id`. 이번 Hello가 `HELD`로 바꾼 건은 번호가 `(epoch, 0)`이라 빠지고 트리거가 사건을 낸다. 같은 `boot_id` Hello(epoch 그대로)는 부르지 않는다.

까닭(주석에 적음): 옛 세대 보류는 줄이 바뀌지 않아 트리거가 돌지 않는데 `revived`는 세대가 오르며 바뀐다. 보고는 세션 줄 공유 잠금으로 이 트랜잭션을 기다리므로 그 사이 건이 바뀌지 않는다(① 세대 막기).

- [ ] **Step 1: 실패하는 시험 쓰기**

```python
def test_restart_announces_older_holds_as_revived(pool, conn, seeded):
    # Hello b1 → 1. 건을 FILLING (1,2) → HELD (1,3) + 이력(FILLING→HELD, ARM_FAULT)
    # 사건 수 기억 → Hello b2 → 2
    # 그 건의 trip_changed가 하나 늘고, 마지막 data의 revived is True, held_from == "FILLING", hold_reason == "ARM_FAULT"

def test_restart_does_not_announce_twice_the_trips_it_holds(pool, conn, seeded):
    # Hello b1. 건 TRANSPORTING (1,2) → Hello b2 → 그 건의 trip_changed는 정확히 하나 늘고 revived is True

def test_same_boot_id_hello_announces_nothing(pool, conn, seeded):
    # HELD (1,3) 건. Hello b1 다시 → ws_event 줄 수 그대로
```

- [ ] **Step 2: 실패 확인** — 브리지 명령 끝을 `pc/service_bridge/test/test_hello.py`로. Expected: 첫 시험 FAIL(사건 수 그대로).

- [ ] **Step 3: 구현** — Interfaces대로. `_hold_active`가 이력 · 요약을 다 쓴 뒤 `_announce_old_holds(conn, epoch)`를 부른다(첫 세션 · 새 세션 둘 다 `_hold_active`를 지나므로 한 곳). 로그는 더하지 않는다.

- [ ] **Step 4: 통과 확인** — 브리지 명령(전체) 실패 0.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/core/hello.py pc/service_bridge/test/test_hello.py docs/superpowers/specs/2026-11-18-order-db-design.md
git commit -m "feat(bridge): Hello가 옛 세대 보류에 trip_changed를 남김 — revived 바뀜을 화면에 (C-01 ④)"
```

---

### Task 3: 관리 명령 `force_ship` · `requeue_trip` · `reinstate` 열기 · DB CHECK

**Files:**
- Modify: `design/db/order_db_extra.sql:49-60` (주문 조치 줄에 `'REQUEUE_TRIP'`)
- Create: `design/db/migrate/2026-12-10-admin-action-requeue-trip.sql` (`2026-12-10-admin-action-manual-ship.sql`과 같은 꼴, 목록은 지금 목록 + `'REQUEUE_TRIP'`)
- Modify: `pc/service_bridge/service_bridge/core/admin_commands.py:39-46` (`COMMANDS`), `:63-71` (`AdminCommandIn`), `:145-147` (payload), `:174-176` (다시 온 요청 비교), `:193-216` (`SendItem` · `pending_sends`)
- Modify: `pc/service_bridge/service_bridge/web/app.py:133-140` (`_CommandBody`), `:389-422` (`post_admin_command`)
- Modify: `docs/설계/인터페이스_명세.md` 3.1 `POST /api/admin/commands/{command}` 줄, `docs/superpowers/specs/2026-11-18-order-db-design.md` 4.9, `design/db/README.md`, `pc/service_bridge/README.md` "관리 명령" 절
- Test: `pc/service_bridge/test/test_admin_commands.py`, `pc/service_bridge/test/test_web.py`, `design/db/tests/test_constraints.py`

**Interfaces:**
- Produces (`admin_commands.py`):
  - `"force_ship": CommandSpec("TripCommand", "trip_id", ("FORCE_SHIP",))`, `"requeue_trip": CommandSpec("TripCommand", "trip_id", ("REQUEUE_TRIP",))`, `"reinstate": CommandSpec("Reinstate", "robot_id", ("REINSTATE",), targets=PODES)`.
  - `BASKETS = ("EMPTY", "NONE")` (`Reinstate.srv` `BASKET_*`, core는 srv를 읽지 않으므로 시험이 같음을 지킴).
  - `AdminCommandIn.basket: str = ""` (reinstate 전용). 비어 있지 않으면 `payload["basket"]`에 둔다. `_replay_or_conflict`는 `(row[8] or {}).get("basket", "") != req.basket`도 충돌로 본다.
  - `SendItem.basket: str = ""`, `pending_sends`가 payload에서 채운다. Task 5가 쓴다.
- Produces (`app.py`): `_CommandBody.basket: Literal["EMPTY", "NONE"] | None = None`. `command == "reinstate"`이고 없으면 400 `BAD_REQUEST` "reinstate는 basket(EMPTY · NONE)이 필요", 다른 명령에 오면 400 "basket은 reinstate에만 쓴다". `AdminCommandIn(..., basket=body.basket or "")`.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test_admin_commands.py` (기존 `manual_ship` 시험 꼴):
- `test_baskets_match_the_reinstate_srv` — `(Reinstate.Request.BASKET_EMPTY, Reinstate.Request.BASKET_NONE) == BASKETS` (`from fleet_interfaces.srv import Reinstate`).
- `test_force_ship_and_requeue_trip_are_placed_for_a_trip` — 각각 SENT, `action` `FORCE_SHIP` · `REQUEUE_TRIP`, `trip_id` 채움. (대상은 기존 `held` 고정물: 이력 · 번호 없는 HELD → 떨어진 보류가 아니므로 Task 4 뒤에도 그대로 통과.)
- `test_reinstate_is_placed_for_a_pode_with_its_basket` — 대상 `pode1`, `basket="EMPTY"` → `action == "REINSTATE"`, `robot_id == "pode1"`, `payload["basket"] == "EMPTY"`.
- `test_reinstate_to_an_arm_is_unknown_robot` — `arm_left` → 404 `UNKNOWN_ROBOT`, 메시지 "Pode 이름이 아님".
- `test_reinstate_same_key_other_basket_is_409` — 같은 키 `EMPTY` 다음 `NONE` → 409, 줄 하나.
- `test_pending_sends_carries_the_basket` — `SendItem("…", "reinstate", "pode1", False, {}, "NONE")`.

`test_web.py`:
- `test_reinstate_without_basket_is_400` · `test_basket_on_other_command_is_400` — 400 `BAD_REQUEST`, `_admin_actions` 그대로, 깨우기 0.
- `test_admin_command_reinstate_202` — `{"account_id", "robot_id": "pode2", "basket": "NONE"}` → 202, `result == "SENT"`.

`design/db/tests/test_constraints.py`: `test_migration_adds_requeue_trip_and_keeps_rows` — 기존 `test_migration_adds_manual_ship_and_keeps_rows` 꼴(옛 목록 = `OLD_ACTIONS` + `ABORT_TRIP` + `MANUAL_SHIP`).

- [ ] **Step 2: 실패 확인** — 브리지 명령(두 파일), DB 명령(`test_constraints.py`). Expected: `KeyError: 'force_ship'` · `TypeError`(basket) · 마이그레이션 파일 없음.

- [ ] **Step 3: 구현** — Interfaces대로. `test_commands_and_arms_match_contract`가 세 명령의 srv 타입을 contract와 맞춰 본다(바꾸지 않음). 문서: 명세 3.1 명령 목록에 셋과 본문 `basket`(reinstate 전용, `EMPTY` · `NONE`, 없거나 다른 명령이면 400), 404 `UNKNOWN_ROBOT`에 "`reinstate`는 Pode 이름이 아님". order-db 설계 4.9 주문 조치에 `'REQUEUE_TRIP'` 접수됨으로 되돌림(마이그레이션 파일 · 배포 순서), README 둘에 같은 내용 한 줄씩.

- [ ] **Step 4: 통과 확인** — 브리지 명령(전체) · DB 명령(전체) 실패 0.

- [ ] **Step 5: 커밋**

DB 원본 · 스키마 변경 작업이다. **커밋 전 spec-reviewer 점검도 함**.
커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add design/db/order_db_extra.sql design/db/migrate/2026-12-10-admin-action-requeue-trip.sql design/db/tests/test_constraints.py design/db/README.md pc/service_bridge/service_bridge/core/admin_commands.py pc/service_bridge/service_bridge/web/app.py pc/service_bridge/test/test_admin_commands.py pc/service_bridge/test/test_web.py pc/service_bridge/README.md "docs/설계/인터페이스_명세.md" docs/superpowers/specs/2026-11-18-order-db-design.md
git commit -m "feat(bridge): 관리 명령 force_ship · requeue_trip · reinstate(basket) · admin_action REQUEUE_TRIP (C-01 ④)"
```

---

### Task 4: 접수 때 5-1 표로 거절 (`ORDER_STATE`)

**Files:**
- Create: `pc/service_bridge/service_bridge/core/hold_buttons.py`
- Create: `pc/service_bridge/service_bridge/web/static/test/hold_buttons_cases.json`
- Modify: `pc/service_bridge/service_bridge/core/admin_commands.py:127-159` (`_place`의 trip 갈래 뒤)
- Modify: `docs/설계/인터페이스_명세.md` 3.1 관리 명령 줄 오류 목록
- Test: `pc/service_bridge/test/test_hold_buttons.py` (새), `test_admin_commands.py`, `test_web.py`

**Interfaces:**
- Consumes: Task 1 `trip_event_data`, Task 3 명령 이름.
- Produces (`hold_buttons.py`, ROS · DB 의존 없음):
  - `HoldView(status: str, hold_reason: str | None, held_from: str | None, revived: bool, placed: int)` (frozen dataclass), `HoldView.of(data: dict) -> HoldView` — `trip_event_data` 결과(`placed` = 품목 `qty_placed` 합).
  - `HOLD_COMMANDS = ("force_ship", "requeue_trip", "force_partial")`
  - `hold_buttons(v: HoldView) -> tuple[str, ...] | None` — 떨어진 보류가 아니면 None. 차례는 `force_ship` 먼저, 다음 `requeue_trip` 또는 `force_partial`(Global Constraints 표).
- Produces (`hold_buttons_cases.json`): `[{"status", "hold_reason", "held_from", "revived", "placed", "buttons"}]`(`buttons`는 목록 또는 null). Task 6 JS 시험도 이 파일을 읽는다. 사례 열둘:

| status | hold_reason | held_from | revived | placed | buttons |
|---|---|---|---|---|---|
| HELD | FLEET_RESTART | TRANSPORTING | true | 2 | [force_ship] |
| HELD | FLEET_RESTART | FILLING | true | 0 | [requeue_trip] |
| HELD | FLEET_RESTART | FILLING | true | 1 | [force_partial] |
| HELD | ARM_FAULT | FILLING_PAUSE | true | 0 | [requeue_trip] |
| HELD | FLEET_RESTART | null | true | 0 | [requeue_trip] |
| HELD | FLEET_RESTART | ASSIGNED | true | 1 | [force_partial] |
| HELD | ROBOT_FAULT | FILLING | false | 2 | [force_ship, force_partial] |
| HELD | ROBOT_FAULT | TRANSPORTING | false | 2 | [force_ship] |
| HELD | ROBOT_FAULT | FILLING | false | 0 | [force_ship, requeue_trip] |
| HELD | ROBOT_FAULT | FILLING | true | 1 | [force_ship, force_partial] |
| HELD | ARM_FAULT | FILLING | false | 1 | null |
| FILLING_PAUSE | null | null | false | 0 | null |

- 접수 검사: `req.command in HOLD_COMMANDS`이면 `SELECT trip_event_data(%s)`로 읽어 `hold_buttons`를 부르고, 목록이 있고 명령이 없으면 `PlaceError(409, "ORDER_STATE", "보류 직전 상태 · 담은 수로는 받을 수 없는 명령", {"allowed": list(buttons)})`. 잠그지 않는다(fleet이 다시 판단). `_replay_or_conflict`가 먼저라 같은 키는 처음 답.

- [ ] **Step 1: 실패하는 시험 쓰기**

`test_hold_buttons.py`:
- `test_cases_follow_the_table` — JSON 파일(`pc/service_bridge/service_bridge/web/static/test/hold_buttons_cases.json`)의 각 사례: `hold_buttons(HoldView(...)) == (tuple(c["buttons"]) if c["buttons"] is not None else None)`.
- `test_view_of_event_data_sums_placed` — `HoldView.of({"status": "HELD", "hold_reason": None, "held_from": "FILLING", "revived": True, "items": [{"qty_placed": 1}, {"qty_placed": 2}]}).placed == 3`.

`test_admin_commands.py` (건을 만들고 `status_history` · 번호 · `bridge_session`으로 떨어진 보류를 만드는 도움 함수 `revived_hold(conn, seeded, held_from, placed, reason="FLEET_RESTART", number=(1, 3))` — 세션 `('fleet', 2, 'b')`(`ON CONFLICT (node) DO UPDATE`), 건 `HELD` · 번호 `number`, 이력 `held_from → HELD`(사유 `reason`), `trip_item.qty_placed` 갱신):
- `test_detached_hold_rejects_a_command_off_the_table` — `TRANSPORTING`, placed 2, `force_partial` → 409 `ORDER_STATE`, `detail == {"allowed": ["force_ship"]}`, `admin_action` 줄 없음.
- `test_detached_hold_accepts_the_table_command` — 같은 건 `force_ship` → SENT.
- `test_requeue_with_zero_placed_is_sent_core_decides_uncertain` — `FILLING`, placed 0, `requeue_trip` → SENT(브리지는 `uncertain`을 보지 않음).
- `test_robot_fault_hold_accepts_force_ship_from_filling` — 번호 `(2, 1)`(되살린 것 아님), 이력 `FILLING → HELD(ROBOT_FAULT)`, placed 1 → `force_ship` SENT, `requeue_trip` 409.
- `test_bound_hold_is_not_checked` — 기존 `held` 고정물에 `requeue_trip` → SENT(fleet이 판단).
- `test_replay_is_answered_before_the_hold_check` — `force_ship` SENT 뒤 건을 `SHIPPED`로 바꾸고 같은 키로 다시 → 처음 답(`replayed is True`), 줄 하나.

`test_web.py`: `test_admin_command_order_state_is_409` — 위 도움 함수로 만든 건에 `force_partial` → 409, `code == "ORDER_STATE"`, 깨우기 0.

- [ ] **Step 2: 실패 확인** — 브리지 명령(세 파일). Expected: `ModuleNotFoundError: service_bridge.core.hold_buttons`, 409 기대에 SENT.

- [ ] **Step 3: 구현** — Interfaces대로. 모듈 머리 주석: "설계 5-1 표. 웹 `admin/state.js` `holdButtons`와 같음, 사례 파일 `web/static/test/hold_buttons_cases.json`을 두 시험이 함께 읽음". 명세 3.1 오류 목록에 "409 `ORDER_STATE`(로봇에서 떨어진 보류에 보류 직전 상태 · 담은 수로 받을 수 없는 `force_ship` · `requeue_trip` · `force_partial`, `detail.allowed`에 받을 수 있는 명령. C-01 설계 5-1)".

- [ ] **Step 4: 통과 확인** — 브리지 명령(전체) 실패 0.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/core/hold_buttons.py pc/service_bridge/service_bridge/web/static/test/hold_buttons_cases.json pc/service_bridge/service_bridge/core/admin_commands.py pc/service_bridge/test/test_hold_buttons.py pc/service_bridge/test/test_admin_commands.py pc/service_bridge/test/test_web.py "docs/설계/인터페이스_명세.md"
git commit -m "feat(bridge): 떨어진 보류의 관리 명령을 5-1 표로 접수 때 거절 (ORDER_STATE, C-01 ④)"
```

---

### Task 5: `Reinstate` 보내기 · 로봇 줄 `fault_reason`

**Files:**
- Modify: `pc/service_bridge/service_bridge/ros/convert.py:6-13` (import `Reinstate`), `:85-93` (`command_request`), `:110-116` (`robots`)
- Modify: `pc/service_bridge/service_bridge/ros/command_sender.py:221-223` (`item.basket` 넘김)
- Modify: `docs/설계/인터페이스_명세.md` 3.1 `robots` 줄
- Test: `pc/service_bridge/test/test_convert.py`, `pc/service_bridge/test/test_command_sender.py`

**Interfaces:**
- Consumes: Task 3 `SendItem.basket`, `COMMANDS["reinstate"].srv == "Reinstate"`.
- Produces: `command_request(srv: str, request_id: str, target: str, mark_missing: dict[str, int] | None = None, basket: str = "")` — `"Reinstate"`면 `Reinstate.Request(request_id=…, robot_id=target, basket=basket)`(`note`는 빈 값).
- Produces: `robots()` 줄에 `"fault_reason": r.fault_reason`. Task 6 웹이 `"BASKET_CHECK"`를 본다.

- [ ] **Step 1: 실패하는 시험 쓰기**
- `test_convert.py`: `test_command_request_reinstate_carries_basket` (`robot_id == "pode1"`, `basket == "NONE"`, `request_id == "R"`), `test_robots_carry_the_fault_reason` (`RobotStatus(robot_id="pode1", kind="POD", fault="NONE", fault_reason="BASKET_CHECK")` → 줄의 `fault_reason == "BASKET_CHECK"`).
- `test_command_sender.py`: `FakeFleet`에 `/fleet/reinstate`(`Reinstate`, 대상 `q.robot_id`) · `/fleet/force_ship` · `/fleet/requeue_trip`(`TripCommand`) 서버를 더하고 docstring 고침. `test_reinstate_carries_the_basket` — `_place(conn, seeded, "reinstate", "pode1")`에 `basket="EMPTY"`(`_place`에 `basket` 인자 추가) → 받은 요청 `basket == "EMPTY"`, `received[0][0] == "reinstate"`, DB `result == "ACCEPTED"`. `test_requeue_trip_goes_to_its_own_service` — `received[0][0] == "requeue_trip"`.

- [ ] **Step 2: 실패 확인** — 브리지 명령(두 파일). Expected: `ValueError: 모르는 명령 서비스: Reinstate`, `KeyError: 'fault_reason'`.

- [ ] **Step 3: 구현** — Interfaces대로. 명세 3.1 `robots` 줄 칸 목록에 `fault_reason`(`RobotStatus.fault_reason` 그대로. `BASKET_CHECK`면 관리자 화면이 "바구니 확인 대기"와 [다시 투입]을 보임, contract 1.8 `robot_status`).

- [ ] **Step 4: 통과 확인** — 브리지 명령(전체) 실패 0.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/ros/convert.py pc/service_bridge/service_bridge/ros/command_sender.py pc/service_bridge/test/test_convert.py pc/service_bridge/test/test_command_sender.py "docs/설계/인터페이스_명세.md"
git commit -m "feat(bridge): reinstate를 Reinstate(basket)로 보냄 · 웹 로봇 줄에 fault_reason (C-01 ④)"
```

---

### Task 6: 관리자 화면 — 보류 버튼 · 확인 창 · 바구니 확인 대기 · [다시 투입]

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/words.js:70-75` (`robotWord`), `:156` (`COMMAND_LABEL`), `:159-174` (`CONFIRM_TEXT`)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/state.js:81-87` (`applyCommandReply`), `:129-141` (`commandView`), `:155-158` (`button`), `:165-173` (`tripButtons`), `:252-267` (`sendPayload`)
- Modify: `pc/service_bridge/service_bridge/web/static/admin/app.js:411-418` (로봇 카드 머리 글: `kind === "POD"`면 `Pode ${id}`, 아니면 `팔 ${id}`)
- Test: `pc/service_bridge/service_bridge/web/static/test/admin.test.js`, `words.test.js`

**Interfaces:**
- Consumes: Task 1 칸(`held_from` · `revived`), Task 3 명령 · `basket`, Task 4 사례 파일, Task 5 `fault_reason`.
- Produces (state.js):
  - `export function holdButtons(t) -> string[] | null` — 운반 건 자료 하나(`status, hold_reason, held_from, revived, items`)로 Task 4와 같은 규칙. 주석에 "브리지 `core/hold_buttons.py`와 같음, 사례 파일 공유".
  - `tripButtons(s, card)`: `card.status === "HELD"`면 `holdButtons(s.trips[card.tripId])`가 목록이면 그 순서대로 버튼, null이면 지금처럼 `[button("force_partial")]`. 떨어진 보류의 `force_partial`은 창 종류 `detached_partial`(명령은 `force_partial`).
  - `button(kind)`: `detached_partial` → `{command: "force_partial", label: COMMAND_LABEL.force_partial, kind}`, `reinstate_empty` · `reinstate_none` → `{command: "reinstate", label: COMMAND_LABEL[kind], kind}`.
  - `commandView(s, key, "robot", status)`: 그 로봇 줄이 `kind === "POD"`이고 (`fault === "OUT_OF_SERVICE"` 또는 `fault_reason === "BASKET_CHECK"`)이면 `[button("reinstate_empty"), button("reinstate_none")]`.
  - `sendPayload`: `d.kind`가 `reinstate_empty`면 `body.basket = "EMPTY"`, `reinstate_none`이면 `"NONE"`.
  - `applyCommandReply`: 상태 409이고 `body.code === "ORDER_STATE"`면 `{phase: "rejected", reason: "ORDER_STATE", detail: "", retry: false}`(fleet 거절과 같은 글).
- Produces (words.js, 문구는 설계 5-1 "보고만 냅니다"에서 옴 — 사용자 검토 대상):
  - `robotWord`: `fault`가 없거나 `NONE`이고 `fault_reason === "BASKET_CHECK"`면 `{text: "바구니 확인 대기", tone: "bad"}`(고장이 있으면 지금처럼 "오류"가 먼저, 설계 4-3).
  - `COMMAND_LABEL`에 `force_ship: "강제 출고 처리"`, `requeue_trip: "접수됨으로 되돌림"`, `reinstate_empty: "다시 투입 · 빈 바구니"`, `reinstate_none: "다시 투입 · 바구니 없음"`.
  - `CONFIRM_TEXT`:
    - `force_ship`: lines `["fleet은 출고 기록만 남기고 Pode · 팔을 움직이지 않습니다.", "바구니를 직접 출고대로 옮긴 뒤 누르세요. 담은 수가 주문 수와 같으면 출고, 아니면 일부 출고로 끝납니다.", "되돌릴 수 없습니다."]`, check `"바구니를 출고대로 옮겼음을 확인했습니다"`.
    - `requeue_trip`: lines `["담은 상품이 없는 운반 건을 접수됨으로 되돌려 다시 배정합니다.", "원래 Pode는 바구니 확인 대기로 남습니다. 바구니를 확인한 뒤 [다시 투입]을 누르세요."]`, check `"바구니와 팔에 이 주문 상품이 없음을 확인했습니다"`.
    - `detached_partial`: lines `["담은 것만 일부 출고로 끝냅니다. fleet은 출고 기록만 남기고 Pode · 팔을 움직이지 않습니다.", "바구니를 직접 출고대로 옮긴 뒤 누르세요.", "되돌릴 수 없습니다."]`, check `"바구니를 출고대로 옮겼음을 확인했습니다"`.
    - `reinstate_empty`: lines `["Pode를 다시 배정에 씁니다.", "Pode에 빈 바구니가 올라가 있어야 합니다."]`, check `"Pode가 멈춰 있고 바구니가 비었음을 확인했습니다"`. `reinstate_none`: 둘째 줄 `"Pode에 바구니가 없어야 합니다."`, check `"Pode가 멈춰 있고 바구니가 없음을 확인했습니다"`.

- [ ] **Step 1: 실패하는 시험 쓰기**

`admin.test.js` (기존 `snap` · `trip` 도움 함수, `holdButtons`를 import에 더함):
- `admin: 보류 버튼은 사례 표와 같음` (async) — `fetch("./hold_buttons_cases.json")`의 각 사례로 `{status, hold_reason, held_from, revived, items: [{product_id: 1, qty_ordered: 4, qty_placed: placed, qty_missing: 0}]}`를 만들어 `eq(holdButtons(t), c.buttons)`.
- `admin: 떨어진 보류 카드 버튼` — `revived: true, held_from: "TRANSPORTING"` 건 → `tripButtons(...).map(b => b.command)` == `["force_ship"]`; `held_from: "FILLING"` placed 1 → `[{command: "force_partial", kind: "detached_partial"}]`의 kind; `revived: false, hold_reason: "ARM_FAULT"` → `["force_partial"]`, kind `"force_partial"`(지금 그대로).
- `admin: 바구니 확인 대기 Pode에 [다시 투입] 둘` — 로봇 `{robot_id: "pode1", kind: "POD", fault: "NONE", fault_reason: "BASKET_CHECK"}` → `commandView(s, "pode1", "robot", "IDLE").buttons.map(b => b.kind)` == `["reinstate_empty", "reinstate_none"]`; `fault: "OUT_OF_SERVICE"`도 같음; `fault_reason: ""`는 `show === false`; `arm_left`에 `fault_reason: "BASKET_CHECK"`는 버튼 없음.
- `admin: [다시 투입] 본문에 basket` — `sendPayload(s, {kind: "reinstate_none", target: "robot", key: "pode1"}, {}, 3).body` == `{account_id: 3, robot_id: "pode1", via: "button", basket: "NONE"}`.
- `admin: 접수 409 ORDER_STATE는 거절로 보임` — `startCommand` 뒤 `applyCommandReply(s, key, 409, {code: "ORDER_STATE"})` → `commandView(...).text === "거절: 상태가 맞지 않음(ORDER_STATE)"`, `commandRetry(s, key) === false`.
- `admin: 새 창 글` — `confirmOf("requeue_trip")` · `confirmOf("reinstate_empty")`의 `check`가 null이 아님.

`words.test.js`:
- `words: 바구니 확인 대기` — `robotWord({fsm_state: "IDLE", fault: "NONE", fault_reason: "BASKET_CHECK"})` == `{text: "바구니 확인 대기", tone: "bad"}`; `fault: "OUT_OF_SERVICE"`와 겹치면 `{text: "오류", tone: "bad"}`.
- `words: 새 명령 이름` — `COMMAND_LABEL.force_ship === "강제 출고 처리"`, `COMMAND_LABEL.requeue_trip === "접수됨으로 되돌림"`.

- [ ] **Step 2: 실패 확인** — 화면 명령. Expected: 새 시험 실패(`holdButtons` 없음으로 불러오기 오류면 그것도 실패로 봄).

- [ ] **Step 3: 구현** — Interfaces대로. `columns()` · 카드 글은 바꾸지 않는다(보류 사유 글은 지금 `holdText` 그대로).

- [ ] **Step 4: 통과 확인** — 화면 명령 `실패 0`.

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/web/static/common/words.js pc/service_bridge/service_bridge/web/static/admin/state.js pc/service_bridge/service_bridge/web/static/admin/app.js pc/service_bridge/service_bridge/web/static/test/admin.test.js pc/service_bridge/service_bridge/web/static/test/words.test.js
git commit -m "feat(web): 떨어진 보류 버튼(5-1 표) · 확인 창 · 바구니 확인 대기 Pode [다시 투입] (C-01 ④)"
```

---

### Task 7: 가짜 데이터 장면 — `held` 고침 · 새 `recovery`

**Files:**
- Modify: `pc/service_bridge/service_bridge/web/static/common/demo_scenes.js:150-197` (`heldAdmin` · `heldPost`), `:270-286` (`SCENES`), `robot()` 도움 함수(41행)에 `kind` · `fault_reason`(기본 `"POD"` · `""`)
- Modify: `pc/service_bridge/service_bridge/web/static/test/demo.test.js:162` (장면 이름 목록), `:207-228` (`held` 시험)
- Modify: `pc/service_bridge/README.md` 가짜 데이터 절(214행 근처) 장면 목록
- Test: `demo.test.js`

**Interfaces:**
- Consumes: Task 1 칸, Task 3 명령, Task 6 `holdButtons`.
- Produces: 장면 `recovery`(관리자만) — fleet 재시작 뒤 모습:
  - 운반 건: `revived` 보류 넷(`held_from` `TRANSPORTING` placed 2 · `FILLING` placed 0 · `FILLING` placed 1 · null(이력 없음) placed 0, 사유 `FLEET_RESTART`), 로봇에 묶인 보류 하나(`ARM_FAULT`, `revived: false`, `held_from: "FILLING"`), 재배정 대기(`FILLING_PAUSE`, 로봇 null) 하나.
  - 로봇: `pode1` `fault_reason: "BASKET_CHECK"`, `pode2` `fault: "OUT_OF_SERVICE"`, `pode3` 정상(모두 `kind: "POD"`).
  - `postCommand`: 5-1 표에 맞으면 202 뒤 1.5초 간격으로 `force_ship` → `SHIPPED`(placed = 주문 수) 또는 `PARTIAL`, `requeue_trip` → `RECEIVED`(로봇 null, `revived: false`, `held_from: null`), `force_partial` → `PARTIAL`, 맞지 않으면 409 `ORDER_STATE`(`detail.allowed`). `reinstate` → 202 뒤 `ACCEPTED`, 그 로봇 줄의 `fault` `NONE` · `fault_reason` ""로 `robots` 사건.
- `held` 장면의 `ROBOT_FAULT` 건은 `held_from: "FILLING"`, `revived: false`로 둔다. 이제 떨어진 보류라 버튼이 [강제 출고 처리] · [접수됨으로 되돌림]이 된다. 그 건에 온 `force_partial`은 지금의 "202 뒤 1초에 `command_result` REJECTED" 대신 브리지처럼 바로 409 `ORDER_STATE`로 답한다(`ARM_FAULT` 건의 흐름은 그대로). 기존 `held` 시험(207-228행)의 b 건 기대를 이에 맞춘다.

- [ ] **Step 1: 실패하는 시험 쓰기** (`demo.test.js`)
- 장면 이름 목록에 `"recovery"`를 더함(정렬된 목록).
- `demo: held의 ROBOT_FAULT 건은 떨어진 보류` — `holdButtons(그 건)` == `["force_ship", "requeue_trip"]`, `force_partial` 보내면 409 `ORDER_STATE`이고 `command_result`는 a 건 것뿐(기존 `held` 시험의 `cr.length` 기대를 고침).
- `demo: recovery 장면 버튼과 흐름` (async) — 첫 메시지의 `revived` 건마다 `holdButtons`가 목록이고 `ARM_FAULT` 건은 null; `TRANSPORTING` 건에 `force_ship` → 202, `clock.advance(1500)` 뒤 그 건 `trip_changed` 상태 `SHIPPED`; `FILLING` placed 0 건에 `force_partial` → 409 `ORDER_STATE`; `requeue_trip` → 뒤 `RECEIVED`, `robot_id` null; `reinstate` `pode1` → 202, `robots` 사건에서 `pode1`의 `fault_reason === ""`.

- [ ] **Step 2: 실패 확인** — 화면 명령. Expected: 새 시험 실패.

- [ ] **Step 3: 구현** — Interfaces대로. 장면 머리 주석 "가짜 데이터 장면 아홉 개"로. README 장면 목록에 `recovery`(fleet 재시작 뒤 떨어진 보류 버튼 · 바구니 확인 대기 Pode [다시 투입]).

- [ ] **Step 4: 통과 확인** — 화면 명령 `실패 0`. `/admin/?demo=recovery`를 브라우저로 열 수 있으면 버튼 · 창 글을 눈으로 한 번 본다(못 열면 생략하고 보고에 적음).

- [ ] **Step 5: 커밋**

커밋 전 점검: `bash /home/ane/dev_ws/roscamp-repo-2/.claude/hooks/precommit-review.sh --mark` (따로 한 명령)

```bash
git add pc/service_bridge/service_bridge/web/static/common/demo_scenes.js pc/service_bridge/service_bridge/web/static/test/demo.test.js pc/service_bridge/README.md
git commit -m "feat(web): 가짜 데이터 장면 recovery · held의 ROBOT_FAULT 건을 떨어진 보류로 (C-01 ④)"
```

---

## 끝난 뒤

- 전체 시험: 브리지 명령 · DB 명령 · 화면 명령 모두 실패 0. 브리지 통과 수가 시작 기준 589보다 늘었는지 본다.
- 설계 7장 PR 2 대조: 접수 거절 직전 상태별 · `revived`별(Task 4), `held_from` 사유만 바뀐 줄 · 이력 없음(Task 1), `revived` 옛 세대 · `(E, 0)` · 새 보고 뒤(Task 1 매개변수 시험 · Task 2), 새 명령 송신(Task 5), CHECK(Task 3), `test_web` · `demo_scenes`(Task 3 · 4 · 7).
- 끝에서 끝 장면(가짜 fleet 없이 진짜 브리지 · DB로 재시작 뒤 버튼으로 끝냄)은 PR 1 · PR 3 뒤에 본다. 이 PR만 먼저 병합되면 새 명령은 fleet이 아직 모르는 이름이라 거절(`NOT_IMPLEMENTED` 등)로 끝난다 — PR 설명에 적는다.
- PR 설명(사용자가 말할 때): 배포 순서(마이그레이션 둘 → 브리지), `trip_event_data` 하나로 트리거 · 스냅샷 · 접수가 같은 값을 봄, Hello가 사건을 더 남기는 까닭(Review Focus 2), 확인 창 문구는 검토 대상.

## 설계와 코드가 어긋나 정한 것 (빌더 판단)

1. `trip_changed` 자료는 DB 트리거(`fn_notify_change`)가 만든다(설계는 `snapshot.py`만 적음). 같은 식을 세 곳(트리거 · 스냅샷 · 접수)에 두지 않으려고 SQL 함수 `trip_event_data`로 모았다(설계 9장 "스냅샷 SQL로 구할지, 뷰로 둘지").
2. `revived`는 세대가 오를 때 건 줄이 안 바뀌어도 바뀐다. 열린 화면이 놓치지 않게 Hello가 옛 세대 보류에 `trip_changed`를 한 줄씩 남긴다(① 코드 `hello.py`를 고침, Task 2).
3. 보고 번호가 없는(`report_epoch IS NULL`) 보류와 세션 줄이 없는 경우는 `revived=false`. 운영에서는 생기지 않고, 기존 시험 고정물(번호 없는 HELD)의 동작을 지킨다.
4. 접수 거절은 HTTP 409 `ORDER_STATE`(줄을 쓰지 않음). 웹은 이를 fleet 거절과 같은 글로 보인다.
5. 브리지 검사는 떨어진 보류에만. 로봇에 묶인 보류 · 보류 아닌 건의 세 명령은 지금처럼 fleet이 판단(IR-60).
6. [다시 투입]의 바구니 상태(`EMPTY` · `NONE`)는 확인 창 안 고르기 대신 버튼 둘로 나눴다(지금 [담기 재개] · [보충 불가] 꼴, `app.js`에 새 입력 칸 없음). 대상은 `kind=POD`이고 `OUT_OF_SERVICE` 또는 `BASKET_CHECK`인 Pode.
7. 웹 로봇 줄에 `fault_reason`을 더했다(지금 브리지가 싣지 않아 `BASKET_CHECK`를 볼 수 없음).
8. 5-1 표의 브리지 · 웹 일치는 사례 파일 하나(`web/static/test/hold_buttons_cases.json`)를 두 시험이 읽어 지킨다.

## 사용자에게 물을 것 (2 · 3은 결정 12-10)

1. 확인 창 문구(Task 6의 `force_ship` · `requeue_trip` · `detached_partial` · `reinstate_*`)와 버튼 이름("강제 출고 처리" · "접수됨으로 되돌림" · "다시 투입 · 빈 바구니/바구니 없음")을 이대로 쓸지. 설계에 문구가 없어 5-1 "보고만 냅니다"에서 지었다.
2. (풀림, PR 1 계획과 맞춤) 담은 수 0인 `ROBOT_FAULT` 보류에도 [강제 출고 처리]를 보인다. 치움 · 격리 보류는 담은 수 + `uncertain` > 0일 때만 생기고, PR 1은 떨어진 보류의 `force_ship`을 그 합이 1 이상일 때만 받으므로(0이면 `ORDER_STATE`) 0개 끝 보고는 나가지 않는다.
3. (결정 12-10) Hello가 옛 세대 보류에 `trip_changed`를 더 남기는 것(빌더 판단 2)을 이 PR에서 한다(① 브리지 코드 수정).
