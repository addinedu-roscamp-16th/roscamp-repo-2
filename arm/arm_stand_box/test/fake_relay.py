"""가짜 로봇 중계를 실제 프로세스로 띄운다. 포트는 늘 빈 포트를 새로 받는다.

이 PC의 5098 · 5099번에는 실물로 이어지는 프로그램이 떠 있을 수 있으므로 시험에서 쓰지 않는다.
"""
import json
import re
import signal
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

RELAY = Path(__file__).resolve().parents[1] / "pi" / "jetcobot_relay.py"


class FakeRelay:
    def __init__(self, *options):
        self.process = subprocess.Popen(
            [sys.executable, "-u", str(RELAY), "--dry-run", "--port", "0", *options],
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        first = self.process.stdout.readline()
        found = re.match(r"relay listening 127\.0\.0\.1:(\d+) dry_run=True", first)
        assert found, first
        self.port = int(found.group(1))
        self.output = []
        threading.Thread(target=lambda: self.output.extend(self.process.stdout),
                         daemon=True).start()

    def state(self):
        """→ {"angles", "moving", "log"}. 다른 연결이 끝난 뒤에만 답이 온다."""
        with socket.create_connection(("127.0.0.1", self.port), timeout=5) as sock:
            sock.sendall(b'{"id": 1, "cmd": "dry_state"}\n')
            return json.loads(sock.makefile().readline())

    def freeze(self):
        self.process.send_signal(signal.SIGSTOP)

    def thaw(self):
        self.process.send_signal(signal.SIGCONT)

    def close(self):
        self.process.kill()
        self.process.wait()


class Link:
    """PC와 중계 사이에 끼우는 통로. cut()으로 연결을 끊는다(망 끊김 흉내)."""

    def __init__(self, port):
        self.target = port
        self.server = socket.create_server(("127.0.0.1", 0))
        self.port = self.server.getsockname()[1]
        self.sockets = []
        threading.Thread(target=self._accept, daemon=True).start()

    def _accept(self):
        try:
            near, _ = self.server.accept()
        except OSError:
            return
        far = socket.create_connection(("127.0.0.1", self.target))
        self.sockets = [near, far]
        for a, b in ((near, far), (far, near)):
            threading.Thread(target=self._copy, args=(a, b), daemon=True).start()

    @staticmethod
    def _copy(a, b):
        try:
            while data := a.recv(65536):
                b.sendall(data)
        except OSError:
            pass

    def cut(self):
        for sock in self.sockets:
            sock.shutdown(socket.SHUT_RDWR)
            sock.close()

    def close(self):
        self.server.close()


def wait_until(condition, timeout_s=10.0):
    deadline = time.monotonic() + timeout_s
    while not condition():
        assert time.monotonic() < deadline, "condition not met in time"
        time.sleep(0.01)
