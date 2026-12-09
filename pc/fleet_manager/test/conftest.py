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
