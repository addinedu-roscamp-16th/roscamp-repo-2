"""12-16: pose_joint_goal reuses one IK client per node (no new client right before the call)."""
import unittest
from types import SimpleNamespace

from joint_goal import IK_SERVICE, pose_joint_goal


class FakeNode:
    def __init__(self):
        self.made = []

    def create_client(self, srv_type, name):
        self.made.append(name)
        return SimpleNamespace(wait_for_service=lambda timeout_sec: True,
                               call_async=lambda request: request)

    def destroy_client(self, client):
        raise AssertionError('the cached IK client must not be destroyed')


def no_solution(future, timeout):
    return SimpleNamespace(error_code=SimpleNamespace(val=-31))


class PoseJointGoalClientTests(unittest.TestCase):
    def test_one_ik_client_per_node(self):
        node = FakeNode()
        state = {'left_1_Joint': 0.0}
        for _ in range(3):
            self.assertIsNone(pose_joint_goal(node, no_solution, state, 'left',
                                              (0.1, 0.0, 0.1), (0.0, 0.0, 0.0, 1.0)))
        self.assertEqual(node.made, [IK_SERVICE])
