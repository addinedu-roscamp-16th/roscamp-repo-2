"""fakes.launch.py · pc.launch.py: 가짜 출고 팔의 stand_box를 끄는 인자 fake_stand_box.

RL 운영에서는 실물 세우기 노드(arm_stand_box)가 /arm_ship/stand_box · stand_state를 열므로 가짜 출고 팔은
열지 않아야 한다. 설치된 launch 파일을 읽는다(colcon build 뒤). 설치본이 없으면 건너뛴다.
"""
import pytest

pytest.importorskip("launch_ros")

from test_launch_estop import ARGS, nodes_for, pc_include_arguments  # noqa: E402


def test_the_fake_ship_arm_opens_stand_box_by_default():
    assert nodes_for(ARGS)["fake_arm_ship"]["stand_box_enabled"] is True


def test_fake_stand_box_false_keeps_the_fake_ship_arm_off_stand_box():
    params = nodes_for({**ARGS, "fake_stand_box": "false"})["fake_arm_ship"]
    assert params["stand_box_enabled"] is False
    assert params["arm_id"] == "arm_ship"


def test_pc_launch_forwards_fake_stand_box_with_the_same_default():
    assert pc_include_arguments({})["fake_stand_box"] == "true"
    assert pc_include_arguments({"fake_stand_box": "false"})["fake_stand_box"] == "false"
