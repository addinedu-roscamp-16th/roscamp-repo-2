"""aruco_probe는 측정 전용이다: 발행자를 만들지 않는다(바퀴 명령 금지)."""
import ast
from pathlib import Path

import numpy as np

SOURCE = Path(__file__).resolve().parents[1] / "pode_dock" / "aruco_probe.py"


def test_probe_publishes_nothing():
    tree = ast.parse(SOURCE.read_text(encoding="utf-8"))
    calls = {n.func.attr for n in ast.walk(tree)
             if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)}
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)}
    assert "create_publisher" not in calls
    assert "Twist" not in names and "cmd_vel" not in SOURCE.read_text(encoding="utf-8")


def test_image_to_bgr_handles_row_padding():
    import pytest
    pytest.importorskip("rclpy")
    from pode_dock.aruco_probe import image_to_bgr
    from sensor_msgs.msg import Image

    h, w = 2, 3
    frame = np.arange(h * w * 3, dtype=np.uint8).reshape(h, w, 3)
    msg = Image(height=h, width=w, encoding="bgr8", step=w * 3 + 2)
    padded = np.zeros((h, w * 3 + 2), np.uint8)
    padded[:, : w * 3] = frame.reshape(h, w * 3)
    msg.data = padded.tobytes()
    assert np.array_equal(image_to_bgr(msg), frame)
    msg.encoding = "rgb8"
    assert image_to_bgr(msg) is None
