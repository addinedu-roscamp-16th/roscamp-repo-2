"""볼트 거르기와 LiDAR 회피 노드: 로봇(real_pode.launch.py)과 PC(avoid_pc.launch.py)가 같이 쓴다."""
from pathlib import Path

from ament_index_python.packages import get_package_share_directory
from launch.actions import ExecuteProcess, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource

HERE = Path(__file__).resolve().parent
# 볼트 거르기(팀원 코드 podeamr, 고치지 않음): 로봇에는 deploy.sh가 이 폴더로, PC에서는 저장소 자리를 쓴다
BOLT_FILTER = "lidar_filtered_pub.py"
AVOID_HOSTS = ("robot", "pc")


def bolt_filter_path() -> Path:
    for path in (HERE / BOLT_FILTER, HERE.parents[1] / "pode" / "podeamr" / BOLT_FILTER):
        if path.is_file():
            return path
    raise FileNotFoundError(f"{BOLT_FILTER} not found next to the launch file; run deploy.sh again")


def avoidance_nodes(ns: str, drive: bool) -> list:
    return [
        ExecuteProcess(cmd=["python3", str(bolt_filter_path()), "--ros-args",
                            "-r", f"__ns:=/{ns}", "-r", f"/scan:=/{ns}/scan",
                            "-r", f"/scan_filtered:=/{ns}/scan_filtered"],
                       name="bolt_filter", output="screen"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(str(Path(get_package_share_directory("pode_avoidance"))
                                              / "launch" / "lidar_avoidance.launch.py")),
            launch_arguments={"namespace": ns, "use_sim_time": "false",
                              "enable_motion": "1" if drive else "0",
                              "external_selector_ready": "true" if drive else "false",
                              # 허가 영역 검사가 아직 없다: drive는 사람을 비운 시험장에서만 쓴다
                              "isolated_zone_approved": "1" if drive else "0",
                              "scan_topic": "scan_filtered"}.items()),
    ]
