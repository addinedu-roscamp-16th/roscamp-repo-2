-- 뷰 v_close_blocking을 더한다 (6회차 C-15, 마감 설계 C-2 (가) · 9-1): 마감 · 모드 전환을 막는 운반 건.
-- 이미 있는 DB용이다. 새 DB는 order_db_extra.sql에 이미 들어 있다. 뷰 본문은 order_db_extra.sql과 같게 유지한다.
-- 배포 순서: DB → 브리지. 뷰만 더하므로 데이터 · 트리거 · v_in_flight는 그대로다. 두 번 돌려도 된다.
BEGIN;
CREATE OR REPLACE VIEW v_close_blocking AS
SELECT t.trip_id, t.order_id, t.status, t.robot_id, t.placed_at
FROM trip t
WHERE t.status IN ('ASSIGNED', 'FILLING', 'FILLING_PAUSE', 'TRANSPORTING', 'HELD');
COMMIT;
