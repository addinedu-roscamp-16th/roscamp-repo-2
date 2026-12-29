import os

import pytest
from estop.state import (
    DEFAULT_STATE_FILE,
    MAX_STAMP_NS,
    EStopValue,
    StateFile,
    ns_from_time,
    stamp_after,
)


def test_stamp_after():
    assert stamp_after(None, 500) == 500
    assert stamp_after(100, 500) == 500
    assert stamp_after(500, 500) == 501      # 같은 시각 -> + 1 ns
    assert stamp_after(900, 500) == 901      # 시계가 뒤로 -> 앞 값 + 1 ns


@pytest.mark.parametrize("sec,nanosec,expected", [
    (1, 5, 1_000_000_005), (0, 0, 0), (2**31 - 1, 999_999_999, MAX_STAMP_NS),
    (1, 10**9, None), (1, -1, None), (-1, 0, None), (2**31, 0, None)])
def test_ns_from_time(sec, nanosec, expected):
    assert ns_from_time(sec, nanosec) == expected


def test_missing_file_starts_boot_stop(make_core, tmp_path):
    core, published = make_core(clock=lambda: 7_000)
    v = core.start()
    assert (v.active, v.source, v.stamp_ns) == (True, "BOOT", 7_000)
    assert published == [v]
    assert published.disk == [v]                 # 발행 순간 디스크에 이미 있었음
    assert StateFile(tmp_path / "estop_state.json").load() == v


BROKEN = ["", "{", "[]", "null", '{"active": true}',
          '{"version": 1, "active": "yes", "source": "ADMIN", "stamp_ns": 5}',
          '{"version": 1, "active": false, "source": "NOPE", "stamp_ns": 5}',
          '{"version": 1, "active": false, "source": "ADMIN", "stamp_ns": 0}',
          '{"version": 1, "active": false, "source": "ADMIN", "stamp_ns": true}',
          '{"version": 1, "active": false, "source": "ADMIN", "stamp_ns": "5"}',
          '{"version": true, "active": false, "source": "ADMIN", "stamp_ns": 5}',
          '{"version": 1.0, "active": false, "source": "ADMIN", "stamp_ns": 5}',
          '{"version": 2, "active": false, "source": "ADMIN", "stamp_ns": 5}',
          '{"version": 1, "active": false, "source": "ADMIN", "stamp_ns": 99999999999999999999}']


@pytest.mark.parametrize("text", BROKEN)
def test_corrupt_file_starts_boot_stop(make_core, tmp_path, text):
    (tmp_path / "estop_state.json").write_text(text)
    core, published = make_core(clock=lambda: 7_000)
    v = core.start()
    assert v.active is True and v.source == "BOOT" and v.stamp_ns == 7_000
    assert published == [v]


def test_saved_value_is_republished_with_same_stamp(make_core, tmp_path):
    saved = EStopValue(False, "ADMIN", 123)
    StateFile(tmp_path / "estop_state.json").save(saved)

    def no_clock():
        raise AssertionError("저장한 값을 다시 낼 때는 시계를 보지 않는다")
    core, published = make_core(clock=no_clock)
    assert core.start() == saved
    assert published == [saved]


def test_save_is_atomic(tmp_path, monkeypatch):
    store = StateFile(tmp_path / "estop_state.json")
    store.save(EStopValue(True, "ADMIN", 10))

    def broken_replace(*args):
        raise OSError("full")
    monkeypatch.setattr(os, "replace", broken_replace)
    with pytest.raises(OSError):
        store.save(EStopValue(False, "ADMIN", 11))
    monkeypatch.undo()
    assert store.load() == EStopValue(True, "ADMIN", 10)        # 앞 값 그대로
    assert [p.name for p in tmp_path.iterdir()] == ["estop_state.json"]  # 임시 파일 남지 않음


def test_save_order_and_dir_fsync(tmp_path, monkeypatch):
    calls = []
    real_fsync, real_replace = os.fsync, os.replace

    def fsync(fd):
        calls.append("fsync")
        real_fsync(fd)

    def replace(src, dst):
        calls.append("replace")
        real_replace(src, dst)
    monkeypatch.setattr(os, "fsync", fsync)
    monkeypatch.setattr(os, "replace", replace)
    StateFile(tmp_path / "estop_state.json").save(EStopValue(True, "ADMIN", 10))
    assert calls == ["fsync", "replace", "fsync"]    # 파일 fsync -> 교체 -> 폴더 fsync


def test_save_dir_fsync_failure_raises(tmp_path, monkeypatch):
    store = StateFile(tmp_path / "estop_state.json")

    def broken(self):
        raise OSError("dir")
    monkeypatch.setattr(StateFile, "_fsync_dir", broken)
    with pytest.raises(OSError):
        store.save(EStopValue(True, "ADMIN", 10))


def test_invalidate_removes_file_and_tolerates_missing(tmp_path):
    store = StateFile(tmp_path / "estop_state.json")
    assert store.invalidate() is True                   # 원래 없음
    store.save(EStopValue(True, "ADMIN", 10))
    assert store.invalidate() is True and store.load() is None


def test_default_state_file_is_under_dot_ros():
    assert DEFAULT_STATE_FILE == "~/.ros/estop_state.json"
