"""ROS 없이 도는 계산 (비전 문서 4.1 · 4.2 · 4.3).

- `.npz` 캘리브레이션 → CameraInfo 칸 값
- 로봇 표 읽기와 검사 (포트 겹침, 로봇팔 포트, 없는 로봇). 표의 원본은 저장소 루트 `config/robots.yaml`
- GStreamer 받기 파이프라인 문자열
- 기본 캘리브레이션 경로
"""

import os

import numpy as np

# 로봇팔 카메라 3대가 쓰는 포트(2026-12-09 배정). Pode는 이 포트를 받지 않는다(비전 문서 2.6).
ARM_CAMERA_PORTS = (5001, 5002, 5003)

DISTORTION_MODEL = "plumb_bob"


class TableError(ValueError):
    """로봇 표나 포트가 잘못됨."""


def camera_info_values(npz_path, width, height):
    """`.npz`의 `camera_matrix`(3×3) · `dist_coeffs`로 CameraInfo 칸 값을 만든다.

    p는 K에 0 열을 붙인 3×4, r은 단위 행렬이다.
    """
    with np.load(npz_path) as data:
        k = np.asarray(data["camera_matrix"], dtype=float)
        d = np.asarray(data["dist_coeffs"], dtype=float).ravel()
    if k.shape != (3, 3):
        raise ValueError(f"camera_matrix must be 3x3, got {k.shape} in {npz_path}")
    p = np.hstack([k, np.zeros((3, 1))])
    return {
        "width": int(width),
        "height": int(height),
        "distortion_model": DISTORTION_MODEL,
        "k": [float(v) for v in k.ravel()],
        "d": [float(v) for v in d],
        "r": [1.0, 0.0, 0.0, 0.0, 1.0, 0.0, 0.0, 0.0, 1.0],
        "p": [float(v) for v in p.ravel()],
    }


def check_port(port):
    """Pode 카메라 포트로 쓸 수 있는지 본다. 잘못되면 TableError."""
    if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
        raise TableError(f"udp_port must be an integer 1..65535, got {port!r}")
    if port in ARM_CAMERA_PORTS:
        raise TableError(
            f"udp_port {port} is an arm camera port {ARM_CAMERA_PORTS}; Pode must not use it"
        )
    return port


def check_robot_table(table):
    """로봇 표를 검사해 `{name: port}`를 돌려준다.

    표 모양: `{"robots": {name: {"udp_port": n, "calibration": f}}}`
    """
    robots = (table or {}).get("robots")
    if not isinstance(robots, dict) or not robots:
        raise TableError("robot table has no 'robots' entries")
    owner = {}
    for name, row in robots.items():
        if not isinstance(row, dict) or "udp_port" not in row:
            raise TableError(f"robot {name!r} has no udp_port")
        port = check_port(row["udp_port"])
        if port in owner:
            raise TableError(f"udp_port {port} is used by both {owner[port]!r} and {name!r}")
        owner[port] = name
    return {name: owner_port for owner_port, name in owner.items()}


def robot_port(table, robot):
    """표에서 로봇의 포트를 찾는다. 표가 잘못됐거나 로봇이 없으면 TableError."""
    ports = check_robot_table(table)
    if robot not in ports:
        raise TableError(f"robot {robot!r} is not in the robot table {sorted(ports)}")
    return ports[robot]


def pode_camera_table(robots):
    """저장소 루트 `config/robots.yaml`(로봇 이름 원본, 개발 규칙)에서 Pode 카메라 표를 만든다.

    그 파일은 `{name: {type: pode, udp_port: n, calibration: f}, ...}`처럼 로봇이 맨 위에 있다.
    `type: pode`인 로봇만 골라 `check_robot_table`과 같은 모양(`{"robots": {...}}`)으로 돌려준다.
    포트 · 겹침 검사는 `check_robot_table`이 한다.
    """
    if not isinstance(robots, dict) or not robots:
        raise TableError("robots.yaml is empty or not a mapping")
    podes = {}
    for name, row in robots.items():
        if not isinstance(row, dict) or row.get("type") != "pode":
            continue
        if "udp_port" not in row or "calibration" not in row:
            raise TableError(f"robot {name!r} in robots.yaml needs udp_port and calibration")
        calibration = row["calibration"]
        if not isinstance(calibration, str) or not calibration or os.sep in calibration:
            raise TableError(f"robot {name!r}: calibration must be a file name in calib/, "
                             f"got {calibration!r}")
        podes[name] = {"udp_port": row["udp_port"], "calibration": calibration}
    table = {"robots": podes}
    check_robot_table(table)
    return table


def robot_camera(table, robot, share_dir):
    """표에서 로봇의 (포트, 캘리브레이션 파일 경로)를 찾는다. 없는 로봇이면 TableError."""
    port = robot_port(table, robot)
    name = table["robots"][robot]["calibration"]
    return port, os.path.join(share_dir, "calib", name)


def load_robot_table(path):
    import yaml

    with open(path, encoding="utf-8") as f:
        return yaml.safe_load(f)


def pipeline(udp_port, width, height):
    """비전 문서 4.2의 받기 파이프라인.

    `reuse=false`로 같은 포트를 두 프로그램이 받지 못하게 한다(2.6).
    """
    return (
        f"udpsrc port={int(udp_port)} reuse=false "
        'caps="application/x-rtp,media=video,encoding-name=H264,payload=96" ! '
        "rtph264depay ! h264parse ! avdec_h264 ! videoconvert ! "
        f"video/x-raw,format=BGR,width={int(width)},height={int(height)} ! "
        "appsink max-buffers=1 drop=true sync=false"
    )


def default_calibration_path(share_dir, robot):
    return os.path.join(share_dir, "calib", f"{robot}.npz")


def calibration_path(calibration_file, share_dir, robot):
    """`calibration_file`이 비면 `share/pode_vision/calib/<robot>.npz`를 쓴다."""
    if calibration_file:
        return calibration_file
    return default_calibration_path(share_dir, robot)
