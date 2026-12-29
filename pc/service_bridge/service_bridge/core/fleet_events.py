# ---- fleet ReportEvent(WARN 이상 사건)를 관리자 알림 줄로 쓰기 (C-09a, ROS 의존 없음) ----
"""fleet은 WARN 이상 사건을 모두 보낸다(IR-12, 통신 규칙 토픽 표). 알림 줄은 ALERT_CODES만 만든다.

- 나머지 코드와 INFO는 알림 없이 accepted=true로 받고 로그에만 남긴다(SKIPPED). 화면이
  재시도 · 청소 경로 사건으로 넘치지 않게 하려는 것이다(로드맵 6회차 C-09a ②).
- INFO 가운데 MODE_SWITCHED는 fleet이 모드 전환 리셋을 끝냈다는 보고다(사용자 결정 2026-12-11). 여기서는
  로그만 남기고, 노드가 ACK 전에 mode_switched_of로 읽어 전환 절차(core/mode_switch.py ⑥)에 알린다(7회차 TM-03).
- 같은 event_id는 알림 하나(alert.event_id UNIQUE, ON CONFLICT DO NOTHING). 다시 보낸 사건은 DUPLICATE.
- trip_id는 trip 표에 있을 때만 alert.trip_id · order_id로 잇는다(FK). 없으면 detail에 남긴다.
- detail이 JSON 객체면 그대로, 아니면 {"text": 원문}으로 alert.detail(jsonb)에 넣는다(④).
- 알림 줄이 생기면 DB 트리거가 WS alert_raised를 낸다. 닫기 · 묶기는 C-09b(Q-08).
"""
import json
import logging

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from service_bridge.core.resume_arm import RESUME_CODE, is_resume_alert
from service_bridge.core.retry import run_tx_guarded
from service_bridge.core.types import FleetEventIn, FleetEventOut

log = logging.getLogger(__name__)

ALERT_LEVELS = frozenset({"WARN", "ERROR"})
MODE_SWITCHED = "MODE_SWITCHED"   # fleet 모드 전환 리셋 끝(INFO). detail은 fleet_manager/mode_switch.py check()
# 관리자 알림으로 띄우는 fleet 사건 코드 (C-09a ②, 2026-12-10 정함).
# 사람이 가 봐야 하거나(교환 · 담기 · 팔 고장, 격리, 통신 끊김) 주문 처리에 걸리는 것만
ALERT_CODES = frozenset({
    "SWAP_FAILED",             # 출고 교환 재시도 한도 넘김 (12-07 R-23)
    "FILL_FAILED",             # 담기 실패로 보류
    "ROBOT_ISOLATED",          # Pode 격리
    "ARM_STATE_LOST",          # 팔 상태 모름
    "COMM_LOST",               # Pode 상태 보고 끊김
    "ARM_ERROR",               # 팔 고장
    "RECOGNITION_SHORT",       # 인식 부족 (U-13)
    "ROBOT_MODE_MISMATCH",     # 로봇 모드가 시스템 모드와 다름 (IR-73)
    "MODE_SWITCH_INCOMPLETE",  # 모드 전환 미완료 (fleet RQ-F7, 들어오면 띄움)
    "RECOVERY_BLOCKED",        # fleet 재시작 · 모드 전환 뒤 복구가 막혀 배정이 닫힘 (C-01, 2026-12-11 정함)
    "ARM_RESTARTED",           # 작업대 팔 재시작으로 담기가 [복구]를 기다림. WARN · 작업대 팔만 (core/resume_arm.py, 12-25)
})


def apply_event(pool: ConnectionPool, ev: FleetEventIn, deadline: float) -> FleetEventOut:
    """사건 하나를 처리하고 커밋한 뒤 응답 값을 돌려준다. DB 오류는 accepted=false, DB_ERROR."""
    if (ev.level not in ALERT_LEVELS or ev.code not in ALERT_CODES
            or (ev.code == RESUME_CODE and not is_resume_alert(ev.level, ev.code, ev.robot_id))):
        log.info("fleet 사건 (알림 아님) %s %s %s: %s", ev.level, ev.code, ev.robot_id, ev.detail)
        return FleetEventOut(True, "SKIPPED")

    def on_error(e: Exception) -> FleetEventOut:
        log.error("fleet 사건 알림 쓰기 실패 (DB 오류): %s %s: %s", ev.event_id, ev.code, e)
        return FleetEventOut(False, reason="DB_ERROR")

    return run_tx_guarded(pool, lambda conn: _apply(conn, ev), deadline, on_error)


def mode_switched_of(ev: FleetEventIn) -> tuple[str, int] | None:
    """MODE_SWITCHED 사건의 (mode, epoch). detail은 `mode=TEST epoch=5 open_trips=3 offline=pode2`
    (`key=value`를 빈칸으로 나눔, offline은 비어도 됨). 다른 코드이거나 꼴이 틀리면 None."""
    if ev.code != MODE_SWITCHED:
        return None
    fields: dict[str, str] = {}
    for tok in ev.detail.split():
        key, sep, value = tok.partition("=")
        if not sep or not key:
            return None
        fields[key] = value
    mode, epoch = fields.get("mode", ""), fields.get("epoch", "")
    if not mode or not epoch.isdigit():
        return None
    return mode, int(epoch)


def _apply(conn: psycopg.Connection, ev: FleetEventIn) -> FleetEventOut:
    detail, text = _detail(ev)
    order_id = trip_id = None
    if ev.trip_id:
        row = conn.execute("SELECT order_id FROM trip WHERE trip_id = %s", (ev.trip_id,)).fetchone()
        if row is not None:
            order_id, trip_id = row[0], ev.trip_id
        else:
            detail["fleet_trip_id"] = ev.trip_id
    if not ev.event_id:
        log.warning("event_id 없는 fleet 사건: %s %s (다시 오면 알림이 겹침)", ev.code, ev.robot_id)
    cur = conn.execute(
        "INSERT INTO alert (level, code, event_id, source, robot_id, order_id, trip_id, "
        "message, detail) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) "
        "ON CONFLICT (event_id) DO NOTHING",
        (ev.level, ev.code, ev.event_id or None, ev.source or "fleet", ev.robot_id or None,
         order_id, trip_id, text or ev.code, Jsonb(detail)))
    if cur.rowcount == 0:
        return FleetEventOut(True, "DUPLICATE")
    log.warning("fleet 사건 알림 %s %s %s: %s", ev.level, ev.code, ev.robot_id, text)
    return FleetEventOut(True, "APPLIED")


def _detail(ev: FleetEventIn) -> tuple[dict, str]:
    """(alert.detail, 알림 문장). JSON 객체 detail은 그대로 쓰고 문장을 만든다."""
    try:
        parsed = json.loads(ev.detail) if ev.detail.lstrip().startswith("{") else None
    except ValueError:
        parsed = None
    if isinstance(parsed, dict):
        # 문장을 만들 수 없는 꼴이면 원문을 알림 문장으로 쓴다. 예외로 accepted=false가 되면
        # fleet이 같은 사건을 끝없이 다시 보낸다 (Codex 검토 3)
        detail, text = dict(parsed), _sentence(ev.code, parsed) or ev.detail
    else:
        detail, text = {"text": ev.detail}, ev.detail
    if ev.stamp:
        detail["stamp"] = ev.stamp
    return detail, text


def _sentence(code: str, d: dict) -> str | None:
    """알림 문장. 만들 수 없으면 None (부른 쪽이 원문을 씀)."""
    if code == "RECOGNITION_SHORT":
        need, short = d.get("need"), d.get("short")
        if not isinstance(need, dict) or not isinstance(short, dict):
            return None

        def fmt(items: dict) -> str:
            return " ".join(f"{k}={v}" for k, v in sorted(items.items(), key=lambda kv: str(kv[0])))
        return f"필요 {fmt(need)}, 모자람 {fmt(short)}"
    return None
