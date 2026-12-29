import json
from datetime import datetime, timedelta, timezone

import pytest

from log_ingest.lines import BodyError, check_line, split_body, FIELDS, MAX_LINES

GOOD = {"v": 1, "ts": "2026-12-10T03:00:00.123+00:00", "seq": 1, "host": "h", "node": "service_bridge",
        "boot_id": "abc123", "up_s": 1.5, "system_mode": "TEST", "kind": "srv", "side": "client",
        "name": "submit_trip", "target": "", "ref": "T1", "attempt": 1, "phase": "answer",
        "result": "OK", "reason": "", "ms": 12.345, "limit_ms": 3000}
NOW = datetime(2026, 12, 10, 4, 0, tzinfo=timezone.utc)


def enc(d, **chg):
    d = {**d, **chg}
    return json.dumps(d).encode()


def why(**chg):
    return check_line(enc(GOOD, **chg), NOW)[1]


def test_good_line():
    row, w = check_line(enc(GOOD), NOW)
    assert w is None and row["seq"] == 1
    assert tuple(row) == FIELDS and row["ts"].tzinfo is not None


def test_not_ready_nulls():
    assert why(attempt=None, ms=None, limit_ms=0, phase="ready", result="NOT_READY") is None


def test_ref_null_ok_other_text_null_rejected():
    assert why(ref=None) is None
    assert why(target=None) == "type:target"


def test_missing_field():
    d = dict(GOOD)
    del d["ms"]
    assert check_line(enc(d), NOW)[1] == "fields"


def test_unknown_field():
    assert why(extra=1) == "fields"


def test_sender_field_rejected():
    assert why(sender="x") == "fields"


def test_header_line():
    raw = b'{"v":1,"seq":0,"kind":"header","host":"h","node":"n","boot_id":"b","ts":"2026-12-10T03:00:00+00:00"}'
    assert check_line(raw, NOW)[1] == "header"


def test_nan():
    raw = enc(GOOD).replace(b"12.345", b"NaN")
    assert check_line(raw, NOW)[1] == "json"
    assert check_line(b"not json", NOW)[1] == "json"


def test_bool_is_not_int():
    assert why(seq=True) == "type:seq"
    assert why(ms=True) == "type:ms"


def test_seq_range():
    assert why(seq=0) == "range:seq"
    assert why(seq=2**63) == "range:seq"
    assert why(seq=2**63 - 1) is None


def test_int32_range():
    assert why(attempt=2**31) == "range:attempt"
    assert why(limit_ms=-1) == "range:limit_ms"
    assert why(limit_ms=2**31) == "range:limit_ms"


def test_ms_range():
    assert why(ms=-0.1) == "range:ms"


def test_text_limit():
    assert why(reason="a" * 201) == "range:reason"
    assert why(reason="a" * 200) is None


def test_nul():
    assert why(target="a\u0000b") == "nul:target"


def test_enum():
    assert why(system_mode="None") == "range:system_mode"
    assert why(kind="action") == "range:kind"
    assert why(side="x") == "range:side"
    assert why(v=2) == "range:v"


def test_ts_no_offset():
    assert why(ts="2026-12-10T03:00:00") == "ts_format"
    assert why(ts="garbage") == "ts_format"


def test_ts_range():
    f = lambda t: why(ts=t.isoformat())
    assert f(NOW - timedelta(days=14)) is None
    assert f(NOW - timedelta(days=16)) == "ts_range"
    assert f(NOW + timedelta(days=2)) == "ts_range"


def test_too_long():
    raw = enc(GOOD, reason="a" * 4100)
    assert check_line(raw, NOW)[1] == "too_long"
    assert check_line(b"x" * 4097, NOW)[1] == "too_long"


def test_split_body():
    assert split_body(b"a\nb\n") == [b"a", b"b"]
    for body, reason in ((b"a", "no_newline"), (b"", "empty"),
                         (b"\xff\n", "utf8"), (b"x\n" * (MAX_LINES + 1), "too_many_lines")):
        with pytest.raises(BodyError) as e:
            split_body(body)
        assert e.value.reason == reason
    assert len(split_body(b"x\n" * MAX_LINES)) == MAX_LINES


def test_huge_int_in_number_field():
    for f in ("ms", "up_s"):
        raw = json.dumps({**GOOD, f: 0}).encode().replace(b'"%s": 0' % f.encode(), b'"%s": %s' % (f.encode(), b"9" * 400))
        assert check_line(raw, NOW)[1] == f"range:{f}"


def test_lone_surrogate():
    raw = json.dumps(GOOD).encode().replace(b'"name": "submit_trip"', b'"name": "\\ud800"')
    assert check_line(raw, NOW)[1] == "range:name"
