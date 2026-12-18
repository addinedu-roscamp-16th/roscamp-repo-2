#!/usr/bin/env python3
"""PC 도킹 중계 dock_relay (12-18): 관제의 /<ns>/dock을 받아 바퀴를 DOCK으로 돌리고 진짜 도킹 노드에 넘긴다.

    python3 tools/real_pode/dock_relay.py pode1      # dock_pc.sh가 띄운다

- 진짜 도킹 노드(pode_dock dock_server)는 /<ns>/dock_exec 이름으로, cmd_vel_dock으로 내게 띄운다.
- 순서: 선택기 STOP → DOCK(멈춘 뒤에만 받으므로 몇 번 다시 청함) → dock_exec에 목표 → 결과
  → 선택기 STOP → NAV(FSM은 NAV를 한 번만 청하므로 원래대로 돌려 둔다) → 같은 결과를 관제에 돌려준다.
- 선택기를 DOCK으로 못 바꾸면 도킹하지 않고 실패(success=false)로 끝낸다.
- 도킹 코드(pode_dock)는 바꾸지 않는다.
"""
import sys
import threading
import time
import uuid

import rclpy
from fleet_interfaces.action import Dock
from fleet_interfaces.srv import SetDriveSource
from rclpy.action import ActionClient, ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.executors import MultiThreadedExecutor
from rclpy.node import Node

CALL_TIMEOUT_S = 2.0
SWITCH_TRY_S = 3.0   # NOT_STOPPED면 이만큼 다시 청한다
RETRY_S = 0.2


def wait_future(future, timeout_s):
    done = threading.Event()
    future.add_done_callback(lambda _f: done.set())
    if not done.wait(timeout_s):
        return None
    return future.result()


class DockRelay(Node):
    def __init__(self, ns):
        super().__init__("dock_relay", namespace=ns)
        group = ReentrantCallbackGroup()
        self.busy = threading.Lock()
        self.drive = self.create_client(SetDriveSource, f"/{ns}/drive_source", callback_group=group)
        self.exec = ActionClient(self, Dock, f"/{ns}/dock_exec", callback_group=group)
        ActionServer(self, Dock, f"/{ns}/dock", self._execute, callback_group=group,
                     goal_callback=self._on_goal, cancel_callback=lambda _g: CancelResponse.ACCEPT)
        self.get_logger().info(f"dock_relay: /{ns}/dock -> /{ns}/dock_exec, wheels via /{ns}/drive_source")

    def _on_goal(self, request):
        if not self.busy.acquire(blocking=False):
            self.get_logger().warn(f"[DOCK RELAY] reject dock_id={request.dock_id}: another goal active")
            return GoalResponse.REJECT
        return GoalResponse.ACCEPT

    def _switch(self, source):
        """선택기를 source로. NOT_STOPPED면 SWITCH_TRY_S 동안 다시 청한다. 성공 여부를 낸다."""
        end = time.monotonic() + SWITCH_TRY_S
        reason = "NO_SERVICE"
        while time.monotonic() < end:
            if self.drive.wait_for_service(timeout_sec=0.5):
                res = wait_future(self.drive.call_async(SetDriveSource.Request(
                    request_id=str(uuid.uuid4()), source=source, session_id="")), CALL_TIMEOUT_S)
                if res is not None and res.accepted:
                    self.get_logger().info(f"[DOCK RELAY] drive source -> {source}")
                    return True
                reason = res.reason if res is not None else "TIMEOUT"
                if reason != "NOT_STOPPED":
                    break
            time.sleep(RETRY_S)
        self.get_logger().error(f"[DOCK RELAY] drive source -> {source} failed: {reason}")
        return False

    def _execute(self, goal_handle):
        dock_id = goal_handle.request.dock_id
        result = Dock.Result(success=False)
        outcome = "abort"
        try:
            self.get_logger().info(f"[DOCK RELAY] goal dock_id={dock_id}")
            if not (self._switch("STOP") and self._switch("DOCK")):
                return self._end(goal_handle, result, "abort")
            if not self.exec.wait_for_server(timeout_sec=CALL_TIMEOUT_S):
                self.get_logger().error("[DOCK RELAY] dock_exec server not found (dock_server 안 뜸?)")
                return self._end(goal_handle, result, "abort")
            inner = wait_future(self.exec.send_goal_async(
                Dock.Goal(dock_id=dock_id), feedback_callback=lambda fb: goal_handle.publish_feedback(
                    fb.feedback)), CALL_TIMEOUT_S)
            if inner is None or not inner.accepted:
                self.get_logger().error("[DOCK RELAY] dock_exec rejected the goal")
                return self._end(goal_handle, result, "abort")
            result_future = inner.get_result_async()
            canceled = False
            while not result_future.done():
                if goal_handle.is_cancel_requested and not canceled:
                    canceled = True
                    inner.cancel_goal_async()
                    self.get_logger().info("[DOCK RELAY] cancel forwarded")
                time.sleep(0.05)
            wrapped = result_future.result()
            result = wrapped.result
            status = wrapped.status
            outcome = ("succeed" if result.success else
                       "cancel" if canceled and goal_handle.is_cancel_requested else "abort")
            self.get_logger().info(
                f"[DOCK RELAY] done dock_id={dock_id} success={result.success} status={status} "
                f"err=({result.error_x_cm:+.2f}cm, {result.error_y_cm:+.2f}cm, {result.error_yaw_deg:+.2f}deg)")
            return self._end(goal_handle, result, outcome)
        finally:
            self.busy.release()

    def _end(self, goal_handle, result, outcome):
        # 도킹이 어떻게 끝나든 바퀴를 원래대로(NAV) 돌려 둔다
        if self._switch("STOP"):
            self._switch("NAV")
        if outcome == "succeed":
            goal_handle.succeed()
        elif outcome == "cancel":
            goal_handle.canceled()
        else:
            goal_handle.abort()
        return result


def main():
    if len(sys.argv) < 2 or not sys.argv[1].isidentifier():
        print("usage: dock_relay.py NAMESPACE   (e.g. pode1)")
        return 2
    rclpy.init(args=sys.argv)
    node = DockRelay(sys.argv[1])
    executor = MultiThreadedExecutor(num_threads=4)
    executor.add_node(node)
    try:
        executor.spin()
    except KeyboardInterrupt:
        pass
    finally:
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
