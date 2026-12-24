"""창(fleet_launcher)의 이벤트 처리 시험. 화면을 띄우지 않고 App 메서드만 가짜 객체로 부른다."""
import queue
from types import SimpleNamespace

import pytest

pytest.importorskip("tkinter")
import fleet_launcher  # noqa: E402


def test_drain_keeps_running_after_handler_error():
    calls = []
    fake = SimpleNamespace(events=queue.Queue(), message=SimpleNamespace(set=calls.append),
                           root=SimpleNamespace(after=lambda ms, fn: calls.append(("after", ms))))
    fake._on_boom = lambda result: (_ for _ in ()).throw(OSError("disk full"))
    fake._on_ok = lambda result: calls.append(("ok", result))
    fake._drain = lambda: None
    fake.events.put(("boom", None))
    fake.events.put(("ok", 1))
    fleet_launcher.App._drain(fake)
    assert ("ok", 1) in calls                       # 뒤 이벤트도 처리
    assert ("after", 100) in calls                  # 다시 걸림
    assert any(isinstance(c, str) and "disk full" in c for c in calls)
