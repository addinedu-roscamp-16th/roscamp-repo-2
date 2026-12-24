# ---- ws_event 읽기와 보낼 곳 나누기 (설계 7.4, ROS 의존 없음) ----
from dataclasses import dataclass
from typing import Literal

import psycopg

from service_bridge.core.customer import RL_WAIT_TEXT, RlWait, rl_pickup, status_text


@dataclass(frozen=True)
class Outgoing:
    audience: Literal["admin", "customer"]
    account_id: int | None
    message: dict


def read_event(conn: psycopg.Connection, seq: int) -> tuple[str, dict] | None:
    row = conn.execute("SELECT type, data FROM ws_event WHERE seq = %s", (seq,)).fetchone()
    return (row[0], row[1]) if row else None


# ---- 겉모양 {type, seq(사건만), ts, data} ----
def envelope(type: str, data: dict, ts: str, seq: int | None = None) -> dict:
    msg = {"type": type, "ts": ts, "data": data}
    if seq is not None:
        msg["seq"] = seq
    return msg


def route(event_type: str, seq: int, data: dict, ts: str,
          rl_wait: RlWait | None = None) -> list[Outgoing]:
    """rl_wait: 이 사건의 주문이 RL 상품 준비 중이면 (account_id, 일반 출고 있음), 아니면 None.
    order_changed에서는 고객 말에 반영하고, 끝난 trip_changed에서는 고객에게 order_changed를 더 보낸다
    (마지막 일반 운반 건이 출고돼도 주문 상태 코드가 그대로라 DB가 order_changed를 내지 않으므로)."""
    if event_type == "order_changed":
        admin = {"order_id": data["order_id"], "status": data["status"]}
        cust = {"order_id": data["order_id"],
                "status_text": status_text(data["status"], rl_wait is not None)}
        if rl_wait is not None:
            cust["rl_pickup"] = rl_pickup(rl_wait)
        return [Outgoing("admin", None, envelope(event_type, admin, ts, seq)),
                Outgoing("customer", data["account_id"], envelope(event_type, cust, ts, seq))]
    # 관리자 화면 전용: 로봇 · 명령 · 알림 · 보류 사유라 고객에게 보내지 않는다
    if event_type == "trip_changed" and rl_wait is not None:
        cust = {"order_id": data["order_id"], "status_text": RL_WAIT_TEXT,
                "rl_pickup": rl_pickup(rl_wait)}
        return [Outgoing("admin", None, envelope(event_type, data, ts, seq)),
                Outgoing("customer", rl_wait[0], envelope("order_changed", cust, ts, seq))]
    if event_type in ("trip_changed", "command_result", "alert_raised", "alert_resolved"):
        return [Outgoing("admin", None, envelope(event_type, data, ts, seq))]
    return []
