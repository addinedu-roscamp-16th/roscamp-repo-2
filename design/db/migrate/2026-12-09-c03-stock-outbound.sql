-- 반출 사유에 'LOST'(분실)를 더하고, stock_ledger에 request_id(반출 API의 Idempotency-Key, UNIQUE)를 더한다 (C-03 ②, 설계 4-4).
-- 이미 있는 DB용이다. 새 DB는 order_db.sql · order_db_extra.sql에 이미 들어 있다. 목록은 order_db_extra.sql과 같게 유지한다.
-- 적용 순서: 2026-12-09-c03-trip-notify.sql과 서로 의존하지 않아 순서 무관(C-04 마이그레이션 뒤). 배포 순서: DB → 브리지 → 화면. INPUT_ERROR는 DB에 그대로 둔다(화면에서만 숨김).
-- CHECK만 다시 만들고 칼럼만 더하므로 줄은 그대로 남는다. 한 트랜잭션.
BEGIN;
ALTER TABLE stock_ledger
  DROP CONSTRAINT ck_stock_ledger_outbound,
  ADD CONSTRAINT ck_stock_ledger_outbound CHECK (
    entry_type <> 'OUTBOUND' OR (change_qty < 0 AND reason IN ('DAMAGED', 'EXPIRED', 'LOST', 'INPUT_ERROR', 'OTHER')));
ALTER TABLE stock_ledger ADD COLUMN request_id text UNIQUE;
COMMENT ON COLUMN stock_ledger.reason IS '입고: REGULAR · ADDITIONAL · INPUT_ERROR · OTHER / 반출: DAMAGED · EXPIRED · LOST · INPUT_ERROR · OTHER';
COMMENT ON COLUMN stock_ledger.request_id IS '반출 API의 Idempotency-Key. 같은 키는 한 번만 (NULL 허용)';
COMMIT;
