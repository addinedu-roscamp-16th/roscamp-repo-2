# ---- 운영 모드 왕복 시험(S7): NORMAL → TEST → NORMAL을 N번 돌며 central이 매번 SYNCING을 내는지 센다 (7회차 TM) ----
#     python -m service_bridge.tools.switch_roundtrip --account 1 [--rounds 20] [--url http://localhost:8000]
# 돌고 있는 브리지의 웹 API로 전환을 요청하고, /central/state를 ROS로 지켜본다.
# 전환 요청을 보낸 뒤에 SYNCING을 한 번도 못 받은 전환이 "놓침"이다. 설계 5장 S7, 놓침 0이어야 한다.
# 시험 DB가 준비된 DEV 계정으로 돌린다. 시작 때 모드는 NORMAL이어야 한다.
# 종료 코드: 0 놓침 · 시간 초과 없음, 1 놓침 · 시간 초과 · 거절 있음, 2 사용법 오류.
from __future__ import annotations

import argparse
import sys
import threading
import time
import uuid

import rclpy
from fleet_core.common.contract import to_ros_qos
from fleet_interfaces.msg import CentralState
from rclpy.executors import SingleThreadedExecutor
from rclpy.node import Node

from service_bridge.tools.abort_trip import http_json
from service_bridge.tools.common import load_default_contract

# 순수 판정은 ROS 없는 모듈에 둔다(CI pytest가 ROS 없이 시험을 모음)
from service_bridge.tools.switch_roundtrip_judge import (
    confirm_syncing,
    directions,
    summary_line,
    switch_idle,
)

DEFAULT_URL = "http://localhost:8000"
POLL_SEC = 0.5


# ---- central 상태 지켜보기 ----
class CentralWatcher(Node):
    def __init__(self):
        super().__init__("switch_roundtrip")
        contract = load_default_contract()
        self.events: list[tuple[float, str]] = []
        self._lock = threading.Lock()
        self.create_subscription(CentralState, contract.name("central_state"), self._on_state,
                                 to_ros_qos(contract.qos("central_state")))

    def _on_state(self, msg: CentralState) -> None:
        with self._lock:
            self.events.append((time.monotonic(), msg.state))

    def snapshot(self) -> list[tuple[float, str]]:
        with self._lock:
            return list(self.events)


# ---- 한 번의 전환 ----
def run_switch(base: str, account: int, mode: str, watcher, timeout: float, grace: float = 2.0) -> tuple[str, str]:
    """전환 하나를 보내고 끝날 때까지 기다린다. (결과, 설명). 결과: OK · MISS · TIMEOUT · REJECTED."""
    since = time.monotonic()
    status, body = http_json(
        "POST", f"{base}/api/admin/system_mode", {"account_id": account, "mode": mode},
        {"Idempotency-Key": str(uuid.uuid4())}, timeout=10.0)
    if status != 202 or not isinstance(body, dict) or body.get("changed") is False:
        return "REJECTED", f"status={status} body={body}"
    deadline = since + timeout
    done = False
    while time.monotonic() < deadline:
        _, snap = http_json("GET", f"{base}/api/snapshot?view=admin&account_id={account}")
        if switch_idle(snap):
            done = True
            break
        time.sleep(POLL_SEC)
    took = time.monotonic() - since
    if not done:
        return "TIMEOUT", f"{timeout:g}초 안에 안 끝남"
    seen = confirm_syncing(watcher.snapshot, since, grace)
    took = time.monotonic() - since
    return ("OK" if seen else "MISS"), f"{took:.1f}초, SYNCING {'봄' if seen else '못 봄'}"


def main(args=None) -> int:
    p = argparse.ArgumentParser(description="운영 모드 왕복 시험(S7): central의 SYNCING 놓침 세기")
    p.add_argument("--account", type=int, required=True, help="DEV 계정의 account_id")
    p.add_argument("--rounds", type=int, default=20, help="왕복 횟수 (기본 20)")
    p.add_argument("--timeout", type=float, default=60.0, help="전환 하나가 끝나기를 기다리는 한도 초 (기본 60)")
    p.add_argument("--grace", type=float, default=2.0, help="끝난 뒤 SYNCING을 못 봤을 때 더 기다리는 초 (기본 2)")
    p.add_argument("--url", default=DEFAULT_URL, help=f"웹 주소 (기본 {DEFAULT_URL})")
    opts = p.parse_args(rclpy.utilities.remove_ros_args(args if args is not None else sys.argv)[1:])
    if opts.rounds < 1 or opts.timeout <= 0 or opts.grace < 0:
        p.error("--rounds는 1 이상, --timeout은 0보다 크고 --grace는 0 이상이어야 함")
    base = opts.url.rstrip("/")
    rclpy.init()
    watcher = CentralWatcher()
    executor = SingleThreadedExecutor()
    executor.add_node(watcher)
    thread = threading.Thread(target=executor.spin, daemon=True)
    thread.start()
    bad = 0
    finished = 0
    interrupted = False
    try:
        time.sleep(1.0)  # LATCHED라 구독하면 현재 값이 온다. 그 값이 "전환 전"으로 잡히지 않도록 잠깐 둔다
        for i, mode in enumerate(directions(opts.rounds), 1):
            result, note = run_switch(base, opts.account, mode, watcher, opts.timeout, opts.grace)
            finished += 1
            print(f"{i:>3}/{opts.rounds * 2} → {mode:<6} {result:<8} {note}", flush=True)
            if result != "OK":
                bad += 1
            if result in ("REJECTED", "TIMEOUT"):
                print("# 전환이 끝나지 않았거나 거절되어 멈춥니다", file=sys.stderr)
                break
    except KeyboardInterrupt:
        interrupted = True
    finally:
        executor.shutdown()
        watcher.destroy_node()
        rclpy.try_shutdown()
    text, code = summary_line(opts.rounds * 2, finished, bad, interrupted)
    print(text, flush=True)
    return code


if __name__ == "__main__":
    sys.exit(main())
