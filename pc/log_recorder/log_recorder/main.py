"""기록 노드 실행: python -m log_recorder.main  (IPONIC_LOGDB_DSN=service=ifp_log)

설정 · DSN 검사는 모두 rclpy를 켜기 전에 하고, 틀리면 이유를 stderr로 알리고 코드 2로 끝낸다.
"""
import argparse
import logging
import os
import sys
import uuid
from pathlib import Path

import psycopg
from ament_index_python.packages import PackageNotFoundError, get_package_share_directory
from fleet_core.common.contract import load_contract

from .buffer import RowBuffer
from .config import ConfigError, TopicSpec, load_config
from .writer import LogWriter

DSN_ENV = "IPONIC_LOGDB_DSN"
DSN_HELP = f"{DSN_ENV}가 없습니다. 예: {DSN_ENV}=service=ifp_log python -m log_recorder.main"


def _parse(argv):
    import rclpy.utilities

    args = rclpy.utilities.remove_ros_args(argv)[1:]
    p = argparse.ArgumentParser(prog="log_recorder")
    p.add_argument("--config", default=None)
    p.add_argument("--contract", default=None)
    ns = p.parse_args(args)
    if ns.config is None:
        try:
            ns.config = get_package_share_directory("log_recorder") + "/config/topics.yaml"
        except PackageNotFoundError:  # 설치 없이 소스에서 실행
            ns.config = str(Path(__file__).resolve().parents[1] / "config" / "topics.yaml")
    if ns.contract is None:
        ns.contract = get_package_share_directory("fleet_interfaces") + "/contract.yaml"
    return ns


def _fail(msg: str) -> int:
    print(msg, file=sys.stderr)
    return 2


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    argv = list(sys.argv if argv is None else ["log_recorder", *argv])
    ns = _parse(argv)
    try:
        contract = load_contract(ns.contract)
        specs = load_config(ns.config, contract)
    except (ConfigError, OSError) as exc:
        return _fail(f"설정 오류: {exc}")

    dsn = os.environ.get(DSN_ENV)
    if not dsn:
        return _fail(DSN_HELP)

    run_id = uuid.uuid4()
    buf = RowBuffer()
    try:
        writer = LogWriter(
            dsn, buf, run_id,
            config_summary={"topics": len(specs), "names": [s.name for s in specs],
                            "state": [s.name for s in specs if s.state], "run_id": str(run_id)},
        )
    except psycopg.ProgrammingError as exc:
        return _fail(f"{DSN_ENV} 값(DSN)이 잘못되었습니다: {exc}")

    mode_topic = TopicSpec(contract.name("system_mode"), contract.type("system_mode"),
                           contract.qos("system_mode"), "system_mode", False, None)

    import rclpy
    from rclpy.executors import ExternalShutdownException, SingleThreadedExecutor

    from .node import LogRecorderNode

    rclpy.init(args=argv)
    node = ex = None
    try:
        node = LogRecorderNode(specs, buf, mode_topic)
        ex = SingleThreadedExecutor()
        ex.add_node(node)
        writer.start()
        node.get_logger().info(f"기록을 시작합니다: 토픽 {len(specs)}개, run_id={run_id}")
        try:
            ex.spin()
        except (KeyboardInterrupt, ExternalShutdownException):
            pass
    finally:
        writer.stop()
        if ex is not None:
            ex.shutdown()
        if node is not None:
            node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
