# ---- fleet ReportCommand(관리 명령 최종 결과)를 한 트랜잭션으로 DB에 반영 (ROS 의존 없음) ----
import dataclasses
import logging

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from service_bridge.core.resume_arm import WORKCELL_TARGETS, close_resume_alerts
from service_bridge.core.retry import run_tx_guarded
from service_bridge.core.types import CommandIn, CommandOut

log = logging.getLogger(__name__)

# 끝 상태: 한 번 쓰면 다른 끝 상태로 바꾸지 않는다.
# 근거: IR-62, 주문 DB 설계 4.9, DB CHECK ck_admin_action_final_result
FINAL = frozenset({"ACCEPTED", "REJECTED", "TIMEOUT"})
# DB CHECK ck_admin_action_final_result와 같은 4개. 밖의 값은 쓰기 전에 걸러야 CHECK 오류(=DB_ERROR 재전송 반복)가 안 난다
RESULTS = FINAL | {"UNCONFIRMED"}


# ---- 서버 콜백이 부르는 입구 ----
def apply_command(pool: ConnectionPool, rep: CommandIn, deadline: float) -> CommandOut:
    """결과 하나를 반영하고 커밋한 뒤 응답 값을 돌려준다. DB 오류는 accepted=false, DB_ERROR.

    반영 · 중복 · 늦은 결과는 모두 accepted=true(fleet이 다시 보내지 않게).
    accepted=false는 DB 오류뿐이고, fleet이 같은 결과를 다시 보낸다.
    """
    def on_error(e: Exception) -> CommandOut:
        log.error("명령 결과 반영 실패 (DB 오류): %s %s %s: %s",
                  rep.request_id, rep.command, rep.result, e)
        return CommandOut(False, reason="DB_ERROR")

    return run_tx_guarded(pool, lambda conn: _apply(conn, rep), deadline, on_error)


# ---- 판정과 반영 (한 트랜잭션, 설계 4.2 표) ----
def _apply(conn: psycopg.Connection, rep: CommandIn) -> CommandOut:
    # 설계 4.2 표 8번 줄: 행을 읽기 전이라 알림 robot_id는 보고의 target밖에 모른다
    if rep.result not in RESULTS:
        return _late(conn, rep, rep.target or None, "INVALID_RESULT")

    # 표 7번 줄. request_id는 UNIQUE text라 ''인 행이 있을 수 있어, 조회에 맡기지 않고 먼저 막는다
    if not rep.request_id:
        return _late(conn, rep, rep.target or None, "NOT_FOUND")

    # FOR UPDATE로 같은 request_id 보고가 차례로 처리돼 IR-62 "한 번만 확정"이 지켜진다
    row = conn.execute(
        "SELECT action_id, robot_id, final_result, action, created_at FROM admin_action "
        "WHERE request_id = %s FOR UPDATE", (rep.request_id,)).fetchone()
    if row is None:
        # 터미널로 보낸 [복구](브리지에 행 없음)가 받아들여져도 [복구] 기다림 알림을 닫는다. 남겨 두면 같은 담기
        # 중 팔이 일시정지됐을 때 화면 [복구]가 다시 열려 일시정지만 풀린다(TT-124 설계 5-6, 사용자 12-25 (나))
        if (rep.result == "ACCEPTED" and rep.command == "resume_arm"
                and rep.target in WORKCELL_TARGETS):
            n = close_resume_alerts(conn)
            if n:
                log.info("행 없는 resume_arm %s ACCEPTED: ARM_RESTARTED %d건 닫음", rep.target, n)
        return _late(conn, rep, rep.target or None, "NOT_FOUND")
    action_id, row_robot, cur, row_action, row_at = row

    # 표 1번 줄(NULL) · 2번 줄(UNCONFIRMED 뒤 끝 상태): 확정은 여기서 한 번뿐 (IR-62)
    if cur is None or (cur == "UNCONFIRMED" and rep.result in FINAL):
        write_final(conn, action_id, rep)
        # P-5: [수동 출고 완료]가 받아들여지면 같은 트랜잭션에서 그 Pode의 열린 교환 실패 알림을 닫는다.
        # 행 · 보고 둘 다 맞아야 하고, 로봇은 행의 robot_id다
        if (rep.result == "ACCEPTED" and row_action == "MANUAL_SHIP"
                and rep.command == "manual_ship" and rep.target == row_robot):
            n = close_swap_failed(conn, row_robot, row_at)
            if n:
                log.info("manual_ship %s ACCEPTED: SWAP_FAILED %d건 닫음", row_robot, n)
        # [RL 바구니 준비]가 받아들여지면 그 전에 열린 고래밥 HOME 밖 멈춤(ARM_ERROR) 알림을 닫는다(N-2, 12-25).
        # 사람이 팔을 HOME에 두고 바구니를 비웠다는 확인이므로 남겨 둘 까닭이 없다. 행 · 보고 둘 다 맞아야 한다
        if (rep.result == "ACCEPTED" and row_action == "RL_BASKET_READY"
                and rep.command == "rl_basket_ready" and rep.target == row_robot):
            n = close_arm_error(conn, row_robot, row_at)
            if n:
                log.info("rl_basket_ready %s ACCEPTED: ARM_ERROR %d건 닫음", row_robot, n)
        # [복구]가 받아들여지면 그 전에 열린 [복구] 기다림 알림을 닫는다(core/resume_arm.py)
        if rep.result == "ACCEPTED" and row_action == "RESUME_ARM" and rep.command == "resume_arm":
            n = close_resume_alerts(conn, row_at)
            if n:
                log.info("resume_arm %s ACCEPTED: ARM_RESTARTED %d건 닫음", row_robot, n)
        # TIMEOUT 알림은 fleet 몫(W-31)이라 여기서 내지 않음
        return CommandOut(True, "APPLIED")

    # 표 3번 줄(UNCONFIRMED 재전송) · 4번 줄(끝 상태 뒤 늦은 UNCONFIRMED) · 5번 줄(같은 끝 상태 재전송)
    if rep.result == cur or (rep.result == "UNCONFIRMED" and cur in FINAL):
        return CommandOut(True, "DUPLICATE")

    # 표 6번 줄: 이미 끝 상태인데 다른 끝 상태가 오면 덮어쓰지 않고 알림 (ck_admin_action_final_result 이후 값 불변)
    return _late(conn, rep, row_robot or rep.target or None, "FINAL_ALREADY")


def write_final(conn: psycopg.Connection, action_id: int, rep: CommandIn) -> None:
    """final_result · result_detail(reason이 빈 값이면 그대로) 쓰기 + ws_event command_result 한 줄.

    판정은 부른 쪽이 한다. data = {request_id, command, target, result, reason, detail}.
    """
    # reason이 비면 접수 응답 때 쓴 result_detail(거절 사유 등)을 지우지 않는다
    conn.execute(
        "UPDATE admin_action SET final_result = %s, "
        "result_detail = CASE WHEN %s <> '' THEN %s ELSE result_detail END "
        "WHERE action_id = %s", (rep.result, rep.reason, rep.reason, action_id))
    # 화면은 이 사건으로 갱신한다. final_result를 쓴 경우에만 낸다
    conn.execute(
        "INSERT INTO ws_event (type, data) VALUES ('command_result', %s)",
        (Jsonb({"request_id": rep.request_id, "command": rep.command, "target": rep.target,
                "result": rep.result, "reason": rep.reason, "detail": rep.detail}),))


def _close_before(conn: psycopg.Connection, code: str, robot_id: str, before, trip_only: bool = False) -> int:
    """그 로봇의 열린 code 알림 가운데 before(명령 행이 생긴 시각)까지 열린 것을 닫고 닫은 행 수를 돌려준다.
    trip_only면 운반 건 번호가 있는 알림만. resolved_by는 NULL(자동 해결). alert_resolved 사건은 DB 트리거가 낸다."""
    return conn.execute(
        "UPDATE alert SET status='RESOLVED', resolved_at=now() "
        "WHERE code=%s AND robot_id=%s AND status='OPEN' AND created_at <= %s"
        + (" AND trip_id IS NOT NULL" if trip_only else ""),
        (code, robot_id, before)).rowcount


def close_arm_error(conn: psycopg.Connection, robot_id: str, before) -> int:
    """[RL 바구니 준비] 받아들임: 그 팔의 명령 전 고래밥 ARM_ERROR를 닫는다(N-2). 명령 뒤에 열린 것은 새 멈춤이라 둔다.
    고래밥 알림만(운반 건 번호 있음, orchestrator._stand_arm_error). 일반 운영의 출고 팔 고장(arm/jobs.py, 번호 없음)은
    잘못 누른 [RL 바구니 준비]로 닫히지 않게 둔다. 화면도 같은 기준으로 고래밥 알림을 가린다(words.js alertBody)."""
    return _close_before(conn, "ARM_ERROR", robot_id, before, trip_only=True)


def close_swap_failed(conn: psycopg.Connection, robot_id: str, before) -> int:
    """그 로봇의 열린 SWAP_FAILED 알림 가운데 명령 행이 생긴 시각(before)까지 열린 것을 닫고 닫은 행 수를
    돌려준다. resolved_by는 NULL(자동 해결). 명령 뒤에 열린 교환 실패는 새 실패라 열어 둔다(설계 4-2,
    검토 12-18 경미 1: 결과 모름 뒤 늦은 ACCEPTED). alert_resolved 사건은 DB 트리거가 낸다.
    """
    return _close_before(conn, "SWAP_FAILED", robot_id, before)


# ---- 늦은 결과 알림 ----
def _late(conn: psycopg.Connection, rep: CommandIn, robot_id: str | None,
          why: str) -> CommandOut:
    """LATE_COMMAND_RESULT 알림을 연다. admin_action은 그대로.

    why는 INVALID_RESULT · NOT_FOUND · FINAL_ALREADY. 같은 결과가 다시 와도 알림이 하나이도록
    event_id "LATECMD:{request_id}:{result}"로 ON CONFLICT 한다.
    alert.robot_id에는 FK가 없어 행이 없는 target도 그대로 넣을 수 있다.
    """
    detail = {**dataclasses.asdict(rep), "late_reason": why}
    log.warning("늦은 명령 결과 %s: %s %s %s", why, rep.request_id, rep.command, rep.result)
    conn.execute(
        "INSERT INTO alert (level, code, event_id, source, robot_id, message, detail) "
        "VALUES ('WARN', 'LATE_COMMAND_RESULT', %s, 'fleet', %s, %s, %s) "
        "ON CONFLICT (event_id) DO NOTHING",
        (f"LATECMD:{rep.request_id}:{rep.result}", robot_id,
         f"반영하지 않은 명령 결과 ({why}): {rep.request_id} {rep.result}", Jsonb(detail)))
    return CommandOut(True, "LATE", why)
