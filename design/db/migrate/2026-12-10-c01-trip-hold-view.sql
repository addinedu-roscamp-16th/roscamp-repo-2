-- 운반 건 자료를 함수 trip_event_data 하나로 모으고 held_from · revived 두 칸을 더한다 (C-01 ④, 설계 4-3).
-- fn_notify_change의 운반 건 가지는 이 함수를 부른다. 관리자 스냅샷 trips 줄도 같은 함수를 쓴다.
-- 이미 있는 DB용이다. 새 DB는 order_db_extra.sql에 이미 들어 있다. 본문은 order_db_extra.sql과 같게 유지한다.
-- 배포 순서: DB → 브리지 → fleet. 함수만 바꾸므로 데이터는 그대로 남고 트리거도 다시 걸 필요 없다. 적용 순서: 2026-12-09-c03-trip-notify.sql 뒤.
BEGIN;
CREATE OR REPLACE FUNCTION trip_event_data(p_trip_id text) RETURNS jsonb LANGUAGE sql STABLE AS $$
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

CREATE OR REPLACE FUNCTION fn_notify_change() RETURNS trigger LANGUAGE plpgsql AS $$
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
COMMIT;
