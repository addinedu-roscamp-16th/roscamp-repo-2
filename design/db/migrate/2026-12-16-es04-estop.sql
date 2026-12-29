-- 비상정지 DB 층 (7회차 ES-04, 설계 D-02): 이력 사유 ESTOP, 계정 없는 비상정지 기록 줄, 있는 서비스 계정에 정지 기록 권한.
-- 이미 있는 DB용이다(정상 · _test DB 둘 다). 새 DB는 order_db.sql · order_db_extra.sql에 이미 들어 있다. 본문은 order_db_extra.sql과 같게 유지한다.
-- 순서: c13-close → es04 → C-14. 두 번 돌려도 된다. 배포 순서: DB → 브리지 → fleet.
-- 함수는 다시 만들지 않는다(C-14에서 SECURITY DEFINER로 바뀔 수 있음).
-- admin_action.action CHECK는 고치지 않는다: c13에 이미 ESTOP · ESTOP_RELEASE · SERVICE_PAUSE · SERVICE_RESUME 넷이 있다.
--   C-14 · TM-06이 이 CHECK를 다시 만들면 c13의 값과 이 넷을 모두 담을 것.
BEGIN;

-- 상태 이력 사유에 ESTOP (비상정지로 보류된 운반 건)
ALTER TABLE status_history
  DROP CONSTRAINT IF EXISTS ck_status_history_reason,
  ADD CONSTRAINT ck_status_history_reason CHECK (reason IN (
    -- contract 사유 코드 표의 이름 (통신 규칙 #37): 인식 오류 RECOGNITION_ERROR, Pode 장애 ROBOT_FAULT, Phody 장애 ARM_FAULT
    'OUT_OF_STOCK', 'PICK_FAILED', 'RECOGNITION_ERROR', 'ROBOT_FAULT', 'ARM_FAULT', 'FLEET_RESTART', 'USER_CANCEL',
    'NOTHING_TO_FILL', 'STOCK_RECHECK', 'FORCED_SHIP', 'FORCED_PARTIAL', 'REASSIGN', 'RETURNED_TO_SHELF',
    'OPERATOR_ABORT', 'ESTOP'));

-- 계정 없는 줄: 비상정지 기록(ESTOP)과 비상정지 때문에 서비스를 멈춘 기록(SERVICE_PAUSE, via=estop)만
ALTER TABLE admin_action ALTER COLUMN account_id DROP NOT NULL;
ALTER TABLE admin_action
  DROP CONSTRAINT IF EXISTS ck_admin_action_account,
  ADD CONSTRAINT ck_admin_action_account CHECK (
    account_id IS NOT NULL
    OR (request_id IS NULL AND result = 'LOCAL'
        AND ((action = 'ESTOP' AND payload ? 'stamp')
          OR (action = 'SERVICE_PAUSE' AND payload->>'via' = 'estop'))) IS TRUE);

COMMENT ON COLUMN admin_action.account_id IS 'NULL은 비상정지 기록 줄만(ck_admin_action_account, 7회차 ES-04 D-02)';
COMMENT ON COLUMN status_history.reason IS 'contract 사유 코드 표의 이름: OUT_OF_STOCK · PICK_FAILED · RECOGNITION_ERROR · ROBOT_FAULT(Pode 장애) · ARM_FAULT(Phody 장애) · FLEET_RESTART · USER_CANCEL · NOTHING_TO_FILL · STOCK_RECHECK · FORCED_SHIP · FORCED_PARTIAL · REASSIGN · RETURNED_TO_SHELF · OPERATOR_ABORT(개발자 강제 종료) · ESTOP(비상정지 보류)';

-- 권한: 정지 기록(틱) · 해제 접수 · 마감 종료가 쓰는 권한이다.
--   Q-25 결정 추가 1 · 2의 역할 가운데 pg_roles에 있는 역할에만 준다(없으면 건너뜀. 그래서 C-14 전에도 · CI에서도 돈다).
--   브리지 ROS 쪽 ifp_progress · ifp_progress_test, 관리자 화면 ifp_ops · ifp_ops_test.
--   C-14가 들어오면 그 권한 표와 시험이 원본이다. 서비스 계정으로 확인한 결과는 미검증(12-17), C-14 담당 TT-77에 넘김.
--   GRANT는 다시 돌려도 같다.
DO $$
DECLARE
  r text;
  seq text;
BEGIN
  seq := pg_get_serial_sequence('admin_action', 'action_id');
  FOREACH r IN ARRAY ARRAY['ifp_progress', 'ifp_progress_test', 'ifp_ops', 'ifp_ops_test'] LOOP
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = r) THEN
      EXECUTE format('GRANT SELECT, UPDATE ON run_state TO %I', r);
      EXECUTE format('GRANT SELECT, INSERT ON admin_action TO %I', r);
      IF seq IS NOT NULL THEN
        EXECUTE format('GRANT USAGE ON SEQUENCE %s TO %I', seq, r);
      END IF;
    END IF;
  END LOOP;
END
$$;

COMMIT;
