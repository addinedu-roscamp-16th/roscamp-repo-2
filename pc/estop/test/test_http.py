"""정지 전용 HTTP 시험. 127.0.0.1:0(임시 포트)만 쓴다."""
import http.client
import json
import socket
import threading
import time

import pytest
from estop.http_api import close_http_server, make_http_server
from estop.state import StateFile


def call(port, path, body=None, method="POST"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request(method, path, body=body, headers={"Content-Type": "application/json"})
    r = c.getresponse()
    data = r.read()
    c.close()
    return r, data


def serve_parts(make_core, read_timeout_s=3.0):
    core, _ = make_core()
    core.start()
    assert core.release("setup", core.value.stamp_ns).accepted
    server = make_http_server(core, "127.0.0.1", 0, read_timeout_s)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return core, server.server_address[1], server, thread


def serve(make_core, read_timeout_s=3.0):
    core, port, server, thread = serve_parts(make_core, read_timeout_s)

    def close():
        close_http_server(server)
        thread.join(5)
    return core, port, close


def test_http_stop_returns_200_and_stops(served):
    core, published, port = served
    r, data = call(port, "/estop", '{"source": "ADMIN"}')
    body = json.loads(data)
    assert r.status == 200 and r.getheader("Access-Control-Allow-Origin") == "*"
    assert body["active"] is True and body["source"] == "ADMIN" and body["already_active"] is False
    assert body["stamp"] == {"sec": core.value.stamp_ns // 10**9, "nanosec": core.value.stamp_ns % 10**9}
    assert core.value.active and published[-1] == core.value
    r2, data2 = call(port, "/estop", '{"source": "ADMIN"}')            # 두 번 누름
    assert r2.status == 200 and json.loads(data2)["already_active"] is True
    assert json.loads(data2)["stamp"] == body["stamp"]
    assert len(published) == 3                                         # BOOT, 해제, 정지


@pytest.mark.parametrize("body,source", [('{"source": "TABLET"}', "TABLET"), (None, "ADMIN"),
    ("not json", "ADMIN"), ('{"source": "BOOT"}', "ADMIN"), ('{"source": 5}', "ADMIN"), ("[]", "ADMIN")])
def test_http_stop_always_accepted_source_normalized(served, body, source):
    core, _, port = served
    r, _ = call(port, "/estop", body)
    assert r.status == 200 and core.value.active and core.value.source == source


def test_http_slow_body_still_stops(make_core):
    core, port, close = serve(make_core, read_timeout_s=0.3)   # 해제 상태로 서버를 띄움
    sock = socket.create_connection(("127.0.0.1", port), timeout=3)
    sock.sendall(b"POST /estop HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n{")  # 본문이 오다 멈춤
    reply = sock.recv(4096)
    sock.close()
    close()
    assert reply.startswith(b"HTTP/1.1 200") and core.value.active


def test_http_dripped_body_is_cut_at_overall_deadline(make_core):
    # 한도 안쪽 간격으로 1바이트씩 계속 보내도 본문 전체 마감(read_timeout_s)에서 끊고 정지한다
    core, port, close = serve(make_core, read_timeout_s=0.5)
    sock = socket.create_connection(("127.0.0.1", port), timeout=3)
    sock.sendall(b"POST /estop HTTP/1.1\r\nHost: x\r\nContent-Length: 100\r\n\r\n")
    start = time.monotonic()
    stopped_at = None
    try:
        while time.monotonic() - start < 3.0:
            sock.sendall(b"{")
            time.sleep(0.2)
            if core.value.active:
                stopped_at = time.monotonic() - start
                break
    except OSError:
        pass                                  # 서버가 답하고 닫았으면 보내기가 실패해도 됨
    if stopped_at is None and core.value.active:
        stopped_at = time.monotonic() - start
    sock.close()
    close()
    assert stopped_at is not None and stopped_at < 2.0


def test_http_oversized_body_is_not_read_fully(served):
    core, _, port = served
    r, _ = call(port, "/estop", '{"source": "TABLET", "pad": "' + "x" * 5000 + '"}')
    assert r.status == 200 and core.value.active
    assert core.value.source == "ADMIN"                        # 1 KiB 뒤가 잘려 깨진 JSON -> ADMIN


def test_http_preflight_changes_nothing(served):
    core, published, port = served
    before, n = core.value, len(published)
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    c.request("OPTIONS", "/estop", headers={"Origin": "http://localhost:8000",
              "Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "content-type"})
    r = c.getresponse()
    r.read()
    c.close()
    assert r.status == 204 and r.getheader("Access-Control-Allow-Origin") == "*"
    assert r.getheader("Content-Length") is None
    assert "POST" in r.getheader("Access-Control-Allow-Methods")
    assert "Content-Type" in r.getheader("Access-Control-Allow-Headers")
    assert core.value == before and len(published) == n         # 미리 보내기는 정지시키지 않음


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "HEAD", "PATCH", "TRACE", "FOO"])
def test_http_other_methods_on_estop_are_405_with_cors(served, method):
    core, published, port = served
    before, n = core.value, len(published)
    r, _ = call(port, "/estop", None, method)
    assert r.status == 405 and "POST" in r.getheader("Allow")
    assert r.getheader("Access-Control-Allow-Origin") == "*"
    assert core.value == before and len(published) == n


PATHS = ["/release", "/safety/release", "/set_lock", "/safety/set_lock", "/", "/estop/x"]


@pytest.mark.parametrize("method", ["POST", "GET", "OPTIONS", "PUT"])
def test_http_other_paths_are_404_and_change_nothing_while_stopped(served_stopped, method):
    core, published, port = served_stopped                      # 실제 정지 상태
    before, n = core.value, len(published)
    stamp_ns = core.value.stamp_ns
    stamp = {"sec": stamp_ns // 10**9, "nanosec": stamp_ns % 10**9}
    body = json.dumps({"request_id": "x", "stamp": stamp, "stamp_ns": stamp_ns})
    for path in PATHS:
        r, _ = call(port, path, body, method)
        assert r.status == 404 and r.getheader("Access-Control-Allow-Origin") == "*", (method, path)
    assert core.value == before                                  # 정지는 풀리지 않음
    assert len(published) == n                                   # 발행 불변
    assert StateFile(core._store.path).load() == before          # 저장 불변


def test_close_waits_for_inflight_stop(make_core, monkeypatch):
    core, port, server, thread = serve_parts(make_core)          # 서버와 스레드를 따로 줌
    entered = threading.Event()
    gate = threading.Event()
    real = StateFile.save

    def slow(self, value):
        entered.set()
        assert gate.wait(5)
        real(self, value)
    monkeypatch.setattr(StateFile, "save", slow)
    result = {}

    def post():
        result["r"], _ = call(port, "/estop", '{"source": "ADMIN"}')
    poster = threading.Thread(target=post)
    poster.start()
    assert entered.wait(5)                                        # 정지가 저장 중
    closer = threading.Thread(target=close_http_server, args=(server,))
    closer.start()
    closer.join(0.3)
    assert closer.is_alive()                                      # 진행 중 요청이 끝날 때까지 닫지 않음
    gate.set()
    closer.join(5)
    poster.join(5)
    thread.join(5)
    assert result["r"].status == 200 and core.value.active
