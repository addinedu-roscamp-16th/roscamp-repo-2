"""비전 S3: 로봇 쪽 송출 스크립트 camera_tx.sh (ROS 없이 돈다, --print로 파이프라인만 본다)."""

import os
import re
import subprocess
from pathlib import Path

import pytest
from pode_vision.calib import ARM_CAMERA_PORTS, pipeline

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "camera_tx.sh"
REPO = Path(__file__).resolve().parents[3]


def run(*args, env=None):
    base = {k: v for k, v in os.environ.items() if k not in ("ROBOT_NS", "ROBOTS_FILE", "IPONIC_REPO")}
    base["HOME"] = "/nonexistent"   # ~/.iponic_env를 읽지 않게
    base.update(env or {})
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True,
                          env=base, timeout=20)


def test_script_syntax():
    assert subprocess.run(["bash", "-n", str(SCRIPT)]).returncode == 0


def test_print_gives_the_checked_send_pipeline():
    out = run("--print", "192.168.0.69", "4002")
    assert out.returncode == 0, out.stderr
    line = out.stdout.strip()
    # 실물에서 확인한 값: 640x480 15 fps, 하드웨어 인코더 1 Mbps · I 프레임 15, baseline 3.1
    assert line.startswith("libcamerasrc ! video/x-raw,width=640,height=480,framerate=15/1 ")
    assert "v4l2h264enc extra-controls=controls,video_bitrate=1000000,h264_i_frame_period=15" in line
    assert "video/x-h264,profile=(string)baseline,level=(string)3.1" in line
    assert "rtph264pay config-interval=1 pt=96" in line
    assert line.endswith("udpsink host=192.168.0.69 port=4002 sync=false")
    assert "x264enc" not in line.replace("v4l2h264enc", "")


def test_send_and_receive_pipelines_agree():
    """보내는 쪽(RTP H.264 pt 96, 640x480)과 camera_rx의 받는 파이프라인이 같은 형식이다."""
    send = run("--print", "10.0.0.5", "4001").stdout
    receive = pipeline(4001, 640, 480)
    assert "pt=96" in send and "payload=96" in receive
    assert "encoding-name=H264" in receive and "rtph264pay" in send
    assert "width=640,height=480" in send and "width=640,height=480" in receive
    assert re.search(r"port=4001\b", send) and "udpsrc port=4001 " in receive


def test_port_from_robots_yaml_and_robot_ns(tmp_path):
    robots = tmp_path / "robots.yaml"
    robots.write_text("pode1: {type: pode, udp_port: 4000, calibration: pode1.npz}\n"
                      "pode2: {type: pode, udp_port: 4001, calibration: pode2.npz}\n"
                      "arm_left: {type: arm, station: WORK, action: fill}\n")
    out = run("--print", "10.0.0.5", env={"ROBOT_NS": "pode2", "ROBOTS_FILE": str(robots)})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip().endswith("udpsink host=10.0.0.5 port=4001 sync=false")


def test_port_from_the_repo_robots_yaml():
    out = run("--print", "10.0.0.5", env={"ROBOT_NS": "pode3", "IPONIC_REPO": str(REPO)})
    assert out.returncode == 0, out.stderr
    assert "port=4002 " in out.stdout


@pytest.mark.parametrize("args, env", [
    ((), {}),                                                   # PC 주소 없음
    (("--print", "10.0.0.5"), {}),                              # 포트도 ROBOT_NS도 없음
    (("--print", "10.0.0.5"), {"ROBOT_NS": "pode1"}),           # robots.yaml 위치 없음
    (("--print", "10.0.0.5"), {"ROBOT_NS": "arm_left", "IPONIC_REPO": str(REPO)}),  # Pode 아님
    (("--print", "10.0.0.5"), {"ROBOT_NS": "pode9", "IPONIC_REPO": str(REPO)}),     # 없는 로봇
    (("--print", "10.0.0.5", "abc"), {}),                       # 숫자 아님
    (("--print", "10.0.0.5", "70000"), {}),                     # 범위 밖
])
def test_refuses_bad_input(args, env):
    out = run(*args, env=env)
    assert out.returncode != 0
    assert out.stdout == ""


@pytest.mark.parametrize("port", ARM_CAMERA_PORTS)
def test_refuses_arm_camera_ports(port):
    out = run("--print", "10.0.0.5", str(port))
    assert out.returncode != 0 and "arm camera port" in out.stderr
