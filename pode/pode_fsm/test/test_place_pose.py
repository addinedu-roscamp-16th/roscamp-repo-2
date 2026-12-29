"""tools/real_pode/place_pose.py의 자리 좌표와 통과 판정. ROS 없이 돈다."""
import importlib.util
import math
from pathlib import Path

import pytest

pytest.importorskip("fleet_core")
TOOL = Path(__file__).resolve().parents[3] / "tools" / "real_pode" / "place_pose.py"
spec = importlib.util.spec_from_file_location("place_pose", TOOL)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def test_a_slot_comes_from_the_fleet_map_facing_north():
    assert tool.slot_pose("P-2") == pytest.approx((0.38, 0.103, math.pi / 2), abs=1e-3)
    with pytest.raises(SystemExit, match="P-1"):
        tool.slot_pose("E-1")


@pytest.mark.parametrize("dx, dyaw_deg, ok", [
    (0.0, 0.0, True), (0.029, 4.9, True), (0.031, 0.0, False), (0.0, 5.1, False),
    (0.0, 359.0, True)])
def test_it_passes_within_three_centimetres_and_five_degrees(dx, dyaw_deg, ok):
    want = (0.38, 0.103, math.pi / 2)
    got = (want[0] + dx, want[1], want[2] + math.radians(dyaw_deg))
    assert tool.judge(want, got)[2] is ok
