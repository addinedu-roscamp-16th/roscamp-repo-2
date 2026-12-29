# ---- 비상정지 값과 "누가 멈춰야 하는가" 판단 (ROS 없음) ----
#
# 출고 팔의 모든 작업(바구니 교환 · 상자 세우기 · 강제 입력)이 이 판단 하나를 함께 쓴다.
# 규칙: 7회차 개발 요청 2장 "비상정지 공통 규칙", RQ-S5, 통신 규칙 IR-72. 팀 contract 1.10.
#   - 값을 아직 모르면(None) 비상정지 중과 똑같다.
#   - 같은 값을 다시 받으면 아무것도 바꾸지 않는다.
#   - 정지할 때마다 번호(count)가 하나 는다. 작업은 받은 때의 번호를 들고 있다가, 번호가 달라졌으면
#     해제가 이미 왔더라도 끝낸다. 그래서 해제 뒤에 하던 일이 이어지지 않는다.
# 여러 스레드에서 부르므로 부르는 쪽(swap_node.py)이 자기 잠금 안에서 쓴다.
from __future__ import annotations

STOPPED = "stopped"
RELEASED = "released"


class EstopGate:
    def __init__(self, required: bool):
        self.value: bool | None = None if required else False
        self.count = 0
        self._cleanup = False        # 해제 뒤 사람이 정리해야 하는가

    @property
    def engaged(self) -> bool:
        """비상정지 중이거나 값을 모른다."""
        return self.value is not False

    def blocks(self, count: int) -> bool:
        """count 때 받은 작업을 멈춰야 하는가."""
        return self.engaged or count != self.count

    def receive(self, active: bool, unfinished: bool) -> str | None:
        """토픽 값을 반영한다. 바뀐 것이 있으면 STOPPED · RELEASED, 같은 값이면 None.

        unfinished: 지금 정리할 것이 있는가(작업 중 · 바구니를 쥠 · 이미 ERROR · 지난번에 작업 도중 노드가 죽음).
        """
        active = bool(active)
        if active == self.value:
            return None
        if active:
            # 켜진 뒤 처음 받은 값이 정지면, 멈추기 전에 무엇을 했는지 알 수 없다.
            self._cleanup = unfinished or self.value is None
            self.count += 1
        else:
            self._cleanup = self._cleanup or unfinished
        self.value = active
        return STOPPED if active else RELEASED

    @property
    def needs_cleanup(self) -> bool:
        """해제된 뒤 ERROR로 두고 사람이 정리해야 하는가."""
        return self._cleanup

    def cleaned(self) -> None:
        self._cleanup = False
