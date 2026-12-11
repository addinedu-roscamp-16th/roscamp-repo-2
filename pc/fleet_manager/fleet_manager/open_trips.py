"""fleet 재시작 복구의 목록 부르기 상태 (C-01 RQ-F1 2 · 3 · 5단계, F-1 · F-11). ROS 없음.

- 켜진 뒤 central의 열린 운반 건 목록(list_open_trips)을 받아 올 때까지 다시 부른다.
  3초 안에 답이 없거나 accepted=false면 실패. 실패 간격은 report_queue와 같은 식
  (first_s부터 두 배씩, 상한 max_s, 간격에 goal_tracker._factor 배수).
- 요청을 보내는 순간 가진 가장 최근 주문판의 order_id 집합을 그 요청 번호에 묶는다(F-1).
  목록에 없는 주문판 건은 "끝난 건"으로 판정하는 근거라, 보낸 때의 주문판이어야 한다.
  주문판을 한 번도 못 받았으면 보내지 않는다.
- 다시 보낸 뒤 온 옛 번호의 답은 버린다. 자동 Hello는 하지 않는다(F-11).
- 노드는 due · expire · answer만 부른다(report_queue와 같은 꼴). 요청 전달과
  remove_pending_request는 노드가 한다. 트립 변환은 노드가 adapters로 한다.
- stop() · 다시 부르는 start()는 모드 전환(PR 4)이 같은 길로 쓴다.
"""
import random
from dataclasses import dataclass

from fleet_manager.goal_tracker import _factor


@dataclass(frozen=True)
class ListAsk:
    """보낼 목록 요청 하나. number는 이 객체 안에서 늘 커지는 요청 번호(늦은 답 가르기용), epoch는 요청에 싣는 값."""
    number: int
    epoch: int


@dataclass(frozen=True)
class Recovered:
    """받아들인 목록. board_ids는 그 요청을 보낼 때 묶은 주문판의 order_id 집합(F-1),
    trips는 central이 돌려준 OpenTrip 그대로(변환은 노드가 adapters.open_trips_in으로)."""
    board_ids: frozenset
    trips: tuple


class ListCaller:
    """열린 운반 건 목록을 받아 올 때까지 부르는 상태 기계. 한 번에 요청은 하나만 기다린다.

    상태: 시작 전 → (start) 부르는 중 → (accepted 답) done. stop이나 새 start로 처음부터 다시.
    """

    def __init__(self, first_s: float, max_s: float, reply_limit_s: float, rand=random.random):
        self._first_s = first_s
        self._max_s = max_s
        self._limit_s = reply_limit_s
        self._rand = rand
        self._counter = 0       # 번호는 stop · start를 거쳐도 이어 감(옛 답과 겹치지 않게)
        self._reset()

    def _reset(self) -> None:
        self._started = False
        self._epoch = 0
        self._board = None      # 가장 최근 주문판 id (없으면 None)
        self._pending = None    # (번호, 보낸 시각, 묶은 주문판)
        self._next_at = 0.0
        self._step = 0
        self.done = False

    def start(self, epoch: int, now: float) -> None:
        """epoch로 부르기를 시작한다. 첫 요청은 now부터 바로 보낼 수 있다(주문판이 있으면)."""
        # 새 세대로 처음부터. 기다리던 요청 · 끝남 표시 · 단계를 버린다(주문판은 남김)
        board = self._board
        self._reset()
        self._board = board
        self._started = True
        self._epoch = epoch
        self._next_at = now

    def stop(self):
        """시작 전으로 되돌리고, 기다리던 요청의 번호(없으면 None)를 돌려준다. 보관한 주문판도 지운다."""
        # 시작 전 상태로. 기다리던 요청이 있었으면 번호를 돌려줌(노드가 remove_pending_request)
        number = self._pending[0] if self._pending else None
        self._reset()
        return number

    def on_board(self, board_ids) -> None:
        """가장 최근 판정용 주문판의 order_id 집합을 둔다. 이미 보낸 요청에 묶인 주문판은 바꾸지 않는다."""
        self._board = frozenset(board_ids)

    def due(self, now: float, ready: bool):
        """지금 보낼 요청(ListAsk) 또는 None. 돌려주는 순간 기다리는 요청이 되고 지금의 주문판이 묶인다.
        ready는 서비스 서버가 보이는지. 서버가 없을 때는 실패로 세지 않고 다음 틱에 다시 본다."""
        if (not self._started or self.done or self._pending is not None
                or self._board is None or not ready or now < self._next_at):
            return None
        self._counter += 1
        self._pending = (self._counter, now, self._board)
        return ListAsk(self._counter, self._epoch)

    def expire(self, now: float):
        """기다리는 요청이 응답 한도(reply_limit_s)를 넘겼으면 실패로 세고 그 번호를 돌려준다. 아니면 None."""
        if self._pending is None or now - self._pending[1] < self._limit_s:
            return None
        number = self._pending[0]
        self._fail(now)
        return number

    def answer(self, number: int, now: float, accepted, trips=()):
        """답을 넣는다. accepted가 True면 done이 되고 Recovered(묶은 주문판, 목록)를 돌려준다.
        False(거절) · None(답 없음 · 보내지 못함)이면 실패로 세고 None. 지금 기다리는 번호가 아니면
        (시간을 넘겨 버린 요청의 늦은 답, stop · start 전 요청의 답) 아무것도 하지 않고 None."""
        if self._pending is None or self._pending[0] != number:
            return None
        board = self._pending[2]
        if accepted:
            self._pending = None
            self.done = True
            return Recovered(board, tuple(trips))
        self._fail(now)
        return None

    def _fail(self, now: float) -> None:
        # report_queue._fail과 같은 식. 간격은 실패 시각부터 셈
        self._pending = None
        interval = min(self._first_s * 2 ** self._step, self._max_s)
        self._next_at = now + interval * _factor(self._rand)
        if self._first_s * 2 ** self._step < self._max_s:   # 상한 뒤엔 단계를 올리지 않음(float 넘침 방지)
            self._step += 1

    def waiting(self, now: float) -> str:
        """대기 로그용: "board"(주문판을 아직 못 받음) · "list"(목록을 받는 중) · ""(시작 전이거나 끝남)."""
        if not self._started or self.done:
            return ""
        return "board" if self._board is None else "list"


def outside_rest_spot(site, x: float, y: float, tolerance_m: float) -> bool:
    """대기 · 충전 자리(site.parking) 밖이면 True. 가장 가까운 지도 노드가 parking에 있고
    그 거리가 tolerance_m 이하일 때만 안(F-18)."""
    name = site.nearest_node(x, y)
    if name is None or name not in site.parking:
        return True
    node = site.nodes[name]
    return ((node.x - x) ** 2 + (node.y - y) ** 2) ** 0.5 > tolerance_m
