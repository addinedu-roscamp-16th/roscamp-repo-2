# ---- 교통 계층이 지켜야 할 인터페이스 ----
from __future__ import annotations

from typing import Protocol, runtime_checkable

from fleet_core.common.commands import ZoneView

# 시뮬이 쓰는 순수 함수(keys_at, segment_end)와 상수의 공개 자리. 상태가 아니라 계산이다.
from .zone.block_marks import keys_at  # noqa: F401
from .zone.detours import CORRIDOR, DESTINATION, IN_ZONE, KEEPOUT  # noqa: F401
from .zone.routes import segment_end  # noqa: F401


# ---- TrafficApi 프로토콜과 거부 사유 ----
@runtime_checkable
class TrafficApi(Protocol):
    clear_reason: str
    clear_moving: bool
    basket_check_moving: bool

    # ---- 로봇 상태 보고와 운영 입력 ----
    def on_robot_state(self, robot, x, y, yaw, state, battery=0.0, obstacle=None,
                       local_yield="", detail="") -> None:
        """로봇 상태 보고를 받아 지도에 올리고 위치를 따라간다. ERROR를 처음 보고하면 격리한다(detail은 사건 글)."""

    def on_clear_check(self, robot, check_id, answer) -> None:
        """막힘 지점 확인(CheckClear)의 답을 받는다."""

    def on_run_mode(self, run_mode) -> None:
        """운행 모드를 바꾼다. STOP으로 바뀔 때 통신이 정상인 로봇의 goal을 취소한다."""

    def on_work_seen(self, has_work) -> None:
        """주문판에 일이 있는지 받는다. 한 번이라도 있으면 청소 로봇의 첫 주문 기다림을 푼다."""

    def on_dispatch(self, goal_id, station_id, robot_id="") -> None:
        """로봇을 스테이션으로 부르거나(실패는 DispatchResult) 채우기 스테이션의 호출을 연다."""

    def on_dispatch_cancel(self, goal_id) -> None:
        """배차나 열린 호출을 거둔다."""

    def on_release(self, robot) -> None:
        """스테이션에 붙잡아 둔 로봇을 놓아 준다."""

    def on_robot_fault(self, robot, reason="") -> None:
        """주문 쪽이 알린 고장으로 로봇을 격리한다."""

    # ---- 이동, 물러나기, 도킹 goal 결과 ----
    def on_move_feedback(self, robot, goal_id, last_done_seq, waiting_at_base_end,
                         horizon_warning="", distance_remaining=None) -> None:
        """order 모델 이동 피드백을 받는다. distance_remaining은 지금 조각의 남은 거리(m)다."""

    def on_move_result(self, robot, goal_id, success, reason, last_done_seq=0) -> None:
        """이동 goal 결과를 받는다."""

    def on_move_plan(self, robot, order_id, seq_id, points) -> None:
        """로봇이 nav_goal 조각에서 따라가는 실제 경로를 받는다. 빈 목록이면 그 조각의 경로를 지운다."""

    def on_goal_rejected(self, robot, goal_id) -> None:
        """액션 서버가 goal을 거절했음을 받는다."""

    def on_goal_not_sent(self, robot, goal_id) -> None:
        """goal이 나가지 않았음을 받아 잠시 뒤 다시 낸다."""

    def on_goal_lost(self, robot, goal_id) -> None:
        """결과를 잃은 goal을 끝난 것으로 본다."""

    def on_retreat_result(self, robot, goal_id, success, reason="") -> None:
        """물러나기 goal 결과를 받는다."""

    def on_dock_feedback(self, robot, goal_id, phase) -> None:
        """도킹 goal의 진행 단계를 받는다. 새 단계면 멈춤 시계를 다시 센다."""

    def on_dock_result(self, robot, goal_id, success, error_x_cm=0.0, error_y_cm=0.0,
                       error_yaw_deg=0.0) -> None:
        """도킹 goal 결과를 받는다."""

    # ---- 운영자의 로봇 치우기와 다시 투입 ----
    def confirm_clear(self, robot, zone_ids, note="") -> list[str] | None:
        """지정 구역을 놓고 로봇을 OUT_OF_SERVICE로 만든다. 거절하면 None, 사유는 clear_reason · clear_moving."""

    def reinstate_refusal(self, robot) -> str:
        """치운 로봇을 다시 투입할 수 없는 이유를 돌려준다(없으면 빈 값)."""

    def reinstate(self, robot) -> bool:
        """치운 로봇을 다시 투입한다. 거절되면 False, 받아들이면 이후 보고에서 배치를 시도한다."""

    def set_mode_blocked(self, robot, blocked: bool) -> bool:
        """운영 모드가 다른 로봇을 새 호출에서 빼거나 되돌린다. 바뀌었으면 True."""

    def set_mode_wait(self, robot, waiting: bool) -> bool:
        """로봇 모드가 시스템 모드와 맞기 전이면 새 goal을 내지 않고 새 호출에서 뺀다. 바뀌었으면 True."""

    def set_manual_hold(self, robot, held: bool) -> bool:
        """수동 출고 승인을 기다리는 Pode를 붙잡는다(새 goal · order 늘리기 · 새 호출 · 비키기에서 뺌). 바뀌었으면 True."""

    def set_basket_check(self, robot, on: bool) -> None:
        """재시작 뒤 바구니 확인 대기 표시를 켜고 끈다. 새 호출만 받지 않고 길 · 목표 · 점유는 그대로. 모르는 로봇은 무시."""

    def basket_check_refusal(self, robot) -> str:
        """확인 대기 길로 다시 투입할 수 없는 까닭(표시 없음 · 고장 · 통신 끊김 · 지도에 없음 · 움직이는 중).
        풀 수 있으면 빈 글. 움직이는 중이라 거절했으면 basket_check_moving이 True."""

    def end_manual_hold(self, robot) -> None:
        """붙잡기를 끄고, 출고 배차가 있으면 CANCELED로 거두고, 스테이션 붙잡기를 푼다. 이후 보통 흐름이 대기 자리로 보낸다."""

    def set_estop_hold(self, hold: bool, stop: bool = False) -> None:
        """비상정지 막음을 켜고 끈다. 막음 동안 새 goal · 새 호출 0(이름을 댄 호출은 ESTOP으로 거절). stop이면 모든
        로봇의 goal만 거두고 길 · 단계 · 점유 · 호출은 둔다. 풀면 바구니 확인 대기가 아닌 Pode는 남은 길을 이어 가고,
        확인 대기 Pode는 제자리에서 기다린다(이름을 댄 호출은 ESTOP으로 끝냄)."""

    def set_dispatch_open(self, open_: bool) -> bool:
        """배정을 열거나 닫는다. 닫히면 열린 호출에 응할 로봇을 고르지 않는다. 바뀌었으면 True."""

    def set_lock_released(self, robot, released: bool) -> bool:
        """락이 풀린 로봇을 새 호출에서 빼거나 되돌린다. 바뀌었으면 True."""

    def lock_released(self, robot) -> bool:
        """락이 풀려 있는지."""

    def end_charge(self, robot) -> bool:
        """충전 중인 로봇이 다시 일을 받게 한다. 바뀌었으면 True."""

    # ---- 로봇 목록과 운행 상태 조회 ----
    @property
    def robots(self) -> list[str]:
        """로봇 이름 목록."""

    @property
    def everyone_placed(self) -> bool:
        """모든 로봇이 지도에 올랐는지."""

    @property
    def running(self) -> bool:
        """운행 모드가 RUN인지."""

    @property
    def zones(self):
        """구역 허락 기록."""

    def available(self, robot) -> bool:
        """로봇이 지도에 올라 있고 고장도 통신 문제(두절, 복구 확인 중)도 없는지."""

    # ---- 막힘 표시 관측(읽기 전용 복사본) ----
    def live_block(self, keys, point, radius: float, now: float) -> bool:
        """keys 연결이 now에 아직 막혔거나 point에서 radius 안에 막힘 표시가 살아 있는지."""

    # ---- 틱 진행 ----
    def tick(self) -> list:
        """한 주기 전체를 돌리고 나온 출력을 돌려준다."""

    def tick_begin(self, now: float) -> bool:
        """시작과 통신을 점검하고, 시작에 필요한 로봇이 모두 지도에 올랐는지 돌려준다."""

    def tick_progress(self, now: float) -> frozenset[str]:
        """막힘 만료와 로봇별 감시, 교착 감시를 돌리고 이번 틱에 진행시키지 않을 로봇을 돌려준다."""

    def tick_pick(self, stopped: frozenset[str] = frozenset()) -> None:
        """stopped를 뺀 로봇 가운데 열린 호출에 응할 로봇을 정한다."""

    def step(self, robot) -> None:
        """로봇의 단계를 진행한다."""

    # ---- 출력 꺼내기와 상태 보기 ----
    def take_output(self) -> list:
        """쌓인 명령과 이벤트를 꺼낸다."""

    def zones_view(self) -> list[ZoneView]:
        """구역마다의 주인과 대기 줄을 돌려준다."""

    def robot_view(self, robot) -> dict:
        """로봇 하나의 관제 상태를 돌려준다."""

    def status_view(self, robot) -> dict:
        """/fleet/robots에 낼 로봇 상태 가운데 교통 계층이 채우는 항목을 돌려준다."""
