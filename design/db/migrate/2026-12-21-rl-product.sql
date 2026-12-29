-- RL 상품 구분 (주문 DB v1.5, 7회차 RL 주문 흐름): 상품 구분 칸 handling, RL 운반 건 뷰 셋, v_in_flight · fn_recheck_rejects가 RL 반영,
-- 상품 box_blue(파란 상자, STAND_LOAD, 재고 0) 등록. 이미 있는 DB용이다(정상 · _test DB 둘 다). 새 DB는 order_db.sql · order_db_extra.sql에 이미 들어 있다.
-- 본문은 order_db_extra.sql과 같게 유지한다. 순서: es04-estop 뒤. 두 번 돌려도 된다. 배포 순서: DB → 브리지.
-- 기존 상품은 모두 PICK이 된다. box_blue 재고는 관리자 입고로 넣는다.
BEGIN;

ALTER TABLE product ADD COLUMN IF NOT EXISTS handling text NOT NULL DEFAULT 'PICK';
ALTER TABLE product
  DROP CONSTRAINT IF EXISTS ck_product_handling,
  ADD CONSTRAINT ck_product_handling CHECK (handling IN ('PICK', 'STAND_LOAD'));
COMMENT ON COLUMN product.handling IS 'PICK = Phody 담기 · STAND_LOAD = 출고 팔이 세워 RL 바구니에 실음(RL 상품). CHECK';

-- RL 운반 건 (주문 DB v1.5): RL 상품(STAND_LOAD)이 든 운반 건. 일반 운반 건 뒤에 상품 하나짜리로 만든다.
CREATE OR REPLACE VIEW v_rl_trip AS
SELECT DISTINCT ti.trip_id FROM trip_item ti JOIN product p USING (product_id)
WHERE p.handling = 'STAND_LOAD';

-- v_in_flight: 접수됨 RL 운반 건은 넣지 않는다(칼럼 그대로).
CREATE OR REPLACE VIEW v_in_flight AS
SELECT t.trip_id, t.order_id, t.status, t.robot_id, t.placed_at
FROM trip t
WHERE t.status IN ('ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'HELD')
   OR (t.status = 'RECEIVED' AND t.trip_id NOT IN (SELECT trip_id FROM v_rl_trip) AND EXISTS (
        SELECT 1 FROM trip s
        WHERE s.order_id = t.order_id AND s.trip_id <> t.trip_id
          AND s.status NOT IN ('RECEIVED', 'CANCELLED')));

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

INSERT INTO product (kind, name, handling) VALUES ('box_blue', '파란 상자', 'STAND_LOAD') ON CONFLICT (kind) DO NOTHING;

COMMIT;
