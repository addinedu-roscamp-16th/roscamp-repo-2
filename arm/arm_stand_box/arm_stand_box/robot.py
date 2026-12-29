# ---- Pi 중계(pi/jetcobot_relay.py)에 붙는 쪽 ----
import json
import socket
import time


class RobotError(Exception):
    """중계가 거절했거나 응답하지 않음."""


class Robot:
    def __init__(self, host, port, timeout_s=2.0):
        try:
            self._sock = socket.create_connection((host, port), timeout=timeout_s)
        except OSError as exc:
            raise RobotError(f"connect failed: {exc}") from exc
        self._timeout_s = timeout_s
        self._buffer = b""
        self._id = 0

    def call(self, command, **values):
        """응답을 timeout_s까지 기다린다. 앞 요청의 늦은 응답은 번호로 걸러 버린다."""
        self._id += 1
        deadline = time.monotonic() + self._timeout_s
        try:
            self._sock.settimeout(self._timeout_s)
            self._sock.sendall(
                (json.dumps({"id": self._id, "cmd": command, **values}) + "\n").encode())
            while True:
                while b"\n" not in self._buffer:
                    left = deadline - time.monotonic()
                    if left <= 0:
                        raise TimeoutError("no reply")
                    self._sock.settimeout(left)
                    data = self._sock.recv(65536)
                    if not data:
                        raise ConnectionError("relay closed the connection")
                    self._buffer += data
                line, self._buffer = self._buffer.split(b"\n", 1)
                answer = json.loads(line)
                if answer.get("id") == self._id:
                    break
        except (OSError, ValueError) as exc:
            raise RobotError(f"{command}: {exc}") from exc
        if not answer.get("ok"):
            raise RobotError(f"{command}: {answer.get('error')}")
        return answer

    def stop(self) -> bool:
        """정지 명령. 중계가 받았다고 답했으면 True."""
        try:
            self.call("stop")
            return True
        except RobotError:
            return False

    def close(self):
        self._sock.close()
