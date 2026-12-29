-- admin_action.action CHECK에 'RL_BASKET_READY'를 더한다 (주문 DB v1.6, RL 계획 2: [RL 바구니 준비] 관리 명령 rl_basket_ready).
-- 이미 있는 DB용이다(정상 · _test DB 둘 다). 새 DB는 order_db_extra.sql에 이미 들어 있다. 목록은 order_db_extra.sql과 같게 유지한다.
-- 순서: 2026-12-21-rl-product.sql 뒤(목록은 c13 목록 전체 + RL_BASKET_READY). 배포 순서: DB → 브리지 → fleet.
-- 두 번 돌려도 된다(DROP CONSTRAINT IF EXISTS 뒤 ADD). 줄은 지우지 않고 CHECK만 바꾸므로 데이터는 그대로 남는다.
-- 이 파일 뒤에는 admin_action CHECK를 다시 만드는 옛 마이그레이션(c13 · requeue-trip 등)을 다시 돌리지 않는다(RL_BASKET_READY가 빠짐).
BEGIN;
ALTER TABLE admin_action
  DROP CONSTRAINT IF EXISTS ck_admin_action_action,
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
    'MOCK_SCENARIO', 'MOCK_ORDER', 'FORCE_CONDITION', 'FORCE_STATE', 'FORCE_CLEAR', 'CHARGE_END'));
COMMIT;
