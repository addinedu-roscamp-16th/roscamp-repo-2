-- admin_action.action CHECK에 'REQUEUE_TRIP'을 더한다 (C-01 ④: 떨어진 보류를 선반으로 되돌리는 관리 명령 requeue_trip).
-- 이미 있는 DB용이다. 새 DB는 order_db_extra.sql에 이미 들어 있다. 목록은 order_db_extra.sql과 같게 유지한다.
-- 배포 순서: DB → 브리지 → fleet. 줄은 지우지 않고 CHECK만 바꾸므로 데이터는 그대로 남는다.
BEGIN;
ALTER TABLE admin_action
  DROP CONSTRAINT ck_admin_action_action,
  ADD CONSTRAINT ck_admin_action_action CHECK (action IN (
    -- 주문 조치
    'RESUME_FILL', 'MARK_MISSING', 'FORCE_SHIP', 'FORCE_PARTIAL', 'ABORT_TRIP', 'REQUEUE_TRIP', 'RETURN_TO_SHELF',
    -- 로봇 조치
    'CONFIRM_CLEAR', 'REINSTATE', 'FAULT_RESOLVED', 'RESUME_ARM', 'ARM_RECOVER', 'LOCK_RELEASE', 'LOCK_ENGAGE', 'MANUAL_SHIP',
    -- 서비스
    'SERVICE_PAUSE', 'SERVICE_RESUME', 'ESTOP', 'ESTOP_RELEASE', 'SETTING_CHANGE',
    -- 마감
    'CLOSE_START', 'CLOSE_CONFIRM', 'CLOSE_CANCEL',
    -- 시험 (시험 DB에만 생김)
    'MOCK_SCENARIO', 'MOCK_ORDER', 'FORCE_CONDITION', 'FORCE_STATE', 'FORCE_CLEAR', 'CHARGE_END'));
COMMIT;
