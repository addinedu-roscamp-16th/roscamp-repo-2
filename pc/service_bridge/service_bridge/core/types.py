# ---- 서비스 요청 · 응답 값 (core가 ROS 메시지를 모르게 둔 순수 자료형) ----
import math
from dataclasses import dataclass, field


# ---- ReportTrip ----
@dataclass(frozen=True)
class ReportIn:
    trip_id: str
    epoch: int
    n: int
    status: str
    reason: str
    robot_id: str
    placed: dict[str, int]   # kind -> 지금까지 담은 수 전체(IR-23)
    missing: dict[str, int]  # kind -> 지금까지 못 담은 수 전체
    stamp: str = ""          # fleet이 보고를 만든 시각(ISO, UTC). 늦은 보고 알림에 남김


@dataclass(frozen=True)
class ReportOut:
    accepted: bool    # false는 DB 오류뿐. fleet은 같은 번호로 다시 보낸다
    result: str = ""  # APPLIED · DUPLICATE · LATE_REPORT
    reason: str = ""  # LATE_REPORT 까닭 또는 DB_ERROR


# ---- ReportCommand ----
@dataclass(frozen=True)
class CommandIn:
    request_id: str
    command: str
    target: str
    result: str   # ACCEPTED · REJECTED · UNCONFIRMED · TIMEOUT (밖의 값은 알림)
    reason: str
    detail: str
    stamp: str = ""  # fleet이 결과를 만든 시각(ISO, UTC). 늦은 결과 알림에 남김


@dataclass(frozen=True)
class CommandOut:
    accepted: bool    # false는 DB 오류뿐. fleet은 다시 보낸다
    result: str = ""  # APPLIED · DUPLICATE · LATE
    reason: str = ""  # LATE 까닭 또는 DB_ERROR


# ---- ReportEvent (fleet WARN 이상 사건 → 관리자 알림, C-09a) ----
@dataclass(frozen=True)
class FleetEventIn:
    event_id: str  # 보낸 쪽이 만든 UUID. 같은 값은 알림 한 번
    level: str     # WARN · ERROR (INFO는 알림으로 쓰지 않음)
    source: str
    code: str
    robot_id: str
    trip_id: str
    detail: str    # 글자열. JSON 객체면 그대로 alert.detail에 넣음
    stamp: str = ""  # fleet이 사건을 낸 시각(ISO, UTC)


@dataclass(frozen=True)
class FleetEventOut:
    accepted: bool    # false는 DB 오류뿐. fleet은 같은 event_id로 다시 보낸다
    result: str = ""  # APPLIED · DUPLICATE · SKIPPED
    reason: str = ""  # DB_ERROR


# ---- Hello ----
@dataclass(frozen=True)
class HelloIn:
    node: str
    boot_id: str


@dataclass(frozen=True)
class HelloOut:
    accepted: bool
    epoch: int = 0
    reason: str = ""


# ---- 주문 접수 (POST /api/orders) ----
@dataclass(frozen=True)
class OrderLine:
    product_id: int
    qty: int


@dataclass(frozen=True)
class OrderRequest:
    account_id: int
    items: tuple[OrderLine, ...]


@dataclass(frozen=True)
class TripPlan:
    seq: int                      # 1부터
    items: tuple[OrderLine, ...]


@dataclass(frozen=True)
class PlaceOk:
    order_id: str
    trip_ids: tuple[str, ...]
    replayed: bool = False        # 같은 키 · 같은 본문으로 다시 온 요청


@dataclass(frozen=True)
class PlaceError:
    status: int                   # HTTP 상태 코드
    code: str
    message: str
    detail: dict = field(default_factory=dict)


# ---- 재고 반출 (POST /api/admin/stock/outbound, C-03 설계 4-3) ----
@dataclass(frozen=True)
class OutboundRequest:
    account_id: int
    product_id: int
    qty: int                      # 뺄 수(1 이상). 원장에는 −qty
    reason: str                   # LOST · DAMAGED · EXPIRED · INPUT_ERROR · OTHER
    note: str | None = None       # OTHER면 반드시
    trip_id: str | None = None    # [보충 불가]에서 온 반출이면 그 운반 건. note 앞에 붙임
    corrects_ledger_id: int | None = None  # INPUT_ERROR면 반드시: 되돌리는 입고 기록 (TT-126)


# ---- 재고 입고 (POST /api/admin/stock/inbound, TT-126) ----
@dataclass(frozen=True)
class InboundRequest:
    account_id: int
    product_id: int
    qty: int                      # 넣을 수(1 이상). 원장에는 +qty
    reason: str                   # REGULAR · ADDITIONAL · OTHER
    note: str | None = None       # OTHER면 반드시


# 입고 답도 같은 꼴을 쓴다
@dataclass(frozen=True)
class OutboundOk:
    ledger_id: int
    stock_qty: int
    available_qty: int
    replayed: bool = False        # 같은 키 · 같은 본문으로 다시 온 요청


def finite_or_none(v: float) -> float | None:
    """NaN · inf는 None. 숫자 칸이 그대로 나가면 JSON이 깨져 robots 메시지 전체가 버려짐(TT-123 설계 4-6)."""
    return float(v) if math.isfinite(v) else None
