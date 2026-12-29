"""정지만 받는 HTTP (POST /estop). 표준 라이브러리만 쓰고 ROS를 가져오지 않는다.

pip 패키지(fastapi 등) 없이 apt만으로 떠야 하는 정지 길이라 http.server를 쓴다.
해제 · 락 길은 HTTP로 열지 않는다.
"""
import json
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_BODY = 1024
ESTOP_PATH = "/estop"
_SOURCES = ("ADMIN", "TABLET")


def _read_body(rfile, length, sock=None, total_timeout_s=3.0):
    """최대 MAX_BODY 바이트만. 본문 전체에 마감(total_timeout_s)을 둔다.

    읽기 전마다 남은 시간을 소켓 한도로 준다. 한 번 받을 때마다 한도가 새로 걸리면 한도 안쪽 간격으로
    1바이트씩 보내는 요청이 정지와 종료를 끝없이 늦출 수 있다. 마감이 넘으면 읽은 만큼만 돌려준다.
    """
    want = min(length, MAX_BODY)
    deadline = time.monotonic() + total_timeout_s
    chunks = []
    got = 0
    try:
        while got < want:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            if sock is not None:
                sock.settimeout(remaining)
            chunk = rfile.read1(want - got)
            if not chunk:
                break
            chunks.append(chunk)
            got += len(chunk)
    except (TimeoutError, OSError):
        pass
    return b"".join(chunks)


def _source_from(raw):
    """본문에서 source. ADMIN · TABLET이 아니면(깨짐 · BOOT 포함) 모두 ADMIN."""
    try:
        data = json.loads(raw.decode("utf-8"))
    except ValueError:
        return "ADMIN"
    if isinstance(data, dict):
        source = data.get("source")
        if isinstance(source, str) and source in _SOURCES:
            return source
    return "ADMIN"


def make_http_server(core, host, port, read_timeout_s=3.0):
    """서버를 만든다. serve_forever()는 호출한 쪽이 스레드로 돌린다."""

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        timeout = read_timeout_s            # 소켓 읽기 한도

        def log_message(self, format, *args):
            pass                            # 접속 로그는 표준 오류에 찍지 않음

        # 주의(R4): 요청 줄 · 머리가 깨졌을 때 http.server의 send_error가 내는 표준 오류 응답
        # (400 · 414 · 431 · 505)에는 CORS 머리가 없다. 브라우저의 정상 요청에서는 생기지 않으므로
        # 그대로 둔다. CORS 머리는 이 _send를 거치는 답에만 붙는다.
        def _send(self, status, body=b"", extra=()):
            self.send_response(status)
            self.send_header("Access-Control-Allow-Origin", "*")
            for key, value in extra:
                self.send_header(key, value)
            if status != 204:               # 204 답에는 Content-Length를 보내지 않는다
                self.send_header("Content-Length", str(len(body)))
            self.send_header("Connection", "close")
            self.end_headers()
            if body and self.command != "HEAD":
                self.wfile.write(body)
            self.close_connection = True

        def _is_estop(self):
            return self.path.split("?", 1)[0] == ESTOP_PATH

        def do_POST(self):
            if not self._is_estop():
                return self._send(404)
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = 0
            raw = _read_body(self.rfile, max(length, 0), self.connection, read_timeout_s)
            value, changed = core.request_stop(_source_from(raw))
            body = json.dumps({
                "active": value.active,
                "source": value.source,
                "stamp": {"sec": value.stamp_ns // 10**9,
                          "nanosec": value.stamp_ns % 10**9},
                "already_active": not changed,
            }).encode("utf-8")
            self._send(200, body, [("Content-Type", "application/json")])

        def do_OPTIONS(self):
            if not self._is_estop():
                return self._send(404)
            self._send(204, b"", [
                ("Access-Control-Allow-Methods", "POST, OPTIONS"),
                ("Access-Control-Allow-Headers", "Content-Type"),
                ("Access-Control-Max-Age", "600"),
            ])

        def _other(self):
            if self._is_estop():
                self._send(405, b"", [("Allow", "POST, OPTIONS")])
            else:
                self._send(404)

        def __getattr__(self, name):
            # 표준 핸들러는 모르는 메서드를 501로 떨어뜨리므로 한 핸들러로 모은다
            if name.startswith("do_"):
                return self._other
            raise AttributeError(name)

    # 주의(R5): BrokenPipe 등 핸들러 예외는 socketserver 기본 handle_error가 표준 오류에 traceback을
    # 찍는다. 상태 저장 · 발행은 그 전에 끝나 있어 정지에는 영향이 없으므로 그대로 둔다.
    class Server(ThreadingHTTPServer):
        daemon_threads = False
        block_on_close = True               # 꺼질 때 진행 중 요청을 기다림

    return Server((host, port), Handler)


def close_http_server(server):
    """serve_forever를 멈추고 진행 중 요청이 끝나야 돌아온다."""
    server.shutdown()
    server.server_close()
