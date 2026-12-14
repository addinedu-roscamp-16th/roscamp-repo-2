# ---- 주문과 다시 투입 입력 검사 ----
from __future__ import annotations

from fleet_core.common.commands import OpenTripIn
from fleet_core.common.validate import robot_problem, shown

REINSTATE_BASKETS = ("EMPTY", "NONE")


def _name(value) -> bool:
    return isinstance(value, str) and value != ""


# ---- 주문 목록 검사 ----
def orders_problem(orders) -> str:
    if not isinstance(orders, (list, tuple)):
        return f"orders is a {type(orders).__name__}, not a list"
    seen = set()
    for order in orders:
        order_id = getattr(order, "order_id", None)
        items = getattr(order, "items", None)
        if not _name(order_id):
            return f"an order has the id {shown(order_id)}"
        if order_id in seen:
            return f"order {order_id} is listed twice"
        seen.add(order_id)
        if not isinstance(items, dict) or not items:
            return f"order {order_id} has no items"
        for kind, count in items.items():
            if not _name(kind):
                return f"order {order_id} has an item named {shown(kind)}"
            if not isinstance(count, int) or isinstance(count, bool) or count <= 0:
                return f"order {order_id} wants {shown(count)} of {kind}"
    return ""


# ---- 다시 투입 입력 검사 ----
def reinstate_problem(robot, basket, robots) -> str:
    problem = robot_problem(robot, robots)
    if problem:
        return problem
    if not isinstance(basket, str) or basket not in REINSTATE_BASKETS:
        return f"basket {shown(basket)} is not one of {list(REINSTATE_BASKETS)}"
    return ""


# ---- 되살리기 입력 검사 ----
def _counts(value, least) -> bool:
    return isinstance(value, dict) and all(
        _name(k) and isinstance(n, int) and not isinstance(n, bool) and n >= least
        for k, n in value.items())


def recover_problem(board_ids, trips) -> str:
    if not isinstance(board_ids, (list, tuple, set, frozenset)):
        return f"board ids is a {type(board_ids).__name__}, not a list"
    for order_id in board_ids:
        if not _name(order_id):
            return f"board ids has {shown(order_id)}"
    if not isinstance(trips, (list, tuple)):
        return f"trips is a {type(trips).__name__}, not a list"
    seen = set()
    for trip in trips:
        if not isinstance(trip, OpenTripIn):
            return f"a trip is {shown(trip)}, not an open trip"
        if not _name(trip.trip_id):
            return f"a trip has the id {shown(trip.trip_id)}"
        if trip.trip_id in seen:
            return f"trip {trip.trip_id} is listed twice"
        seen.add(trip.trip_id)
        for field in ("status", "reason", "robot_id"):
            if not isinstance(getattr(trip, field), str):
                return f"trip {trip.trip_id} has the {field} {shown(getattr(trip, field))}"
        if not isinstance(trip.items, dict) or not trip.items or not _counts(trip.items, 1):
            return f"trip {trip.trip_id} has bad items"
        if not _counts(trip.placed, 0) or not _counts(trip.missing, 0):
            return f"trip {trip.trip_id} has bad placed or missing counts"
    return ""
