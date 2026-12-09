# ---- 도킹 노드: /<podeN>/dock(Dock) 액션 서버 ----
# 단계 S1(뼈대): 서버를 열고 파라미터를 읽기만 한다. 목표는 아직 받지 않는다(REJECT).
# 목표 실행(R1 · R2 · R9 ~ R12)은 S4에서 fsm.py에 이어 붙인다.
# 그 전까지 cmd_vel은 만들지도 내지도 않는다(R11).
from __future__ import annotations

import rclpy
from fleet_interfaces.action import Dock
from rclpy.action import ActionServer, CancelResponse, GoalResponse
from rclpy.callback_groups import ReentrantCallbackGroup
from rclpy.exceptions import ParameterUninitializedException
from rclpy.executors import ExternalShutdownException, MultiThreadedExecutor
from rclpy.node import Node
from rclpy.parameter import Parameter

from pode_dock.contract import default_contract_path, load_contract, robot_from_namespace
from pode_dock.params import DockParams, param_defaults


class DockServer(Node):
    def __init__(self, **kwargs):
        super().__init__("dock_server", **kwargs)
        self.params = self._read_params()
        contract_file = self.declare_parameter("contract_file", "").value
        contract = load_contract(contract_file or default_contract_path())
        pods = contract.placeholders.get("pode", [])
        self.robot = robot_from_namespace(self.get_namespace(), pods)
        name = contract.name("dock", pode=self.robot)
        self._server = ActionServer(
            self, Dock, name,
            execute_callback=self._execute,
            goal_callback=self._on_goal,
            cancel_callback=lambda _h: CancelResponse.ACCEPT,  # R10: rclpy 기본값은 취소 거절
            callback_group=ReentrantCallbackGroup())
        self.get_logger().info(
            f"dock_server for {self.robot}: action {name},"
            f" side_approach={self.params.side_approach},"
            f" dock_markers={list(self.params.dock_markers)}")
        self.get_logger().warn(
            "S1 skeleton: Dock goals are rejected until the docking FSM is wired (S4)")

    # ---- 파라미터: params.py 표 그대로 선언하고 DockParams로 검사 ----
    def _read_params(self) -> DockParams:
        values = {}
        for name, default in param_defaults().items():
            if isinstance(default, list):
                # 빈 목록은 형을 알 수 없으므로 형으로 선언한다. 값이 없으면 빈 목록
                self.declare_parameter(name, Parameter.Type.STRING_ARRAY)
                try:
                    value = self.get_parameter(name).value
                except ParameterUninitializedException:
                    value = None
                values[name] = [str(v) for v in value if str(v).strip()] if value else []
            else:
                values[name] = self.declare_parameter(name, default).value
        return DockParams(**values)

    def _on_goal(self, request) -> GoalResponse:
        self.get_logger().warn(f"DOCK goal {request.dock_id!r} rejected: not implemented yet (S4)")
        return GoalResponse.REJECT

    def _execute(self, goal_handle):
        # 목표를 받지 않으므로 오지 않는다. 와도 움직이지 않고 실패로 끝낸다
        goal_handle.abort()
        return Dock.Result(success=False)


def main(args=None):
    rclpy.init(args=args)
    node = None
    try:
        node = DockServer()
        executor = MultiThreadedExecutor()
        executor.add_node(node)
        executor.spin()
    except (KeyboardInterrupt, ExternalShutdownException):
        pass
    finally:
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == "__main__":
    main()
