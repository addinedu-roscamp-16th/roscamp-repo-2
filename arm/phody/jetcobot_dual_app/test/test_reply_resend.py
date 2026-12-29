"""12-23 user: a lost MoveIt reply is asked once more after REPLY_WAIT_S (1.5 s)."""
import importlib.util
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

SCRIPTS = Path(__file__).resolve().parents[1] / 'scripts'


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class Future:
    def __init__(self, reply=None):
        self.reply, self.cancelled = reply, False

    def done(self):
        return self.reply is not None

    def result(self):
        return self.reply

    def cancel(self):
        self.cancelled = True


class Client:
    """Loses the replies whose call number is in `lost`."""
    def __init__(self, reply, lost=()):
        self.reply, self.lost, self.calls = reply, set(lost), []

    def wait_for_service(self, timeout_sec):
        return True

    def call_async(self, request):
        self.calls.append(Future(None if len(self.calls) in self.lost else self.reply))
        return self.calls[-1]


class PeerMarginResendTests(unittest.TestCase):
    def setUp(self):
        self.m = load('mp_coord_resend', SCRIPTS / 'moveit_pick' / 'dual_arm_coordinator_real.py')
        self.wait_s, self.m.REPLY_WAIT_S = self.m.REPLY_WAIT_S, .02
        self.goal = {f'{s}_{i}_Joint': 0. for s in ('left', 'right') for i in range(1, 7)}

    def coord(self, client):
        coord = self.m.DualArmCoordinator.__new__(self.m.DualArmCoordinator)
        coord.validity, coord.stop, coord.spin = client, False, lambda: None
        coord.robot_state = lambda values: __import__('moveit_msgs.msg', fromlist=['x']).RobotState()
        return coord

    def test_wait_is_1_5_s(self):
        self.assertEqual(self.wait_s, 1.5)

    def test_no_loss_no_resend(self):
        client = Client(SimpleNamespace(contacts=[]))
        self.assertIsNone(self.coord(client).peer_margin_contact('right', self.goal))
        self.assertEqual(len(client.calls), 64)

    def test_only_lost_replies_are_resent(self):
        client = Client(SimpleNamespace(contacts=[]), lost=(2, 5))
        self.assertIsNone(self.coord(client).peer_margin_contact('right', self.goal))
        self.assertEqual(len(client.calls), 66)
        self.assertTrue(client.calls[2].cancelled and client.calls[5].cancelled)

    def test_contact_in_a_resent_reply_is_found(self):
        hit = SimpleNamespace(contacts=[SimpleNamespace(contact_body_1='left_gripper_left1',
                                                        contact_body_2='right_gripper_left1')])
        client = Client(hit, lost=range(8))
        self.assertEqual(self.coord(client).peer_margin_contact('right', self.goal),
                         ('left_gripper_left1', 'right_gripper_left1'))

    def test_stop_while_waiting(self):
        coord = self.coord(Client(None, lost=range(99)))
        coord.stop = True
        with self.assertRaises(self.m.StopRequested):
            coord.peer_margin_contact('right', self.goal)


class NamedGoalsResendTests(unittest.TestCase):
    XML = ''.join(f'<group_state name="see_center" group="arm_{s}">'
                  f'<joint name="{s}_1_Joint" value="0.5"/></group_state>' for s in ('left', 'right'))

    def setUp(self):
        path = str(SCRIPTS / 'right_place_trial')
        saved, saved_path = sys.modules.pop('dual_arm_coordinator_real', None), list(sys.path)
        sys.path.insert(0, path)
        try:
            self.crc = load('crc_resend', SCRIPTS / 'right_place_trial' / 'coordinated_right_case.py')
        finally:
            sys.path[:] = saved_path
            sys.modules.pop('dual_arm_coordinator_real', None)
            if saved is not None:
                sys.modules['dual_arm_coordinator_real'] = saved

    def run_with(self, lost):
        reply = SimpleNamespace(values=[SimpleNamespace(string_value=f'<robot>{self.XML}</robot>')])
        client, waits = Client(reply, lost), []

        def wait(future, timeout):
            waits.append(timeout)
            if not future.done():
                raise RuntimeError(f'ROS service/action timed out after {timeout:g} s (x:1)')
            return future.result()
        coord = SimpleNamespace(node=SimpleNamespace(create_client=lambda *a: client), wait=wait)
        return coord, waits

    def test_first_reply_lost(self):
        coord, waits = self.run_with({0})
        self.assertEqual(self.crc.named_goals(coord, 'see_center')['left'], {'left_1_Joint': 0.5})
        self.assertEqual(waits, [1.5, 8.0])

    def test_both_lost_raises(self):
        coord, waits = self.run_with({0, 1})
        with self.assertRaises(RuntimeError):
            self.crc.named_goals(coord, 'see_center')
        self.assertEqual(waits, [1.5, 8.0])


if __name__ == '__main__':
    unittest.main()
