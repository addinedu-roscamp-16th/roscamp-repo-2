from log_recorder.buffer import Row, RowBuffer
from log_recorder.gate import CHANGED, PERIOD, StateGate, fingerprint


def test_gate_first_message_admitted():
    assert StateGate().admit("/a", {"x": 1}, 0.0) == CHANGED


def test_gate_same_value_within_period_rejected():
    g = StateGate()
    assert g.admit("/a", {"x": 1}, 0.0)
    assert g.admit("/a", {"x": 1}, 0.5) is None


def test_gate_same_value_after_period_admitted():
    g = StateGate()
    assert g.admit("/a", {"x": 1}, 0.0)
    assert g.admit("/a", {"x": 1}, 1.0) == PERIOD
    # 저장 시각이 1.0으로 갱신되어 1.5는 거절
    assert g.admit("/a", {"x": 1}, 1.5) is None


def test_gate_changed_value_admitted_immediately():
    g = StateGate()
    assert g.admit("/a", {"state": 1}, 0.0)
    assert g.admit("/a", {"state": 2}, 0.1) == CHANGED


def test_gate_ignores_stamp_only_change():
    g = StateGate()
    assert g.admit("/a", {"stamp": {"sec": 1}, "v": 1}, 0.0)
    assert g.admit("/a", {"stamp": {"sec": 2}, "v": 1}, 0.1) is None
    assert g.admit("/b", {"items": [{"stamp": 1, "v": 1}]}, 0.0)
    assert g.admit("/b", {"items": [{"stamp": 2, "v": 1}]}, 0.1) is None
    assert fingerprint({"a": [{"stamp": 1, "b": 2}]}) == fingerprint({"a": [{"stamp": 9, "b": 2}]})


def test_gate_topics_independent():
    g = StateGate()
    assert g.admit("/a", {"x": 1}, 0.0)
    assert g.admit("/b", {"x": 1}, 0.1) == CHANGED
    assert g.admit("/a", {"x": 1}, 0.2) is None


# ── 거르기 + 대기열: node.py 콜백과 같은 나눔(changed → 사건, period → 한 칸) ──
def _route(gate, buf, topic, data, now_s, recv_ns):
    row = Row(recv_ns, "recv", recv_ns, topic, None, "pkg/msg/T", "NORMAL", data)
    reason = gate.admit(topic, data, now_s)
    if reason == CHANGED:
        buf.put_event(row)
    elif reason == PERIOD:
        buf.put_state(row)


def test_quick_changes_all_kept():
    """0.1초 간격 A → B → C가 쓰기 전에 덮이지 않고 모두 나온다."""
    g, buf = StateGate(), RowBuffer()
    for i, v in enumerate("ABC"):
        _route(g, buf, "/s", {"state": v}, i * 0.1, i)
    rows = buf.take(100)
    assert [r.data["state"] for r in rows] == ["A", "B", "C"]
    assert buf.take_counts() == ({}, {})


def test_period_rows_share_one_slot():
    """같은 값의 1초 주기 줄은 토픽별 한 칸: 쓰기 전에 두 번 오면 하나로 합친다."""
    g, buf = StateGate(), RowBuffer()
    _route(g, buf, "/s", {"state": "A"}, 0.0, 0)
    assert len(buf.take(100)) == 1
    _route(g, buf, "/s", {"state": "A"}, 1.0, 1)
    _route(g, buf, "/s", {"state": "A"}, 1.5, 2)  # 거름
    _route(g, buf, "/s", {"state": "A"}, 2.0, 3)
    rows = buf.take(100)
    assert [r.recv_ns for r in rows] == [3]
    assert buf.take_counts() == ({}, {"/s": 1})
