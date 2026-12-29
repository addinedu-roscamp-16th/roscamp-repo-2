# ---- 같은 tick에 새 이동이 바로 이어지면 그 앞 이동 취소를 빼기(명령 유실 H1 · H2 줄이기) ----
from __future__ import annotations

from collections import deque
from dataclasses import replace

from fleet_core.common.commands import CancelCmd, DockCmd, MoveCmd, MoveOrderCmd, RetreatCmd

# 로봇이 RobotState.detail에 싣는 명령 유실 사유 코드(pode_fsm 감지 기록)
NAV_CMD_LOST = "NAV_CMD_LOST"
# 로봇마다 기억하는 이동 goal 번호 수
_KEEP = 16
_GOALS = (MoveCmd, MoveOrderCmd, DockCmd, RetreatCmd)


def replaces(cmd) -> bool:
    """로봇의 MoveTo goal을 통째로 바꾸는 명령인가(주문 이어 붙이기는 아니다)."""
    return isinstance(cmd, MoveCmd) or (isinstance(cmd, MoveOrderCmd) and cmd.update_id == 0)


class CancelSkip:
    """보낸 이동 goal 번호를 기억하고, 켜면 바로 뒤에 같은 로봇의 새 이동이 오는 이동 취소를 뺀다."""

    def __init__(self) -> None:
        self._moves: dict[str, deque] = {}

    def apply(self, out: list, on: bool) -> list:
        for item in out:
            if isinstance(item, (MoveCmd, MoveOrderCmd)):
                self._moves.setdefault(item.robot, deque(maxlen=_KEEP)).append(item.goal_id)
        if not on:
            return out
        drop, carried, after = set(), {}, {}
        for i in range(len(out) - 1, -1, -1):
            item = out[i]
            if isinstance(item, CancelCmd):
                # 도킹 · 물러나기 goal 취소와 다른 명령이 뒤따르는 취소는 그대로 보낸다
                j = after.get(item.robot)
                if (j is not None and replaces(out[j])
                        and item.goal_id in self._moves.get(item.robot, ())):
                    drop.add(i)
                    carried.setdefault(j, []).insert(0, item.goal_id)
            elif isinstance(item, _GOALS):
                after[item.robot] = i
        return [replace(c, replaces=c.replaces + tuple(carried[i])) if i in carried else c
                for i, c in enumerate(out) if i not in drop]
