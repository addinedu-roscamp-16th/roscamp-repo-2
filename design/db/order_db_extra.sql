-- 주문 관리 DB: DBML로 표현하지 못하는 규칙
-- 적용 순서: order_db.sql → order_db_extra.sql
-- 원본 설계: docs/superpowers/specs/2026-11-18-order-db-design.md

-- == Task 2: CHECK · 부분 UNIQUE · 생성 칼럼 · updated_at ==

-- 값 목록 (설계 문서 4절 표의 값 그대로)
ALTER TABLE account ADD CONSTRAINT ck_account_role CHECK (role IN ('USER', 'ADMIN', 'DEV'));

ALTER TABLE product
  ADD CONSTRAINT ck_product_stock_qty CHECK (stock_qty >= 0),
  ADD CONSTRAINT ck_product_low_stock_threshold CHECK (low_stock_threshold >= 0),
  ADD CONSTRAINT ck_product_handling CHECK (handling IN ('PICK', 'STAND_LOAD'));

ALTER TABLE orders ADD CONSTRAINT ck_orders_status CHECK (status IN (
  'RECEIVED', 'ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'SHIPPED', 'PARTIAL', 'HELD', 'CANCELLED'));

ALTER TABLE order_item ADD CONSTRAINT ck_order_item_qty CHECK (qty_ordered > 0);

ALTER TABLE trip
  ADD CONSTRAINT ck_trip_status CHECK (status IN (
    'RECEIVED', 'ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'SHIPPED', 'PARTIAL', 'HELD', 'CANCELLED')),
  ADD CONSTRAINT ck_trip_seq CHECK (seq > 0),
  -- 보고 번호 (report_epoch, report_n)는 함께 채운다 (통신 규칙 #18)
  ADD CONSTRAINT ck_trip_report_no CHECK ((report_epoch IS NULL) = (report_n IS NULL));

ALTER TABLE bridge_session ADD CONSTRAINT ck_bridge_session_epoch CHECK (epoch > 0);

ALTER TABLE trip_dispatch ADD CONSTRAINT ck_trip_dispatch_attempts CHECK (attempts >= 0);

ALTER TABLE trip_item ADD CONSTRAINT ck_trip_item_qty CHECK (
  qty_ordered > 0 AND qty_placed >= 0 AND qty_missing >= 0 AND qty_placed + qty_missing <= qty_ordered);

ALTER TABLE status_history
  ADD CONSTRAINT ck_status_history_to_status CHECK (to_status IN (
    'RECEIVED', 'ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'SHIPPED', 'PARTIAL', 'HELD', 'CANCELLED')),
  ADD CONSTRAINT ck_status_history_from_status CHECK (from_status IN (
    'RECEIVED', 'ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'SHIPPED', 'PARTIAL', 'HELD', 'CANCELLED')),
  ADD CONSTRAINT ck_status_history_reason CHECK (reason IN (
    -- contract 사유 코드 표의 이름 (통신 규칙 #37): 인식 오류 RECOGNITION_ERROR, Pode 장애 ROBOT_FAULT, Phody 장애 ARM_FAULT
    'OUT_OF_STOCK', 'PICK_FAILED', 'RECOGNITION_ERROR', 'ROBOT_FAULT', 'ARM_FAULT', 'FLEET_RESTART', 'USER_CANCEL',
    'NOTHING_TO_FILL', 'STOCK_RECHECK', 'FORCED_SHIP', 'FORCED_PARTIAL', 'REASSIGN', 'RETURNED_TO_SHELF',
    'OPERATOR_ABORT', 'ESTOP')),
  ADD CONSTRAINT ck_status_history_actor CHECK (actor IN ('USER', 'ADMIN', 'SYSTEM'));

ALTER TABLE alert
  ADD CONSTRAINT ck_alert_level CHECK (level IN ('INFO', 'WARN', 'ERROR')),
  ADD CONSTRAINT ck_alert_status CHECK (status IN ('OPEN', 'RESOLVED'));

ALTER TABLE admin_action
  ADD CONSTRAINT ck_admin_action_action CHECK (action IN (
    -- 주문 조치
    'RESUME_FILL', 'MARK_MISSING', 'FORCE_SHIP', 'FORCE_PARTIAL', 'ABORT_TRIP', 'REQUEUE_TRIP', 'RETURN_TO_SHELF',
    -- 로봇 조치
    'CONFIRM_CLEAR', 'REINSTATE', 'FAULT_RESOLVED', 'RESUME_ARM', 'ARM_RECOVER', 'LOCK_RELEASE', 'LOCK_ENGAGE', 'MANUAL_SHIP',
    'RL_BASKET_READY',
    -- 서비스
    'SERVICE_PAUSE', 'SERVICE_RESUME', 'ESTOP', 'ESTOP_RELEASE', 'SETTING_CHANGE',
    -- 마감
    'CLOSE_START', 'CLOSE_COUNTING', 'CLOSE_CONFIRM', 'CLOSE_CANCEL', 'ALERT_RESOLVE',
    -- 시험 (시험 DB에만 생김)
    'MOCK_SCENARIO', 'MOCK_ORDER', 'FORCE_CONDITION', 'FORCE_STATE', 'FORCE_CLEAR', 'CHARGE_END')),
  ADD CONSTRAINT ck_admin_action_account CHECK (
    account_id IS NOT NULL
    OR (request_id IS NULL AND result = 'LOCAL'
        AND ((action = 'ESTOP' AND payload ? 'stamp')
          OR (action = 'SERVICE_PAUSE' AND payload->>'via' = 'estop'))) IS TRUE),
  ADD CONSTRAINT ck_admin_action_result CHECK (result IN ('SENT', 'ACCEPTED', 'REJECTED', 'LOCAL')),
  -- ReportCommand 최종 결과 (통신 규칙 #25 ⑥): UNCONFIRMED = ROBOT_TIMEOUT(결과 모름), 30초가 지나면 TIMEOUT
  ADD CONSTRAINT ck_admin_action_final_result CHECK (final_result IN ('ACCEPTED', 'REJECTED', 'UNCONFIRMED', 'TIMEOUT'));

ALTER TABLE stock_close
  ADD CONSTRAINT ck_stock_close_status CHECK (status IN ('IN_PROGRESS', 'CONFIRMED', 'CANCELLED')),
  ADD CONSTRAINT ck_stock_close_kind CHECK (close_kind IN ('MANUAL', 'TEST_ENTRY', 'OPS_RESUME')),
  ADD CONSTRAINT ck_stock_close_finished CHECK ((status = 'IN_PROGRESS') = (finished_at IS NULL)),
  ADD CONSTRAINT ck_stock_close_starter CHECK ((close_kind = 'OPS_RESUME') = (started_by IS NULL)),
  ADD CONSTRAINT ck_stock_close_ops_resume_no_cancel CHECK (close_kind <> 'OPS_RESUME' OR status <> 'CANCELLED');

ALTER TABLE stock_count
  ADD CONSTRAINT ck_stock_count_qty CHECK (counted_qty >= 0 AND book_qty >= 0 AND in_transit_qty >= 0),
  ADD CONSTRAINT ck_stock_count_reason CHECK (reason IN (
    'COUNT_DIFF', 'RECOGNITION_ERROR', 'DAMAGE_FOUND', 'LOST', 'INPUT_ERROR', 'TEST_RUN', 'OTHER')),
  ADD CONSTRAINT ck_stock_count_other_note CHECK (reason IS DISTINCT FROM 'OTHER' OR note IS NOT NULL);

ALTER TABLE app_setting
  ADD CONSTRAINT ck_app_setting_key CHECK (key IN ('max_order_items', 'basket_capacity')),
  ADD CONSTRAINT ck_app_setting_value CHECK (value > 0);

-- 작업 모드 현재 값 (설계 문서 4.17): 한 줄만, RUN · PAUSE만 (STOP 없음)
ALTER TABLE run_state
  ADD CONSTRAINT ck_run_state_one CHECK (id = 1),
  ADD CONSTRAINT ck_run_state_mode CHECK (run_mode IN ('RUN', 'PAUSE'));

-- 재고 원장 (설계 문서 4.3)
ALTER TABLE stock_ledger
  ADD CONSTRAINT ck_stock_ledger_entry_type CHECK (entry_type IN ('INBOUND', 'OUTBOUND', 'SHIP', 'CLOSE_ADJUST', 'SPOT_ADJUST')),
  ADD CONSTRAINT ck_stock_ledger_change_qty CHECK (change_qty <> 0),
  ADD CONSTRAINT ck_stock_ledger_qty_after CHECK (qty_after >= 0),
  ADD CONSTRAINT ck_stock_ledger_inbound CHECK (
    entry_type <> 'INBOUND' OR (change_qty > 0 AND reason IN ('REGULAR', 'ADDITIONAL', 'INPUT_ERROR', 'OTHER'))),
  ADD CONSTRAINT ck_stock_ledger_outbound CHECK (
    entry_type <> 'OUTBOUND' OR (change_qty < 0 AND reason IN ('DAMAGED', 'EXPIRED', 'LOST', 'INPUT_ERROR', 'OTHER'))),
  ADD CONSTRAINT ck_stock_ledger_reason_only_in_out CHECK (entry_type IN ('INBOUND', 'OUTBOUND') OR reason IS NULL),
  ADD CONSTRAINT ck_stock_ledger_ship CHECK (
    (entry_type = 'SHIP') = (trip_id IS NOT NULL) AND (entry_type <> 'SHIP' OR change_qty < 0)),
  ADD CONSTRAINT ck_stock_ledger_adjust_count CHECK ((entry_type IN ('CLOSE_ADJUST', 'SPOT_ADJUST')) = (count_id IS NOT NULL)),
  ADD CONSTRAINT ck_stock_ledger_input_error CHECK ((reason IS NOT DISTINCT FROM 'INPUT_ERROR') = (corrects_ledger_id IS NOT NULL)),
  ADD CONSTRAINT ck_stock_ledger_other_note CHECK (reason IS DISTINCT FROM 'OTHER' OR note IS NOT NULL);

-- 부분 UNIQUE
CREATE UNIQUE INDEX ux_stock_close_one_open ON stock_close ((true)) WHERE status = 'IN_PROGRESS';
CREATE UNIQUE INDEX ux_alert_low_stock_open ON alert (code, product_id) WHERE status = 'OPEN' AND code = 'LOW_STOCK';

-- 출고 재고 빼기는 (운반 건, 상품)마다 한 줄 (E9). 같은 끝 보고가 다시 와도 두 번 빼지 않게 DB가 막음
CREATE UNIQUE INDEX ux_stock_ledger_ship ON stock_ledger (trip_id, product_id) WHERE entry_type = 'SHIP';

-- 넘기는 중인 운반 건 (central 확정 답 전). 넘기기 루프가 접수 순서대로 고른다 (접수 API 설계 8.1).
CREATE UNIQUE INDEX ux_trip_dispatch_pending ON trip_dispatch (trip_id) WHERE central_acked_at IS NULL;
-- 넘기기 멈춤 알림은 운반 건마다 열린 것 하나 (접수 API 설계 6.5)
CREATE UNIQUE INDEX ux_alert_dispatch_stalled_open ON alert (code, trip_id) WHERE status = 'OPEN' AND code = 'DISPATCH_STALLED';

-- 생성 칼럼 (DBML에는 노트로만)
ALTER TABLE stock_count
  DROP COLUMN diff_qty,
  ADD COLUMN diff_qty integer GENERATED ALWAYS AS (counted_qty - (book_qty - in_transit_qty)) STORED;

-- updated_at: INSERT 때 기본값, UPDATE 때 트리거
ALTER TABLE product ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE orders ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE trip ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE stock_count ALTER COLUMN updated_at SET DEFAULT now();
ALTER TABLE app_setting ALTER COLUMN updated_at SET DEFAULT now();

CREATE FUNCTION fn_set_updated_at() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.updated_at := clock_timestamp();
  RETURN NEW;
END $$;

CREATE TRIGGER tg_product_updated_at BEFORE UPDATE ON product FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER tg_orders_updated_at BEFORE UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER tg_trip_updated_at BEFORE UPDATE ON trip FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER tg_stock_count_updated_at BEFORE UPDATE ON stock_count FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER tg_app_setting_updated_at BEFORE UPDATE ON app_setting FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();
CREATE TRIGGER tg_run_state_updated_at BEFORE UPDATE ON run_state FOR EACH ROW EXECUTE FUNCTION fn_set_updated_at();

-- == Task 3: v_in_flight ==

-- RL 운반 건 (주문 DB v1.5): RL 상품(STAND_LOAD)이 든 운반 건. 일반 운반 건 뒤에 상품 하나짜리로 만든다.
CREATE OR REPLACE VIEW v_rl_trip AS
SELECT DISTINCT ti.trip_id FROM trip_item ti JOIN product p USING (product_id)
WHERE p.handling = 'STAND_LOAD';

-- 진행 중 운반 건 (설계 문서 4.12): 결품 사전 확인 · 실사 여는 조건 · 수시 조정 막기가 같이 쓴다.
-- 시작됨 = 접수됨 · 취소됨이 아닌 운반 건이 같은 주문에 있음 (시작된 나뉜 주문의 남은 운반 건 포함)
-- v1.5: 접수됨 RL 운반 건은 넣지 않는다(상자는 아직 작업대에 있음. 넣으면 바구니 준비를 기다리는 동안 수시 조정이 막힘).
CREATE OR REPLACE VIEW v_in_flight AS
SELECT t.trip_id, t.order_id, t.status, t.robot_id, t.placed_at
FROM trip t
WHERE t.status IN ('ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'HELD')
   OR (t.status = 'RECEIVED' AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip) AND EXISTS (
        SELECT 1 FROM trip s
        WHERE s.order_id = t.order_id AND s.trip_id <> t.trip_id
          AND s.status NOT IN ('RECEIVED', 'CANCELLED')));

-- 마감 · 모드 전환을 막는 운반 건 (마감 설계 C-2 (가) · 9-1, 6회차 C-15): 묶여서 진행 · 보류 중인 건만.
-- v_in_flight와 달리 시작된 나뉜 주문의 남은 접수 건(RECEIVED)은 넣지 않는다. 정지(PAUSE) 중에는 fleet이
-- 그 건을 묶지 않으므로, 넣으면 기다림이 끝나지 않는다(G-2). 칼럼은 v_in_flight와 같게 둔다.
-- 재배정 대기(로봇 없는 FILLING_PAUSE)도 여기에 남는다. 모드 전환은 빼고(U-12) 마감은 미정이라 부르는 쪽이 가린다.
-- 2026-12-16(7회차 C-13): fn_close_guard도 이 뷰를 쓴다. 재배정 대기는 v_reassign_wait로 뺀다.
CREATE VIEW v_close_blocking AS
SELECT t.trip_id, t.order_id, t.status, t.robot_id, t.placed_at
FROM trip t
WHERE t.status IN ('ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'HELD');

-- 재배정 대기 (7회차 C-13, 설계 2절): 로봇 없는 FILLING_PAUSE이고 담은 수가 0인 운반 건.
-- 아무것도 담지 않았고 맡은 로봇도 없어 마감을 막을 까닭이 없다. 트리거 · 브리지 blocking.py · 409 · 화면이 이 뷰 한 곳을 읽는다.
CREATE VIEW v_reassign_wait AS
SELECT t.trip_id
FROM trip t
WHERE t.status = 'FILLING_PAUSE' AND t.robot_id IS NULL
  AND COALESCE((SELECT sum(ti.qty_placed) FROM trip_item ti WHERE ti.trip_id = t.trip_id), 0) = 0;

-- 아직 넘길 수 없는 RL 운반 건 (v1.5): RL 운반 건이고, 같은 주문의 일반 운반 건 중 끝나지 않은 것이 있음.
-- 끝난 상태 = SHIPPED · PARTIAL · CANCELLED. RL 상품만 든 주문의 RL 건은 해당 없음(바로 넘김).
CREATE OR REPLACE VIEW v_rl_trip_held AS
SELECT t.trip_id FROM trip t JOIN v_rl_trip r USING (trip_id)
WHERE EXISTS (SELECT 1 FROM trip g WHERE g.order_id = t.order_id
              AND g.trip_id NOT IN (SELECT trip_id FROM v_rl_trip)
              AND g.status NOT IN ('SHIPPED', 'PARTIAL', 'CANCELLED'));

-- "RL 상품 준비 중" 주문 (v1.5): 끝난 주문이 아니고, 끝나지 않은 RL 운반 건이 있고, 끝나지 않은 일반 운반 건이 없음.
-- general_placed = 일반 운반 건에서 하나라도 출고됨(qty_placed 합 > 0). 고객 받는 곳 안내 글을 가른다.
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

-- 7001 배타 잠금 확인 (7회차 C-4 ②): 앱이 트랜잭션 첫 문장에서 pg_advisory_xact_lock(7001)을 잡고,
-- 트리거는 지금 연결이 그 배타 잠금을 쥐었는지만 본다. 잡지 않은 채로 오면 거절.
CREATE FUNCTION fn_assert_lock_7001(p_what text) RETURNS void LANGUAGE plpgsql AS $$
BEGIN
  IF NOT EXISTS (
       SELECT 1 FROM pg_locks
       WHERE locktype = 'advisory' AND pid = pg_backend_pid() AND mode = 'ExclusiveLock'
         AND granted AND classid = 0 AND objid = 7001 AND objsubid = 1) THEN
    RAISE EXCEPTION '%은 배타 잠금을 먼저 잡아야 함', p_what USING ERRCODE = 'check_violation';
  END IF;
END $$;

-- == Task 4: 재고 원장 트리거 ==

-- 재고는 원장 한 길로만 바뀐다 (설계 문서 5절 "재고 기록", OMS-08).
-- 잠금 키 7001: 원장 기록은 공유 잠금, 마감 시작 · 확정은 배타 잠금.

-- 같은 실사 행으로 두 번 조정하지 않는다.
CREATE UNIQUE INDEX ux_stock_ledger_count ON stock_ledger (count_id) WHERE count_id IS NOT NULL;

CREATE FUNCTION fn_ledger_before_insert() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  open_close stock_close%ROWTYPE;
  cnt stock_count%ROWTYPE;
  cnt_close_status text;
  orig stock_ledger%ROWTYPE;
  last_confirmed timestamptz;
BEGIN
  PERFORM pg_advisory_xact_lock_shared(7001);

  -- 마감 중 막기: 반출 · 수시 조정은 마감 시작부터, 입고는 실사를 연 뒤부터
  SELECT * INTO open_close FROM stock_close WHERE status = 'IN_PROGRESS';
  IF FOUND THEN
    IF NEW.entry_type = 'OUTBOUND' THEN
      RAISE EXCEPTION '마감 중에는 반출할 수 없음' USING ERRCODE = 'check_violation';
    ELSIF NEW.entry_type = 'SPOT_ADJUST' THEN
      RAISE EXCEPTION '마감 중에는 수시 조정할 수 없음' USING ERRCODE = 'check_violation';
    ELSIF NEW.entry_type = 'INBOUND' AND open_close.counting_started_at IS NOT NULL THEN
      RAISE EXCEPTION '실사를 연 뒤에는 입고할 수 없음' USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  -- 수시 조정: 그 상품을 담는 진행 중 운반 건의 담은 수를 모르면 막음 (D-4 가)
  IF NEW.entry_type = 'SPOT_ADJUST' AND EXISTS (
       SELECT 1 FROM v_in_flight f JOIN trip_item ti ON ti.trip_id = f.trip_id
       WHERE ti.product_id = NEW.product_id AND f.placed_at IS NULL) THEN
    RAISE EXCEPTION '담은 수를 모르는 운반 건이 있어 수시 조정할 수 없음' USING ERRCODE = 'check_violation';
  END IF;

  -- 마감 조정은 확정 트랜잭션 안에서만: 배타 잠금을 먼저 잡아야 한다 (설계 문서 5절 "마감" 4).
  -- 잠금이 앞서야 조정과 확정 사이에 다른 원장 기록(늦은 출고 등)이 끼지 못하고, 교착도 생기지 않는다.
  IF NEW.entry_type = 'CLOSE_ADJUST' THEN
    PERFORM fn_assert_lock_7001('마감 확정');
  END IF;

  -- 조정: 실사 행과 맞는지
  IF NEW.entry_type IN ('CLOSE_ADJUST', 'SPOT_ADJUST') THEN
    SELECT * INTO cnt FROM stock_count WHERE count_id = NEW.count_id;
    IF cnt.product_id <> NEW.product_id
       OR (NEW.entry_type = 'CLOSE_ADJUST') <> (cnt.close_id IS NOT NULL) THEN
      RAISE EXCEPTION '실사 행과 맞지 않음' USING ERRCODE = 'check_violation';
    END IF;
    IF cnt.close_id IS NOT NULL THEN
      SELECT status INTO cnt_close_status FROM stock_close WHERE close_id = cnt.close_id;
      IF cnt_close_status = 'CANCELLED' THEN
        RAISE EXCEPTION '취소된 마감의 실사로 조정할 수 없음' USING ERRCODE = 'check_violation';
      ELSIF cnt_close_status = 'CONFIRMED' THEN
        RAISE EXCEPTION '확정된 마감의 실사로 다시 조정할 수 없음' USING ERRCODE = 'check_violation';
      END IF;
    END IF;
    IF cnt.diff_qty IS DISTINCT FROM NEW.change_qty THEN
      RAISE EXCEPTION '실사 차이와 맞지 않음' USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  -- 입력 오류 바로잡기: 원래 종류의 반대 기록 (D-1 가)
  IF NEW.reason = 'INPUT_ERROR' THEN
    SELECT * INTO orig FROM stock_ledger WHERE ledger_id = NEW.corrects_ledger_id;
    IF orig.product_id <> NEW.product_id
       OR orig.entry_type NOT IN ('INBOUND', 'OUTBOUND')
       OR orig.entry_type = NEW.entry_type
       OR orig.change_qty <> -NEW.change_qty THEN
      RAISE EXCEPTION '바로잡을 기록과 맞지 않음' USING ERRCODE = 'check_violation';
    END IF;
    SELECT max(finished_at) INTO last_confirmed FROM stock_close WHERE status = 'CONFIRMED';
    IF last_confirmed IS NOT NULL AND orig.created_at < last_confirmed THEN
      RAISE EXCEPTION '마감 이전 기록은 고칠 수 없음' USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  -- 재고 반영
  PERFORM set_config('ifp.via_ledger', 'on', true);
  UPDATE product SET stock_qty = stock_qty + NEW.change_qty
   WHERE product_id = NEW.product_id
   RETURNING stock_qty INTO NEW.qty_after;
  PERFORM set_config('ifp.via_ledger', 'off', true);
  RETURN NEW;
END $$;

CREATE TRIGGER tg_stock_ledger_apply BEFORE INSERT ON stock_ledger
  FOR EACH ROW EXECUTE FUNCTION fn_ledger_before_insert();

CREATE FUNCTION fn_ledger_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  RAISE EXCEPTION '원장 기록은 고치거나 지울 수 없음 (반대 기록으로 바로잡음)' USING ERRCODE = 'check_violation';
END $$;

CREATE TRIGGER tg_stock_ledger_immutable BEFORE UPDATE OR DELETE ON stock_ledger
  FOR EACH ROW EXECUTE FUNCTION fn_ledger_immutable();

CREATE FUNCTION fn_product_stock_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.stock_qty <> 0 THEN
      RAISE EXCEPTION '재고는 원장으로만 바꿈' USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.stock_qty IS DISTINCT FROM OLD.stock_qty
        AND current_setting('ifp.via_ledger', true) IS DISTINCT FROM 'on' THEN
    RAISE EXCEPTION '재고는 원장으로만 바꿈' USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER tg_product_stock_guard BEFORE INSERT OR UPDATE OF stock_qty ON product
  FOR EACH ROW EXECUTE FUNCTION fn_product_stock_guard();

-- == Task 5: 마감 검사 · 대기 주문 재확인 ==

-- 마감 (설계 문서 5절 "마감"): 시작 · 실사 열기 · 확정 · 취소는 앱이 먼저 잡은 7001 배타 잠금을 쥐고 있어야 하고
-- (C-4 ②, 트리거는 보유만 확인), 실사는 보류 반영 + 막는 운반 건 0일 때만 열고,
-- 확정은 모든 상품 실사 · 차이 사유 · 막는 운반 건 0을 검사한다. 막는 운반 건 = v_close_blocking에서 재배정 대기를 뺀 것.
-- hold_acked_at · release_acked_at만 바꾸는 갱신은 잠금 대상이 아니다(1초 ticker가 쓴다).
CREATE FUNCTION fn_close_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.status <> 'IN_PROGRESS' THEN
      RAISE EXCEPTION '마감은 진행 중으로만 시작함' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM fn_assert_lock_7001('마감 시작');
    RETURN NEW;
  END IF;

  -- 끝난 마감은 central 재개 반영 시각(release_acked_at)만 적을 수 있다.
  IF OLD.status <> 'IN_PROGRESS' AND
     (NEW.status, NEW.started_at, NEW.started_by, NEW.close_kind, NEW.hold_acked_at, NEW.counting_started_at,
      NEW.finished_at, NEW.finished_by, NEW.note)
     IS DISTINCT FROM
     (OLD.status, OLD.started_at, OLD.started_by, OLD.close_kind, OLD.hold_acked_at, OLD.counting_started_at,
      OLD.finished_at, OLD.finished_by, OLD.note) THEN
    RAISE EXCEPTION '끝난 마감은 바꿀 수 없음' USING ERRCODE = 'check_violation';
  END IF;

  IF OLD.counting_started_at IS NULL AND NEW.counting_started_at IS NOT NULL THEN
    IF NEW.hold_acked_at IS NULL THEN
      RAISE EXCEPTION '배정 보류 반영 전' USING ERRCODE = 'check_violation';
    END IF;
    PERFORM fn_assert_lock_7001('실사 열기 전환');
    IF EXISTS (SELECT 1 FROM v_close_blocking b WHERE b.trip_id NOT IN (SELECT trip_id FROM v_reassign_wait)) THEN
      RAISE EXCEPTION '진행 중 운반 건이 남음' USING ERRCODE = 'check_violation';
    END IF;
  END IF;

  IF NEW.status = 'CANCELLED' AND OLD.status <> 'CANCELLED' THEN
    PERFORM fn_assert_lock_7001('마감 취소 전환');
  END IF;

  IF NEW.status = 'CONFIRMED' AND OLD.status <> 'CONFIRMED' THEN
    PERFORM fn_assert_lock_7001('마감 확정');
    IF NEW.counting_started_at IS NULL THEN
      RAISE EXCEPTION '실사를 열지 않은 마감' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM v_close_blocking b WHERE b.trip_id NOT IN (SELECT trip_id FROM v_reassign_wait)) THEN
      RAISE EXCEPTION '진행 중 운반 건이 남음' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (
         SELECT 1 FROM product p
         LEFT JOIN stock_count c ON c.close_id = NEW.close_id AND c.product_id = p.product_id
         WHERE c.count_id IS NULL OR c.counted_qty IS NULL) THEN
      RAISE EXCEPTION '실사하지 않은 상품이 있음' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM stock_count WHERE close_id = NEW.close_id AND book_qty IS NULL) THEN
      RAISE EXCEPTION '장부 수량이 없는 행이 있음' USING ERRCODE = 'check_violation';
    END IF;
    IF EXISTS (SELECT 1 FROM stock_count WHERE close_id = NEW.close_id AND diff_qty <> 0 AND reason IS NULL) THEN
      RAISE EXCEPTION '사유 없는 차이가 있음' USING ERRCODE = 'check_violation';
    END IF;
    -- 조정을 모두 넣었고, 그 뒤 재고가 바뀌지 않았는지: 확정 순간의 재고 = 센 수량
    IF EXISTS (SELECT 1 FROM stock_count c JOIN product p ON p.product_id = c.product_id
               WHERE c.close_id = NEW.close_id AND p.stock_qty <> c.counted_qty) THEN
      RAISE EXCEPTION '재고가 실사 수량과 맞지 않음' USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER tg_stock_close_guard BEFORE INSERT OR UPDATE ON stock_close
  FOR EACH ROW EXECUTE FUNCTION fn_close_guard();

-- 실사 행: 마감 행은 실사를 연 진행 중 마감에만, "시험 영향"은 운영 재개 마감에서만.
-- 마감 행은 진행 중 바구니 수(in_transit_qty)를 0으로 두고, 고칠 때 앱이 준 book_qty는 무시한다(찍기는 tg_stock_count_stamp).
CREATE FUNCTION fn_count_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  c stock_close%ROWTYPE;
BEGIN
  IF NEW.close_id IS NULL THEN
    IF NEW.reason = 'TEST_RUN' THEN
      RAISE EXCEPTION '시험 영향은 운영 재개 마감에서만' USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
  END IF;
  SELECT * INTO c FROM stock_close WHERE close_id = NEW.close_id;
  IF c.status <> 'IN_PROGRESS' OR c.counting_started_at IS NULL THEN
    RAISE EXCEPTION '실사를 열지 않은 마감' USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.reason = 'TEST_RUN' AND c.close_kind <> 'OPS_RESUME' THEN
    RAISE EXCEPTION '시험 영향은 운영 재개 마감에서만' USING ERRCODE = 'check_violation';
  END IF;
  NEW.in_transit_qty := 0;
  IF TG_OP = 'UPDATE' THEN
    NEW.book_qty := OLD.book_qty;
  END IF;
  RETURN NEW;
END $$;

CREATE TRIGGER tg_stock_count_guard BEFORE INSERT OR UPDATE ON stock_count
  FOR EACH ROW EXECUTE FUNCTION fn_count_guard();

-- 장부 수량 찍기 (7회차 C-4 ①): 마감 실사는 저장할 때(실사 수량을 쓸 때마다) 그 순간의 product.stock_qty를 찍는다.
-- 같은 수량으로 다시 저장해도 다시 찍는다(UPDATE OF counted_qty). 이름순으로 tg_stock_count_guard 뒤에 돌아 유지를 덮는다.
CREATE FUNCTION fn_count_stamp() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  NEW.book_qty := (SELECT stock_qty FROM product WHERE product_id = NEW.product_id);
  RETURN NEW;
END $$;

CREATE TRIGGER tg_stock_count_stamp BEFORE INSERT OR UPDATE OF counted_qty ON stock_count
  FOR EACH ROW WHEN (NEW.close_id IS NOT NULL) EXECUTE FUNCTION fn_count_stamp();

-- 대기 주문 재확인 (D-2 가): 시작하지 않은 주문을 접수 순으로 쌓아 비교, 넘는 주문은 주문 전체 거절하고 건너뜀.
-- v1.5: 일반 운반 건이 모두 끝나고 접수됨 RL 운반 건만 남은 주문도 본다. 그 주문은 접수됨 운반 건 품목(trip_item) 합으로 비교한다.
--   (모두 접수됨인 주문에서는 order_item과 같은 값이다.)
-- 읽기만 한다. 거절(취소됨 + STOCK_RECHECK)은 웹 서비스가 같은 트랜잭션에서 쓴다.
CREATE OR REPLACE FUNCTION fn_recheck_rejects() RETURNS TABLE (order_id text) LANGUAGE plpgsql AS $$
DECLARE
  o record;
  short boolean;
BEGIN
  CREATE TEMP TABLE IF NOT EXISTS _recheck_left (product_id bigint PRIMARY KEY, left_qty integer) ON COMMIT DROP;
  DELETE FROM _recheck_left;
  INSERT INTO _recheck_left SELECT p.product_id, p.stock_qty FROM product p;

  FOR o IN
    SELECT od.order_id FROM orders od
    WHERE EXISTS (SELECT 1 FROM trip t WHERE t.order_id = od.order_id AND t.status = 'RECEIVED')
      AND NOT EXISTS (SELECT 1 FROM trip t WHERE t.order_id = od.order_id
                      AND t.status NOT IN ('RECEIVED', 'SHIPPED', 'PARTIAL', 'CANCELLED'))
      AND (NOT EXISTS (SELECT 1 FROM trip t WHERE t.order_id = od.order_id AND t.status = 'RECEIVED'
                       AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip))
           OR NOT EXISTS (SELECT 1 FROM trip t WHERE t.order_id = od.order_id AND t.status <> 'RECEIVED'))
    ORDER BY od.created_at, od.order_id
  LOOP
    SELECT EXISTS (
      SELECT 1 FROM (SELECT ti.product_id, sum(ti.qty_ordered) AS q FROM trip t JOIN trip_item ti USING (trip_id)
                     WHERE t.order_id = o.order_id AND t.status = 'RECEIVED' GROUP BY ti.product_id) x
      JOIN _recheck_left l ON l.product_id = x.product_id
      WHERE x.q > l.left_qty) INTO short;
    IF short THEN
      order_id := o.order_id;
      RETURN NEXT;
    ELSE
      UPDATE _recheck_left l SET left_qty = l.left_qty - x.q
        FROM (SELECT ti.product_id, sum(ti.qty_ordered) AS q FROM trip t JOIN trip_item ti USING (trip_id)
              WHERE t.order_id = o.order_id AND t.status = 'RECEIVED' GROUP BY ti.product_id) x
        WHERE x.product_id = l.product_id;
    END IF;
  END LOOP;
  DROP TABLE _recheck_left;
END $$;

-- == Task 6: NOTIFY · 처음 설정 값 ==

-- 화면 전달 (OMS-05, 통신 규칙 #32 · #37): 사건은 ws_event에 넣고 같은 트랜잭션에서 NOTIFY한다.
-- 채널 ifp_events. ws_event 한 줄마다 {"seq": 순번, "t": type, "id": order_changed면 order_id, trip_changed면 trip_id,
-- alert_raised · alert_resolved면 alert_id, 그 밖엔 data의 id, "status": data의 status}.
-- 웹 서비스가 직접 넣는 사건(관리 명령 결과 등)도 같은 INSERT 트리거로 알린다.
CREATE FUNCTION fn_ws_event_notify() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  PERFORM pg_notify('ifp_events', jsonb_strip_nulls(jsonb_build_object(
    'seq', NEW.seq,
    't', NEW.type,
    'id', CASE NEW.type
      WHEN 'order_changed' THEN NEW.data ->> 'order_id'
      WHEN 'trip_changed' THEN NEW.data ->> 'trip_id'
      WHEN 'alert_raised' THEN NEW.data ->> 'alert_id'
      WHEN 'alert_resolved' THEN NEW.data ->> 'alert_id'
      ELSE NEW.data ->> 'id' END,
    'status', NEW.data ->> 'status'))::text);
  RETURN NULL;
END $$;

CREATE TRIGGER tg_ws_event_notify AFTER INSERT ON ws_event
  FOR EACH ROW EXECUTE FUNCTION fn_ws_event_notify();

-- 운반 건 한 줄의 화면 자료(trip_changed 사건 data · 관리자 스냅샷 trips 줄이 같은 모양). 트리거 · 스냅샷 · 관리 명령 접수가 함께 쓴다(C-01 ④).
-- 없는 건이면 NULL. held_from = 지금 HELD일 때 보류에 들어가기 전 상태(status_history에서 to_status = 'HELD'이고
-- from_status가 HELD가 아닌 마지막 줄, 사유만 바뀐 HELD -> HELD 줄은 건너뜀, 없으면 NULL).
-- revived = 재시작으로 되살아난 보류: HELD이고 보고 번호가 있고 (report_epoch < fleet 세션 epoch 또는 report_n = 0). 세션 줄이 없으면 false.
-- 세션 줄 node 값은 pc/service_bridge core/hello.py의 NODE와 같다. contract에 없는 웹 칸이다.
CREATE FUNCTION trip_event_data(p_trip_id text) RETURNS jsonb LANGUAGE sql STABLE AS $$
  SELECT jsonb_build_object('trip_id', t.trip_id, 'order_id', t.order_id, 'status', t.status, 'robot_id', t.robot_id,
           'items', COALESCE((SELECT jsonb_agg(jsonb_build_object(
              'product_id', ti.product_id, 'qty_ordered', ti.qty_ordered,
              'qty_placed', ti.qty_placed, 'qty_missing', ti.qty_missing) ORDER BY ti.product_id)
            FROM trip_item ti WHERE ti.trip_id = t.trip_id), '[]'::jsonb),
           'hold_reason', CASE WHEN t.status = 'HELD' THEN
             (SELECT h.reason FROM status_history h WHERE h.trip_id = t.trip_id ORDER BY h.history_id DESC LIMIT 1) END,
           'pause_reason', CASE WHEN t.status = 'FILLING_PAUSE' THEN
             (SELECT h.reason FROM status_history h WHERE h.trip_id = t.trip_id ORDER BY h.history_id DESC LIMIT 1) END,
           'held_from', CASE WHEN t.status = 'HELD' THEN
             (SELECT h.from_status FROM status_history h WHERE h.trip_id = t.trip_id AND h.to_status = 'HELD'
                AND h.from_status IS DISTINCT FROM 'HELD' ORDER BY h.history_id DESC LIMIT 1) END,
           'revived', t.status = 'HELD' AND t.report_epoch IS NOT NULL AND COALESCE(
             (SELECT t.report_epoch < s.epoch OR t.report_n = 0 FROM bridge_session s WHERE s.node = 'fleet'), false))
  FROM trip t WHERE t.trip_id = p_trip_id
$$;

-- 주문 · 운반 건은 새로 생기거나 상태가 바뀔 때 ws_event 한 줄(사건), 알림은 새로 생기면 alert_raised,
-- 상태가 RESOLVED로 바뀌면 alert_resolved(다른 갱신은 사건 없음, 화면 알림 목록 · 설계 4.10), 마감은 바뀔 때마다 NOTIFY만(상태, 순번 없음).
-- 주문 · 운반 건 · 알림 트리거는 커밋 때 돈다(DEFERRED). 그 트랜잭션의 마지막 값을 싣도록 표를 다시 읽어 data를 만든다.
-- 상태가 바뀌었는지는 그 문장의 OLD · NEW로 비교한다. 같은 줄은 한 트랜잭션에서 한 번만 바뀐다고 보고 중복 제거는 없다
-- (접수 API 설계 8.2). 트리거 인자 = 키 칼럼 이름.
CREATE FUNCTION fn_notify_change() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  ev_type text;
  ev_data jsonb;
BEGIN
  IF TG_TABLE_NAME = 'stock_close' THEN
    PERFORM pg_notify('ifp_events', json_build_object(
      't', TG_TABLE_NAME,
      'id', to_jsonb(NEW) ->> TG_ARGV[0],
      'status', NEW.status)::text);
    RETURN NULL;
  END IF;
  -- 운반 건은 상태 말고도 로봇 · 보고 번호가 바뀌면 사건을 남긴다(재배정 대기 화면 · C-03). 그 밖의 칸만 바뀐 갱신은 건너뛴다.
  -- (plpgsql은 식을 쓸 때 그 표에 없는 칼럼을 NEW에서 찾으면 오류라서, 운반 건 칼럼 비교는 trip일 때만 도는 IF 안에 둔다.)
  IF TG_OP = 'UPDATE' AND NEW.status IS NOT DISTINCT FROM OLD.status THEN
    IF TG_TABLE_NAME <> 'trip' THEN
      RETURN NULL;
    ELSIF NEW.robot_id IS NOT DISTINCT FROM OLD.robot_id
          AND NEW.report_epoch IS NOT DISTINCT FROM OLD.report_epoch
          AND NEW.report_n IS NOT DISTINCT FROM OLD.report_n THEN
      RETURN NULL;
    END IF;
  END IF;

  IF TG_TABLE_NAME = 'orders' THEN
    ev_type := 'order_changed';
    SELECT jsonb_build_object('order_id', o.order_id, 'status', o.status, 'account_id', o.account_id)
      INTO ev_data FROM orders o WHERE o.order_id = NEW.order_id;
  ELSIF TG_TABLE_NAME = 'trip' THEN
    ev_type := 'trip_changed';
    ev_data := trip_event_data(NEW.trip_id);
  ELSE
    IF TG_OP = 'INSERT' THEN
      ev_type := 'alert_raised';
      SELECT jsonb_build_object('alert_id', a.alert_id, 'level', a.level, 'code', a.code, 'message', a.message,
               'order_id', a.order_id, 'trip_id', a.trip_id, 'robot_id', a.robot_id, 'product_id', a.product_id,
               'detail', a.detail, 'created_at', a.created_at)
        INTO ev_data FROM alert a WHERE a.alert_id = NEW.alert_id;
    ELSIF NEW.status = 'RESOLVED' THEN
      ev_type := 'alert_resolved';
      SELECT jsonb_build_object('alert_id', a.alert_id, 'code', a.code, 'resolved_at', a.resolved_at)
        INTO ev_data FROM alert a WHERE a.alert_id = NEW.alert_id;
    END IF;
  END IF;

  -- 같은 트랜잭션에서 지워진 줄이면 다시 읽을 수 없으므로 사건을 남기지 않는다.
  IF ev_data IS NOT NULL THEN
    INSERT INTO ws_event (type, data) VALUES (ev_type, ev_data);
  END IF;
  RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER tg_orders_notify AFTER INSERT OR UPDATE ON orders
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_notify_change('order_id');
CREATE CONSTRAINT TRIGGER tg_trip_notify AFTER INSERT OR UPDATE ON trip
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_notify_change('trip_id');
CREATE CONSTRAINT TRIGGER tg_alert_notify AFTER INSERT OR UPDATE ON alert
  DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION fn_notify_change('alert_id');
CREATE TRIGGER tg_stock_close_notify AFTER INSERT OR UPDATE ON stock_close
  FOR EACH ROW EXECUTE FUNCTION fn_notify_change('close_id');

-- 운영 설정 처음 값 (D-6): 바구니 하나 4개 (fleet-v1과 같게), 주문 한 건 8개 (바구니 2개, 11-19 사용자 결정)
INSERT INTO app_setting (key, value) VALUES ('basket_capacity', 4), ('max_order_items', 8);

-- 작업 모드 처음 값 (D-11a): DB를 새로 만들면 정지(PAUSE). 관리자가 [작업 시작]을 눌러야 RUN
INSERT INTO run_state (id, run_mode) VALUES (1, 'PAUSE') ON CONFLICT (id) DO NOTHING;  -- D-11a. 새 코드는 이 줄이 있다고 가정한다

-- RL 상품 처음 값 (v1.5): 출고 팔이 세워 RL 바구니에 싣는 상품. 재고는 입고로 넣는다(처음엔 0)
INSERT INTO product (kind, name, handling) VALUES ('box_blue', '파란 상자', 'STAND_LOAD') ON CONFLICT (kind) DO NOTHING;
