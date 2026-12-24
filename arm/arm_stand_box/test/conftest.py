"""노드 시험은 ROS와 fleet_interfaces가 있을 때만 모은다."""
import sys
from importlib.util import find_spec
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path += [str(HERE), str(HERE.parents[1] / "phony" / "test")]     # phony: 교환과 겹칠 때의 시험에만 씀

collect_ignore = []
if find_spec("rclpy") is None or find_spec("fleet_interfaces") is None:
    collect_ignore = ["test_node.py", "test_stand_state.py", "test_with_phony.py", "test_fleet_sim.py"]
