"""ROS와 fleet_interfaces(contract 1.10)가 없으면 노드 시험은 모으지 않는다."""
import sys
from importlib.util import find_spec
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

if find_spec("rclpy") is None or find_spec("fleet_interfaces") is None:
    collect_ignore_glob = ["test_node_*.py"]
