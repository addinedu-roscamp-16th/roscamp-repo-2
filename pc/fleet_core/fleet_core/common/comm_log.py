# ---- 서비스 호출 통신 로그: 줄 만들기 (배경: 설계안 reports/ 사본 3-2 ~ 3-4, 칸 · 값은 service_bridge/README.md) ----
# 표준 라이브러리만 쓴다(rclpy · fleet_interfaces 없음). ts는 벽시계, ms는 monotonic 차이.
from __future__ import annotations

import json
import os
import queue
import socket
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

V = 1
DEFAULT_DIR = "~/iponic_logs/comm"
QUEUE_MAX = 10_000
REASON_MAX = 200
LOST_MIN_S = 120.0
SWEEP_S = 10.0
WARN_EVERY_S = 60.0
# 답을 못 받은 호출의 셈을 이 개수까지만 들고 있는다(오래된 키부터 지움)
ATTEMPTS_MAX = 10_000


@dataclass
class _Pending:
    key: tuple          # (name, target, ref)
    wall: float
    mono: float
    up_s: float
    mode: str
    attempt: int
    limit_ms: int


def _iso(wall: float) -> str:
    return datetime.fromtimestamp(wall, timezone.utc).isoformat(timespec="milliseconds")


class CommLog:
    def __init__(self, node, mode: Callable[[], str], boot_id: str | None = None, *,
                 wall: Callable[[], float] = time.time,
                 mono: Callable[[], float] = time.monotonic,
                 sink=None, thread: bool = True) -> None:
        self._node = node
        self._mode = mode
        self._wall = wall
        self._mono = mono
        self._sink = sink
        self._thread = thread
        self._lock = threading.Lock()
        self._open: dict = {}
        self._attempts: dict[tuple, int] = {}
        self._ready: dict[tuple, bool] = {}
        self._seq = 0
        self.dropped_lines = 0
        self.path: str | None = None
        self._q: queue.Queue | None = None
        self._writer: threading.Thread | None = None
        self._file = None
        self._write_failed = False
        self._bad_warned = False
        self._last_warn = float("-inf")
        self._closed = False
        self._host = socket.gethostname()
        self._node_name = node.get_name()
        self.boot_id = boot_id or uuid.uuid4().hex[:12]
        self._start_mono = mono()
        # 파라미터는 한 번만 읽는다. 이미 선언돼 있으면 다시 선언하지 않는다
        # (DEFAULT_DIR은 시험이 바꿀 수 있어 부를 때 읽는다)
        if not node.has_parameter("comm_log"):
            node.declare_parameter("comm_log", True)
        if not node.has_parameter("comm_log_dir"):
            node.declare_parameter("comm_log_dir", DEFAULT_DIR)
        self.enabled = bool(node.get_parameter("comm_log").value)
        self.dir = os.path.expanduser(str(node.get_parameter("comm_log_dir").value))
        if not self.enabled:
            node.get_logger().warning("comm log off (comm_log=false)")
            return
        if sink is None:
            self.path = os.path.join(
                self.dir, f"{self._host}_{self._node_name}_{self.boot_id}.jsonl")
        if thread:
            self._q = queue.Queue(maxsize=QUEUE_MAX)
            self._writer = threading.Thread(target=self._run, name="comm_log_writer",
                                            daemon=True)
            self._writer.start()
        with self._lock:
            self._emit({
                "v": V, "seq": 0, "kind": "header", "host": self._host,
                "node": self._node_name, "boot_id": self.boot_id,
                "ros_domain_id": os.environ.get("ROS_DOMAIN_ID", ""),
                "discovery_server": os.environ.get("ROS_DISCOVERY_SERVER", ""),
                "ts": _iso(wall()),
            })

    # ---- 줄 내보내기: 부르는 쪽은 대기열에 넣기만 한다(파일 쓰기는 쓰기 스레드에서만) ----
    def _emit(self, line: dict) -> None:
        if self._q is None:
            self._write(line)       # thread=False: 시험용 동기 쓰기
            return
        try:
            self._q.put_nowait(line)
        except queue.Full:
            self.dropped_lines += 1
            self._warn_throttled(f"comm log queue full: dropped {self.dropped_lines} lines")

    def _warn_throttled(self, msg: str) -> None:
        now = self._mono()
        if now - self._last_warn >= WARN_EVERY_S:
            self._last_warn = now
            self._node.get_logger().warning(msg)

    def _write(self, line: dict) -> None:
        if self._sink is not None:
            try:
                self._sink.append(line)
            except Exception as e:
                self._bad_line(e)
            return
        if self._write_failed:
            self.dropped_lines += 1
            return
        try:
            data = (json.dumps(line, ensure_ascii=False) + "\n").encode("utf-8")
        except (TypeError, ValueError) as e:
            self._bad_line(e)       # 이 줄만 버린다. 뒤 줄은 계속 쓴다
            return
        try:
            if self._file is None:
                os.makedirs(self.dir, exist_ok=True)
                self._file = open(self.path, "ab")
            self._file.write(data)
            self._file.flush()
        except OSError as e:
            self._write_failed = True
            self.dropped_lines += 1
            self._node.get_logger().warning(f"comm log write failed: {e!r}")

    def _bad_line(self, e: Exception) -> None:
        self.dropped_lines += 1
        if not self._bad_warned:
            self._bad_warned = True
            self._node.get_logger().warning(f"comm log bad line dropped: {e!r}")

    def _run(self) -> None:
        q = self._q
        next_sweep = self._mono() + SWEEP_S
        while True:
            try:
                line = q.get(timeout=SWEEP_S)
            except queue.Empty:
                line = None
            if line is not None:
                try:
                    self._write(line)
                except Exception:
                    self.dropped_lines += 1     # 쓰기 스레드는 어떤 줄 때문에도 죽지 않는다
            if self._mono() >= next_sweep:
                next_sweep = self._mono() + SWEEP_S
                try:
                    self.sweep()
                except Exception:
                    pass
            if self._closed and q.empty():
                return

    def _line(self, p: _Pending, phase: str, result: str, reason: str, ms) -> dict:
        self._seq += 1
        name, target, ref = p.key
        return {
            "v": V, "ts": _iso(p.wall), "seq": self._seq, "host": self._host,
            "node": self._node_name, "boot_id": self.boot_id, "up_s": p.up_s,
            "system_mode": p.mode, "kind": "srv", "side": "client", "name": name,
            "target": target, "ref": ref, "attempt": p.attempt, "phase": phase,
            "result": result, "reason": str(reason or "")[:REASON_MAX], "ms": ms,
            "limit_ms": p.limit_ms,
        }

    def _mode_now(self) -> str:
        try:
            return str(self._mode())
        except Exception:
            return "UNKNOWN"

    # ---- 부르는 쪽 ----
    def sent(self, future, name: str, target: str = "", ref: str = "", limit_ms: int = 0) -> None:
        if not self.enabled:
            return
        key = (name, target, ref)
        mode = self._mode_now()     # 사용자 함수는 락 밖에서 부른다
        with self._lock:
            n = self._attempts.pop(key, 0) + 1
            self._attempts[key] = n      # 넣은 순서를 새로 해 오래된 키가 앞에 오게 함
            while len(self._attempts) > ATTEMPTS_MAX:
                del self._attempts[next(iter(self._attempts))]
            now_mono = self._mono()
            self._open[future] = _Pending(key, self._wall(), now_mono,
                                          round(now_mono - self._start_mono, 3),
                                          mode, n, limit_ms)
        future.add_done_callback(self._on_done)

    def _on_done(self, future) -> None:
        try:
            self._on_done_inner(future)
        except Exception:
            # 로그 때문에 부른 쪽 실행기 스레드가 죽으면 안 된다. 잃은 줄은 세어 둔다
            with self._lock:
                self.dropped_lines += 1

    def _on_done_inner(self, future) -> None:
        with self._lock:
            p = self._open.pop(future, None)
            if p is None:
                return
            ms = round((self._mono() - p.mono) * 1000.0, 3)
            if future.cancelled():
                self._emit(self._line(p, "answer", "ERROR", "cancelled", ms))
                return
            try:
                res = future.result()
            except Exception as exc:
                self._emit(self._line(p, "answer", "ERROR", f"{type(exc).__name__}: {exc}", ms))
                return
            accepted = getattr(res, "accepted", True)
            result = "OK" if accepted else "REJECTED"
            self._attempts.pop(p.key, None)
            self._emit(self._line(p, "answer", result, getattr(res, "reason", "") or "", ms))

    def dropped(self, future, result: str) -> None:
        if not self.enabled:
            return
        with self._lock:
            p = self._open.pop(future, None)
            if p is None:
                return
            ms = round((self._mono() - p.mono) * 1000.0, 3)
            self._emit(self._line(p, "drop", result, "", ms))

    def ready(self, client, name: str, target: str = "") -> bool:
        ok = bool(client.service_is_ready())
        if not self.enabled:
            return ok
        key = (name, target)
        mode = self._mode_now() if not ok else ""
        with self._lock:
            before = self._ready.get(key)
            self._ready[key] = ok
            if not ok and before is not False:
                p = _Pending((name, target, ""), self._wall(), self._mono(),
                             round(self._mono() - self._start_mono, 3),
                             mode, None, 0)
                self._emit(self._line(p, "ready", "NOT_READY", "", None))
        return ok

    def sweep(self) -> int:
        """버린다는 알림 없이 오래 열린 줄을 LOST로 닫는다. 쓴 줄 수를 돌려준다."""
        if not self.enabled:
            return 0
        n = 0
        with self._lock:
            now = self._mono()
            for fut, p in list(self._open.items()):
                if now - p.mono >= max(p.limit_ms / 1000.0 * 10.0, LOST_MIN_S):
                    del self._open[fut]
                    self._emit(self._line(p, "drop", "LOST", "", None))
                    n += 1
        return n

    def close(self) -> None:
        """대기열을 다 쓰고 스레드를 멈춘다. 두 번 불러도 된다."""
        if self._closed:
            return
        self._closed = True
        if self._writer is not None:
            try:
                self._q.put_nowait(None)     # 깨우기용. 가득 차 있으면 이미 깨어 있다
            except queue.Full:
                pass
            self._writer.join(timeout=2.0)
        f, self._file = self._file, None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


class _NullCommLog:
    enabled = False
    boot_id = ""
    path = None
    dropped_lines = 0

    def sent(self, future, name, target="", ref="", limit_ms=0) -> None:
        pass

    def dropped(self, future, result) -> None:
        pass

    def ready(self, client, name, target="") -> bool:
        return client.service_is_ready()

    def sweep(self) -> int:
        return 0

    def close(self) -> None:
        pass


NULL_COMM_LOG = _NullCommLog()
