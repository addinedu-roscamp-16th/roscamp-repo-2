"""비상정지 막음 · 풂 판단 (순수 모듈, ROS 없음).

estop 값(True/False/None)과 주문판 run_mode를 받아 "새 goal을 막을지"만 정한다.
무엇을 보낼지(취소 · 보고 · 전송)는 노드가 정한다. 규칙 번호는 비상정지 설계 문서를 따른다."""
from __future__ import annotations

from collections.abc import Callable, Iterable


class EStopBlock:
    """막음(blocked) 상태 기계.

    value: True(정지) · False(풀림) · None(아직 모름).
    정지가 풀려도(_released) 사람이 주문판을 PAUSE/STOP 뒤 RUN으로 되돌려야 막음이 풀린다."""

    def __init__(self) -> None:
        self.value: bool | None = None
        self.blocked = False
        self._released = False
        self._paused = False
        self._seen = 0          # 해제 뒤 센 판 수
        self._run_told = False  # 이번 해제에서 PAUSE/STOP 전 RUN 판을 이미 알렸나
        # 방금 on_board가 센 판이 이번 해제에서 처음 본 "PAUSE/STOP 전 RUN" 판인가(노드가 로그 한 줄, 막음은 그대로)
        self.run_before_pause = False

    @property
    def says_stop(self) -> bool:
        """관리 명령 ESTOP 거절 판단: 풀렸다고 확실히 알 때만 False."""
        return self.value is not False

    @property
    def blocks_goals(self) -> bool:
        """노드 전송 입구 막음. 값을 아직 모르면 새 goal만 막는다(규칙 2)."""
        return self.blocked or self.value is None

    def on_value(self, active: bool) -> str:
        """estop 값을 받음. "STOP" · "RELEASE" · "CLEAR" · ""(할 일 없음)을 돌려준다."""
        first = self.value is None
        self.value = active
        if active:
            if self.blocked and not self._released:
                return ""       # LATCHED 재연결의 같은 값(새 stamp도 같음): 되풀이하지 않음
            self.blocked = True
            self._released = self._paused = False
            self._seen = 0
            return "STOP"
        if self.blocked and not self._released:
            self._released = True
            self._seen = 0
            self._run_told = False
            return "RELEASE"
        if first and not self.blocked:   # 정지를 본 적 없고 처음 받은 값
            return "CLEAR"
        return ""

    def on_board(self, run_mode: str) -> bool:
        """주문판 run_mode를 받음. 막음을 풀면 True. 해제 뒤에만 본다."""
        self.run_before_pause = False
        if not self._released:
            return False
        self._seen += 1
        if self._seen == 1:     # 해제 직후 첫 판은 세지 않음(P9)
            return False
        if run_mode in ("PAUSE", "STOP"):
            self._paused = True
        elif run_mode == "RUN" and self._paused:
            self.blocked = self._released = self._paused = False
            return True
        elif run_mode == "RUN" and not self._run_told:
            # [작업 시작]을 해제 직후 1 ~ 2초 안에 눌러 PAUSE 판이 첫 판으로 버려진 경우 등. 풀지 않는다(P9)
            self._run_told = self.run_before_pause = True
        return False

    def forget_pause(self) -> None:
        """모드 전환 리셋(R2-10): 그때까지 본 PAUSE/STOP을 잊는다."""
        self._paused = False


def release_checks(
    transport: Iterable[str],
    hold_robots: frozenset,
    pose_of: Callable[[str], object | None],
    stale: Callable[[str], bool],
    outside_rest_spot: Callable[[float, float], bool],
) -> set[str]:
    """해제 뒤 다시 투입 전에 확인이 필요한 운반 Pode 이름들.

    hold_robots에 있거나, 위치가 없거나 오래됐거나, 지금 위치가 쉬는 자리 밖인 Pode.
    outside_rest_spot(x, y) -> bool: open_trips.outside_rest_spot에 site · 허용 거리를
    묶어 넘긴다. pose_of(name)은 .x · .y를 가진 값 또는 None. 청소 로봇은 transport에
    없으므로 들어가지 않는다."""
    out: set[str] = set()
    for name in transport:
        pose = pose_of(name)
        if name in hold_robots or pose is None or stale(name):
            out.add(name)
        elif outside_rest_spot(pose.x, pose.y):
            out.add(name)
    return out
