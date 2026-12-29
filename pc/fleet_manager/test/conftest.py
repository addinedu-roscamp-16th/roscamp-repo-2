import pytest

# ---- 실패한 시험의 결과 폴더 남기기 ----
from kept_runs import pytest_runtest_makereport  # noqa: F401


# ---- 노드를 지울 때 액션 서버 · 클라이언트도 지운다 ----
# rclpy destroy_node는 이것들을 남긴다. 남은 액션 서버가 나중 시험의 GC에서
# 지워진 노드의 시계를 건드려 pytest가 Segmentation fault로 죽었다 (rcl_action_server_fini)
@pytest.fixture(autouse=True)
def _destroy_actions_with_the_node(monkeypatch):
    try:
        from rclpy import node as rclpy_node
    except ImportError:  # rclpy가 없는 순수 시험
        return
    real = rclpy_node.Node.destroy_node

    def destroy_node(self):
        for waitable in list(self.waitables):
            waitable.destroy()
        return real(self)
    monkeypatch.setattr(rclpy_node.Node, "destroy_node", destroy_node)


# ---- 통신 기록 파일은 시험마다 임시 폴더에 (노드가 늘 기록함, 순수 Python이라 rclpy 없이도 됨) ----
@pytest.fixture(autouse=True)
def _comm_log_to_tmp(monkeypatch, tmp_path):
    from fleet_core.common import comm_log
    monkeypatch.setattr(comm_log, "DEFAULT_DIR", str(tmp_path / "comm"))


# ---- 비상정지 값 넣기 (ES-09): 실제 구독 콜백 → 받은 편지함 → _on_estop ----
# 노드는 /safety/estop 값을 받기 전에는 정지와 같이 goal을 보내지 않는다(규칙 2). goal을 기대하는 시험은
# estop_clear로 EStop(active=False)를 먼저 넣는다. 그래프로 도는 시험은 시험 세계가 LATCHED로 낸다
def send_estop(node, active, sec=1, drain=True, source="ADMIN"):
    from fleet_interfaces.msg import EStop
    topic = node.contract.name("estop")
    [sub] = [s for s in node.subscriptions if s.topic_name == topic]
    msg = EStop(active=bool(active), source=source)
    msg.stamp.sec = int(sec)
    sub.callback(msg)
    if drain:
        node._drain()


def estop_clear(node):
    send_estop(node, False)
