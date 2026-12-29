# ---- 작업대 팔 [복구] (TT-124 설계 5-6 K-1 · K-2, 2026-12-25 사용자 결정, ROS 의존 없음) ----
"""[복구](`resume_arm`)는 담기가 "[복구]를 기다림"일 때만 받는다.

fleet `on_resume_arm`은 세 갈래다(fleet_core/arm/jobs.py).
  A 팔 앱이 다시 켜져 담기가 [복구]를 기다림 → 남은 상품만 새 목표로 다시 보냄(안전)
  B 담기 없이 팔만 일시정지 → 일시정지만 풂(12-02 L-01: 강제 처리 뒤 앱에 남은 목표가 다시 돎)
  C 담기 중 팔 일시정지 → 일시정지만 풂(12-24 시험: 팔이 "운영자 중단"을 보내 운반 건이 취소됨)
A는 fleet이 가장 먼저 보므로, A 상태에서 보낸 [복구]는 늘 A로 처리된다. 브리지는 A일 때만 접수해 B · C를 닫는다.
fleet은 바꾸지 않는다.

A의 표시는 fleet 사건 ARM_RESTARTED(WARN, 작업대 팔)다. 같은 코드의 INFO(담기 없음)는 오지 않고(IR-12),
ERROR(쥔 채 재시작 → 보류)와 출고 팔(arm_ship, 수동 출고는 그대로)은 [복구] 대상이 아니라 알림을 만들지 않는다.
"""
import psycopg

RESUME_CODE = "ARM_RESTARTED"
# 작업대 팔(contract placeholders.arm 가운데 담기 팔). fleet은 둘 중 어느 이름으로 불러도 같은 작업대로 본다
WORKCELL_ARMS = frozenset({"arm_left", "arm_right"})
# 터미널 [복구]는 작업대 서버 이름(지도 server: workcell)으로도 부를 수 있고, fleet은 받은 target을 그대로 보고한다
WORKCELL_TARGETS = WORKCELL_ARMS | {"workcell"}


def is_resume_alert(level: str, code: str, robot_id: str) -> bool:
    """[복구]를 기다리게 하는 사건인가: ARM_RESTARTED · WARN · 작업대 팔."""
    return code == RESUME_CODE and level == "WARN" and robot_id in WORKCELL_ARMS


# 열린 [복구] 기다림 알림이 지금 담는 중인 작업대 운반 건의 담기 시작(마지막으로 FILLING이 된 때) 뒤에 열렸는가.
# 그 전에 열린 알림은 지난 담기 것이라(예: 터미널로 [복구]를 불러 닫히지 않음) 보지 않는다.
# 출고 팔(RL) 운반 건은 작업대 담기가 아니라 뺀다
_WAITING_SQL = (
    "SELECT EXISTS (SELECT 1 FROM alert a JOIN trip t ON t.status = 'FILLING' "
    "AND t.robot_id IS DISTINCT FROM 'arm_ship' "
    "WHERE a.code = %s AND a.level = 'WARN' AND a.status = 'OPEN' AND a.robot_id = ANY(%s) "
    "AND a.created_at >= coalesce((SELECT max(h.created_at) FROM status_history h "
    "WHERE h.trip_id = t.trip_id AND h.to_status = 'FILLING'), '-infinity'::timestamptz))")


def resume_waiting(conn: psycopg.Connection) -> bool:
    """담기가 [복구]를 기다리는가(접수 조건). 잠그지 않는다. fleet은 A인지만 다시 보고 B · C를 막지는 않으므로,
    접수 뒤 늦게 보내지는 사이(보내기 창) 상태가 바뀌면 B · C로 처리될 수 있다(드묾, TT-124 설계 5-6 남는 틈)."""
    return conn.execute(_WAITING_SQL, (RESUME_CODE, sorted(WORKCELL_ARMS))).fetchone()[0]


def close_resume_alerts(conn: psycopg.Connection, before=None) -> int:
    """[복구]가 받아들여지면 명령 행이 생긴 시각(before)까지 열린 작업대 팔의 [복구] 기다림 알림을 닫고 닫은 수를
    돌려준다. resolved_by는 NULL(자동 해결). close_swap_failed와 같은 모양. 명령 뒤에 열린 것은 새 재시작이라 둔다.
    before가 None이면 지금(트랜잭션 시작) 시각까지: 브리지에 명령 행이 없는 보고(터미널로 보낸 [복구])에 쓴다."""
    return conn.execute(
        "UPDATE alert SET status = 'RESOLVED', resolved_at = now() "
        "WHERE code = %s AND level = 'WARN' AND status = 'OPEN' AND robot_id = ANY(%s) "
        "AND created_at <= coalesce(%s::timestamptz, now())",
        (RESUME_CODE, sorted(WORKCELL_ARMS), before)).rowcount
