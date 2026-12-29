"""EStopCore 정지 · 해제 규칙 시험. ROS를 가져오지 않는다."""
import threading

import pytest
from estop.state import REPLY_CACHE_SIZE, StateFile

INVALID = "INVALID_REQUEST"

def fields(reply):
    return (reply.accepted, reply.reason, reply.request_id, reply.detail)

def failing_save(self, value):
    raise OSError("full")

def test_stamp_unique_on_clock_back(make_core):
    now = [1_000]
    core, published = make_core(clock=lambda: now[0])
    core.start()                              # 파일 없음 -> BOOT, stamp 1000
    assert core.release("a", 1_000).accepted  # 시계가 같음
    assert core.value.stamp_ns == 1_001
    now[0] = 500                              # 시계가 뒤로 감
    value, changed = core.request_stop("ADMIN")
    assert changed and value.stamp_ns == 1_002
    now[0] = 9_000                            # 시계가 다시 앞서감
    assert core.release("b", 1_002).accepted
    assert core.value.stamp_ns == 9_000
    stamps = [v.stamp_ns for v in published]
    assert stamps == sorted(set(stamps)) == [1_000, 1_001, 1_002, 9_000]

def test_publish_follows_save(make_core):
    core, published = make_core()
    core.start()
    core.release("a", core.value.stamp_ns)
    core.request_stop("ADMIN")
    assert len(published) == 3
    assert published.disk == list(published)    # 발행 순간마다 디스크 값 == 발행 값

def test_release_bound_to_stamp(make_core):
    t = [1_000]
    core, published = make_core(clock=lambda: t[0])
    s0 = core.start().stamp_ns                       # BOOT 정지
    first = core.release("r0", s0)
    assert fields(first) == (True, "", "r0", "")
    t[0] = 2_000
    s1 = core.request_stop("ADMIN")[0].stamp_ns
    assert core.release("r1", s1).accepted           # 정지 1 해제
    t[0] = 3_000
    v2, _ = core.request_stop("ADMIN")               # 새 정지
    n = len(published)
    late = core.release("r-late", s1)                # 새 키로 앞 정지 stamp
    assert (late.accepted, late.reason, late.detail) == (False, INVALID, "stamp mismatch")
    assert core.value == v2
    assert len(published) == n                       # 풀리지 않고 발행도 없음
    assert core.release("r2", v2.stamp_ns).accepted
    assert not core.value.active
    done = core.release("r3", v2.stamp_ns)           # 이미 풀림
    assert (done.accepted, done.reason, done.detail) == (False, INVALID, "not in estop")

def test_first_reply_four_fields_kept_across_new_stop(make_core):
    t = [1_000]
    core, published = make_core(clock=lambda: t[0])
    s0 = core.start().stamp_ns
    first = core.release("k1", s0)
    assert fields(first) == (True, "", "k1", "")
    t[0] = 2_000
    s1 = core.request_stop("ADMIN")[0].stamp_ns
    core.release("k2", s1)
    t[0] = 3_000
    v3, _ = core.request_stop("ADMIN")               # 새 정지
    n = len(published)
    again = core.release("k1", s0)                   # 앞 정지 해제의 재전송
    assert fields(again) == fields(first)            # 처음 답의 네 칸 그대로
    again2 = core.release("k2", s1)
    assert fields(again2) == (True, "", "k2", "")
    assert core.value == v3
    assert len(published) == n                       # 새 정지는 그대로

def test_release_replay_after_restart(make_core, tmp_path):
    t = [1_000]
    core, _ = make_core(clock=lambda: t[0])
    s0 = core.start().stamp_ns
    assert core.release("k1", s0).accepted
    t[0] = 2_000
    v2, _ = core.request_stop("ADMIN")
    core2, published2 = make_core(clock=lambda: 5_000)   # 같은 파일로 다시 켬(처음 답 메모리는 사라짐)
    assert core2.start() == v2
    assert published2 == [v2]                            # 같은 stamp를 다시 냄
    reply = core2.release("k1", s0)                      # 해제 답이 사라진 뒤 같은 키
    assert (reply.accepted, reply.reason) == (False, INVALID)
    assert core2.value == v2
    assert StateFile(tmp_path / "estop_state.json").load() == v2
    core3, _ = make_core(clock=lambda: 6_000)            # 해제 직후 재시작(새 정지 없음)
    core3.start()
    assert core3.release("k2", v2.stamp_ns).accepted     # 정지 2를 풂
    core4, _ = make_core(clock=lambda: 7_000)
    v = core4.start()
    assert not v.active
    assert not core4.release("k2", v2.stamp_ns).accepted
    assert not core4.value.active

@pytest.mark.parametrize("state", ["stopped", "released"])
def test_restart_keeps_state(make_core, state):
    core, _ = make_core()
    s0 = core.start().stamp_ns
    if state == "released":
        core.release("a", s0)
    last = core.value
    core2, published2 = make_core(clock=lambda: 9_000)
    assert core2.start() == last
    assert published2 == [last]

def test_stop_is_idempotent_while_active(make_core, tmp_path):
    core, published = make_core()
    core.start()
    core.release("a", core.value.stamp_ns)
    v, changed = core.request_stop("TABLET")
    assert changed and v.source == "TABLET"
    again, changed2 = core.request_stop("ADMIN")
    assert not changed2 and again == v and core.value == v
    assert published[-1] == v
    assert len(published) == 3                          # BOOT, 해제, 정지 하나씩
    assert StateFile(tmp_path / "estop_state.json").load() == v

def test_reply_cache_is_bounded(make_core):
    core, published = make_core()
    s0 = core.start().stamp_ns
    first = core.release("k", s0)
    n = len(published)
    assert core.release("k", s0) == first
    assert len(published) == n
    for i in range(40):
        core.release(f"x{i}", 1)
    assert len(core._replies) == REPLY_CACHE_SIZE

def test_evicted_key_is_judged_fresh_by_stamp(make_core):
    core, published = make_core()
    s0 = core.start().stamp_ns
    assert core.release("k", s0).accepted
    for i in range(40):
        core.release(f"x{i}", 1)                         # "k"가 표에서 밀림
    v2, _ = core.request_stop("ADMIN")
    reply = core.release("k", s0)                        # 밀린 키는 처음 보는 키: stamp가 다르니 거절
    assert (reply.accepted, reply.detail) == (False, "stamp mismatch")
    assert core.value == v2

def test_release_requires_request_id(make_core):
    core, _ = make_core()
    s0 = core.start().stamp_ns
    r = core.release("", s0)
    assert (r.accepted, r.reason, r.detail) == (False, INVALID, "request_id required")
    assert core.value.active

def test_release_rejects_non_canonical_stamp(make_core):
    core, published = make_core()
    core.start()
    n = len(published)
    r = core.release("k", None)                          # ns_from_time이 None을 돌려준 요청
    assert (r.accepted, r.reason, r.detail) == (False, INVALID, "invalid stamp")
    assert core.value.active and len(published) == n

def test_stop_published_even_if_save_fails(make_core, monkeypatch):
    core, published = make_core()
    core.start()
    core.release("a", core.value.stamp_ns)
    monkeypatch.setattr(StateFile, "save", failing_save)
    v, changed = core.request_stop("ADMIN")
    assert changed and v.active
    assert core.value == v
    assert published[-1] == v                            # 저장이 안 돼도 정지는 냄

def test_stop_save_failure_then_restart_is_stop(make_core, tmp_path, monkeypatch):
    core, _ = make_core()
    core.start()
    assert core.release("a", core.value.stamp_ns).accepted    # 디스크에는 풀린 값이 남음
    monkeypatch.setattr(StateFile, "save", failing_save)
    v, changed = core.request_stop("ADMIN")
    assert changed and v.active
    monkeypatch.undo()
    assert not (tmp_path / "estop_state.json").exists()  # 오래된 해제 값이 지워짐
    core2, published2 = make_core(clock=lambda: 9_000)   # 같은 경로로 재시작
    started = core2.start()
    assert started.active and started.source == "BOOT"
    assert published2[-1].active

def test_stop_retries_save_when_unsaved(make_core, tmp_path, monkeypatch):
    core, published = make_core()
    core.start()
    core.release("a", core.value.stamp_ns)
    monkeypatch.setattr(StateFile, "save", failing_save)
    v, _ = core.request_stop("ADMIN")
    n = len(published)
    monkeypatch.undo()
    again, changed = core.request_stop("ADMIN")          # 다시 누름: 저장만 다시 시도
    assert not changed and again == v
    assert len(published) == n
    assert StateFile(tmp_path / "estop_state.json").load() == v

def test_release_refused_when_save_fails_and_reply_is_first_reply(make_core, monkeypatch):
    core, published = make_core()
    s0 = core.start().stamp_ns
    n = len(published)
    monkeypatch.setattr(StateFile, "save", failing_save)
    r = core.release("k", s0)
    assert (r.accepted, r.reason, r.detail) == (False, INVALID, "state save failed")
    assert core.value.active and len(published) == n     # 풀지 않음
    monkeypatch.undo()
    again = core.release("k", s0)                        # 실패 답도 처음 답으로 굳음
    assert fields(again) == fields(r)
    assert core.release("k2", s0).accepted               # 고치려면 새 request_id

def test_release_save_fails_after_replace_restart_is_stop(make_core, tmp_path, monkeypatch):
    core, published = make_core()
    s0 = core.start().stamp_ns
    def broken_dir(self):
        raise OSError("dir")
    monkeypatch.setattr(StateFile, "_fsync_dir", broken_dir)   # 교체는 됐고 폴더 fsync가 실패
    r = core.release("k", s0)
    assert (r.accepted, r.detail) == (False, "state save failed")
    monkeypatch.undo()
    assert core.value.active
    core2, _ = make_core(clock=lambda: 9_000)
    assert core2.start().active                          # 풀린 값이 디스크에 남아 재시작에 풀리지 않음

def test_stop_waits_for_release_save_and_ends_consistent(make_core, tmp_path, monkeypatch):
    path = tmp_path / "estop_state.json"
    core, published = make_core(path=path)
    s0 = core.start().stamp_ns
    entered = threading.Event()
    gate = threading.Event()
    real = StateFile.save
    def slow(self, value):
        if not value.active:
            entered.set()
            assert gate.wait(5)
        real(self, value)
    monkeypatch.setattr(StateFile, "save", slow)
    results = {}
    def do_release():
        results["rel"] = core.release("r", s0)
    def do_stop():
        results["stop"] = core.request_stop("ADMIN")
    t1 = threading.Thread(target=do_release)
    t1.start()
    assert entered.wait(5)                               # 해제가 저장 중
    t2 = threading.Thread(target=do_stop)
    t2.start()
    t2.join(0.3)
    assert t2.is_alive()                                 # 정지는 잠금에서 기다림
    gate.set()
    t1.join(5)
    t2.join(5)
    assert results["rel"].accepted
    assert results["stop"][1] is True
    final = published[-1]
    assert final.active
    assert core.value == final
    assert StateFile(path).load() == final               # 파일 == 메모리 == 마지막 발행
    assert [v.active for v in published] == [True, False, True]
    stamps = [v.stamp_ns for v in published]
    assert stamps == sorted(set(stamps))

def test_start_save_failure_invalidates_and_publishes_boot(make_core, tmp_path, monkeypatch):
    logs = []
    path = tmp_path / "estop_state.json"
    path.write_text("{")                                 # 깨진 파일: BOOT 경로
    core, published = make_core(log=logs.append)
    monkeypatch.setattr(StateFile, "save", failing_save)
    v = core.start()
    assert v.active and v.source == "BOOT"
    assert published[-1] == v                            # 저장이 안 돼도 BOOT 정지는 냄
    assert logs
    monkeypatch.undo()
    assert not path.exists()                             # 깨진 파일이 실제로 지워짐
    core2, _ = make_core(clock=lambda: 9_000)
    assert core2.start().source == "BOOT"                # 다음 켬도 BOOT
