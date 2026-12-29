# ---- MoveTo, Dock, Retreat 액션 서버 ----
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from functools import partial

import rclpy
from fleet_interfaces.action import Dock, MoveTo, Retreat
from rclpy.action import ActionServer, CancelResponse, GoalResponse

from pode_fsm.admin import MODE_MISMATCH
from pode_fsm.geometry import pose_here
from pode_fsm.no_motion import DOCK, dock_phase, dock_phases_between, dock_warning
from pode_fsm.order_ros import order_goal

# ---- 피드백 주기, 액션별 결과 형식, goal 대기 슬롯 ----
FEEDBACK_PERIOD_S = 0.2
_RESULT = {"move": MoveTo.Result, "dock": Dock.Result, "retreat": Retreat.Result}


class _Slot:
    def __init__(self, handle):
        self.handle = handle
        self.done = threading.Event()
        self.success = False
        self.reason = ""
        self.last_done = 0
        self.since = time.monotonic()


# ---- 액션 서버 세 개 만들기와 goal 종료 알림 ----
class GoalServers:
    def __init__(self, node, contract, robot_id: str, group, lock, fsm,
                 pose: Callable, run: Callable, alive: Callable[[], bool], no_motion=None,
                 locked: Callable[[], bool] = lambda: True,
                 estopped: Callable[[], bool] = lambda: False,
                 no_mode: Callable[[], bool] = lambda: False):
        self._node, self._lock, self._fsm = node, lock, fsm
        self._locked, self._estopped, self._no_mode = locked, estopped, no_mode
        self._nm = no_motion
        self._pose, self._run, self._alive = pose, run, alive
        self._slots: dict[bytes, _Slot] = {}
        self._move_server = self._server(MoveTo, contract.name("move_to", pode=robot_id),
                                         "move", group)
        self._dock_server = self._server(Dock, contract.name("dock", pode=robot_id),
                                         "dock", group)
        self._retreat_server = self._server(
            Retreat, contract.name("retreat", pode=robot_id), "retreat", group)

    def destroy(self) -> None:
        self._move_server.destroy()
        self._dock_server.destroy()
        self._retreat_server.destroy()

    def finish(self, goal_id, success: bool, reason: str, last_done: int = 0) -> None:
        slot = self._slots.get(goal_id)
        if slot is not None:
            slot.success, slot.reason = success, reason
            slot.last_done = last_done
            slot.done.set()

    def _server(self, action_type, name, kind, group):
        return ActionServer(
            self._node, action_type, name,
            execute_callback=partial(self._execute, kind=kind),
            goal_callback=partial(self._on_goal, kind=kind),
            cancel_callback=lambda _gh: CancelResponse.ACCEPT,
            handle_accepted_callback=partial(self._accepted, kind=kind),
            callback_group=group)

    # ---- 락이 풀린 동안(손으로 옮기는 중) 움직이는 goal은 받지 않는다 ----
    # 비상정지 중이면 락보다 먼저 본다: 받은 뒤 상태 기계가 바로 ESTOP으로 끝낸다
    def _on_goal(self, _request, kind: str):
        with self._lock:
            accept = self._estopped() or self._locked()
        if accept:
            return GoalResponse.ACCEPT
        self._node.get_logger().warn(f"{kind} goal rejected: lock released")
        return GoalResponse.REJECT

    # ---- 수락된 goal을 상태 기계에 넘기기 ----
    def _accepted(self, handle, kind: str) -> None:
        key = bytes(handle.goal_id.uuid)
        with self._lock:
            slot = self._slots[key] = _Slot(handle)
            if not self._estopped() and kind != "retreat" and self._no_mode():
                # 모드를 받기 전 업무 목표(주행 · 도킹)는 하던 일을 건드리지 않고 거절한다(IR-72)
                self.finish(key, False, MODE_MISMATCH)
            elif self._estopped() or self._locked():
                self._start(handle, kind, key)
            else:
                # 받은 뒤 넘기기 전에 락이 풀렸다: 상태 기계에 넣지 않고 실패로 끝낸다
                self._node.get_logger().warn(f"{kind} goal dropped: lock released")
                slot.done.set()
        handle.execute()

    def _start(self, handle, kind: str, key) -> None:
        pose = self._pose()
        here = pose_here(pose)
        now = time.monotonic()
        req = handle.request
        if kind == "move":
            t = req.target_pose
            path = [(p.position.x, p.position.y) for p in req.path]
            cmds = self._fsm.move(key, now, req.target_id, (t.x, t.y, t.theta), path, here,
                                  final_goal=req.final_goal, mode=req.mode,
                                  order=order_goal(req), priority=req.priority)
        elif kind == "retreat":
            path = [(p.position.x, p.position.y) for p in req.path]
            cmds = self._fsm.retreat(key, now, req.distance_m, req.speed_mps, path, here)
        elif self._nm is not None:
            # TODO(no-motion): pode_dock이 오면 지운다. dock_s 뒤 성공(PC 도킹 대역과 같게)
            # 거리는 보지 않는다. 모르는 도킹 이름이면 경고만 남긴다(2026-11-24 결정)
            warning = dock_warning(req.dock_id, self._nm.p.dock_ids)
            if warning:
                self._node.get_logger().warn(warning)
            cmds = self._fsm.dock_wait(key, now, req.dock_id)
            self._nm.add(DOCK, key, now, self._nm.p.dock_s)
        else:
            cmds = self._fsm.dock(key, now, req.dock_id)
        self._run(cmds)

    # ---- goal 실행 루프: 취소 전달과 MoveTo 피드백 발행 ----
    def _execute(self, handle, kind: str):
        key = bytes(handle.goal_id.uuid)
        slot = self._slots[key]
        last_fb, phase = 0.0, ""
        while not slot.done.is_set():
            if not (self._alive() and rclpy.ok()):
                _abort_quietly(handle)
                return _RESULT[kind]()
            if handle.is_cancel_requested:
                with self._lock:
                    self._run(self._fsm.cancel(key, time.monotonic()))
            now = time.monotonic()
            if kind == "move" and now - last_fb >= FEEDBACK_PERIOD_S:
                last_fb = now
                with self._lock:
                    if self._fsm.is_running(key):
                        pose = self._pose()
                        left = self._fsm.distance_remaining(pose_here(pose))
                        done, waiting, warning = self._fsm.order_feedback()
                        handle.publish_feedback(MoveTo.Feedback(
                            distance_remaining=float(left), last_done_seq_id=done,
                            waiting_at_base_end=waiting, horizon_warning=warning))
            if kind == "dock" and self._nm is not None:
                phase = self._dock_phase(handle, slot, key, phase)
            slot.done.wait(0.02)
        # ---- goal 상태 정하고 결과 메시지 돌려주기 ----
        with self._lock:
            self._slots.pop(key, None)
        if kind == "dock" and self._nm is not None and slot.success:
            # 루프가 늦게 돌아 건너뛴 단계까지 차례대로 내고 DONE으로 끝낸다
            for step in dock_phases_between(phase, "DONE"):
                handle.publish_feedback(Dock.Feedback(phase=step))
        if slot.success:
            handle.succeed()
        elif handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        if kind == "move":
            return MoveTo.Result(success=slot.success, reason=slot.reason,
                                 last_done_seq_id=slot.last_done)
        if kind == "retreat":
            return Retreat.Result(success=slot.success, reason=slot.reason)
        if not slot.success:
            self._node.get_logger().warn(f"dock failed: {slot.reason}")
        return Dock.Result(success=slot.success)

    # ---- 동작 없음 도킹 단계 피드백: 바뀔 때만, 건너뛴 단계도 차례대로 보낸다 ----
    def _dock_phase(self, handle, slot: _Slot, key, last: str) -> str:
        with self._lock:
            if not self._fsm.is_running(key):
                return last
        now_phase = dock_phase(time.monotonic() - slot.since, self._nm.p.dock_s)
        for phase in dock_phases_between(last, now_phase):
            if phase == "DONE":  # DONE은 결과 직전에 낸다
                break
            handle.publish_feedback(Dock.Feedback(phase=phase))
            last = phase
        return last


# ---- 종료 중 goal 조용히 중단 ----
def _abort_quietly(handle) -> None:
    try:
        handle.abort()
    except Exception:  # noqa: BLE001 - 종료 중에는 상태 발행이 실패할 수 있다
        pass
