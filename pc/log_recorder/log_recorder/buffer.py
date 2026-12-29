"""기록 대기열. 콜백 쪽 put_*는 잠금을 잠깐만 잡고 기다리지 않는다(IR-31)."""
import heapq
import threading
from collections import deque
from dataclasses import dataclass

EVENT_CAP = 20000


@dataclass(frozen=True)
class Row:
    ts_ns: int
    ts_source: str  # 'header' | 'stamp' | 'recv'
    recv_ns: int
    topic: str
    key: str | None
    type: str
    system_mode: str  # 'NORMAL' | 'TEST' | 'UNKNOWN'
    data: dict


class RowBuffer:
    def __init__(self, event_cap: int = EVENT_CAP):
        self._cap = event_cap
        self._cond = threading.Condition()
        self._state: dict[str, Row] = {}
        self._events: deque[Row] = deque()
        self._dropped: dict[str, int] = {}
        self._merged: dict[str, int] = {}
        self._woken = False

    def put_state(self, row: Row) -> None:
        with self._cond:
            if row.topic in self._state:
                self._merged[row.topic] = self._merged.get(row.topic, 0) + 1
            self._state[row.topic] = row
            self._cond.notify_all()

    def put_event(self, row: Row) -> None:
        with self._cond:
            if len(self._events) >= self._cap:
                old = self._events.popleft()
                self._dropped[old.topic] = self._dropped.get(old.topic, 0) + 1
            self._events.append(row)
            self._cond.notify_all()

    def take(self, limit: int) -> list[Row]:
        """recv_ns가 가장 오래된 것부터 최대 limit개. 나머지는 남는다."""
        with self._cond:
            taken = heapq.nsmallest(
                limit,
                list(self._state.values()) + list(self._events),
                key=lambda r: r.recv_ns,
            )
            if not taken:
                return []
            ids = {id(r) for r in taken}
            for t in [t for t, r in self._state.items() if id(r) in ids]:
                del self._state[t]
            if any(id(r) in ids for r in self._events):
                self._events = deque(r for r in self._events if id(r) not in ids)
            return taken

    def pending(self) -> int:
        with self._cond:
            return len(self._state) + len(self._events)

    def wait(self, timeout_s: float, min_rows: int) -> None:
        """pending >= min_rows 이거나 wake()가 불렸거나 시간이 끝나면 돌아온다.

        wake()는 깃발로 남아, wait 직전에 불려도 놓치지 않는다. 깃발 때문에
        돌아온 wait는 깃발을 내린다(wake 한 번에 다음 wait 한 번만 풀린다).
        """
        with self._cond:
            self._cond.wait_for(
                lambda: self._woken
                or len(self._state) + len(self._events) >= min_rows,
                timeout=timeout_s,
            )
            self._woken = False

    def wake(self) -> None:
        """멈추려는 쓰기 스레드가 wait에서 바로 나오게 한다."""
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def take_counts(self) -> tuple[dict[str, int], dict[str, int]]:
        with self._cond:
            out = (self._dropped, self._merged)
            self._dropped, self._merged = {}, {}
            return out
