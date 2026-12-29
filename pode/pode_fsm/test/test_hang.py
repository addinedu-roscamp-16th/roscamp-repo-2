"""pode_fsm 교착 감시의 판정과 파일(ROS 없음). 진짜 교착으로 보는 것은 실험 기록에 있다."""
import math
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pode_fsm.hang import (
    LINE,
    RESTARTED,
    Beat,
    BeatFile,
    HangJudge,
    HangParams,
    fsm_alive,
    kill_fsm,
    read_beat,
    read_ticket,
    restart_note,
    start_of,
    take_ticket,
    write_ticket,
)


def beats(judge, start, end, step=0.5):
    t = start
    while t <= end + 1e-9:
        judge.heartbeat(t)
        t += step


# ---- 기록 파일 ----
def test_beat_file_round_trip_and_replacement(tmp_path):
    path = tmp_path / "beat"
    old = BeatFile(path, pid=11, start=5)
    assert read_beat(path) == Beat(11, 0, 0.0, 5)
    old.mark(12.5)
    old.mark(13.25)
    assert read_beat(path) == Beat(11, 2, 13.25, 5)
    new = BeatFile(path, pid=22, start=6)
    old.mark(99.0)  # 옛 프로그램이 늦게 써도 새 파일은 그대로다
    assert read_beat(path) == Beat(22, 0, 0.0, 6)
    assert path.stat().st_size == LINE
    old.close()
    new.close()


@pytest.mark.parametrize("text", ["", "11 5 2 13.25", "11 5 2 13.25 00000000", "x"])
def test_a_missing_or_torn_line_is_not_a_beat(tmp_path, text):
    path = tmp_path / "beat"
    assert read_beat(path) is None
    path.write_text(text)
    assert read_beat(path) is None


def dummy(name="pode_fsm_node"):
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", name])
    # 막 띄운 프로세스는 잠깐(바쁜 PC에서 수십 ms) 명령줄이 비어 보인다
    until = time.monotonic() + 5.0
    while name.encode() not in Path(f"/proc/{p.pid}/cmdline").read_bytes():
        assert time.monotonic() < until
        time.sleep(0.001)
    return p


def test_the_beat_file_names_this_process_by_default(tmp_path):
    f = BeatFile(tmp_path / "beat")
    beat = read_beat(tmp_path / "beat")
    assert (beat.pid, beat.start) == (os.getpid(), start_of(os.getpid())) and beat.start > 0
    f.close()


def test_only_the_same_running_pode_fsm_counts_as_alive():
    me = Beat(os.getpid(), 1, 0.0, start_of(os.getpid()))
    assert not fsm_alive(me)  # 번호는 살아 있지만 pode_fsm이 아니다
    p = dummy()
    try:
        beat = Beat(p.pid, 1, 0.0, start_of(p.pid))
        assert fsm_alive(beat)
        assert not fsm_alive(beat._replace(start=beat.start - 1))  # 번호가 다시 쓰였다
    finally:
        p.kill()
        p.wait()
    assert not fsm_alive(beat)


def test_kill_fsm_kills_only_the_process_it_judged():
    p = dummy()
    try:
        beat = Beat(p.pid, 1, 0.0, start_of(p.pid))
        assert not kill_fsm(beat._replace(start=beat.start - 1)) and p.poll() is None
        assert kill_fsm(beat) and p.wait(5) == -signal.SIGKILL
        assert not kill_fsm(beat)
    finally:
        p.kill()
        p.wait()


# ---- 판정 ----
def test_hung_only_when_the_watcher_still_receives():
    j = HangJudge()
    beats(j, 0.0, 14.0)
    beat = Beat(1, 20, 10.0, 5)
    assert not j.hung(14.5, beat, True)  # 4.5 s
    beats(j, 14.5, 15.0)
    assert j.hung(15.0, beat, True)
    assert not j.hung(15.0, beat, False)  # 이미 꺼졌다


def test_a_lost_link_is_not_a_hang():
    """둘 다 못 받으면 통신 두절이다."""
    j = HangJudge()
    beats(j, 0.0, 10.0)
    for now in (12.0, 20.0, 100.0):
        assert not j.hung(now, Beat(1, 20, 10.0, 5), True)


def test_a_gap_after_the_verdict_pauses_but_does_not_clear_it():
    """감시가 스스로 멈췄거나 관제가 잠깐 늦어도, pode_fsm이 heartbeat를 받지 못했으면 판정은 그대로다."""
    j = HangJudge()
    beat = Beat(1, 20, 10.0, 5)
    beats(j, 0.0, 15.0)
    assert j.hung(15.2, beat, True) and j.convicted(beat, True)
    assert not j.hung(17.0, beat, True) and j.convicted(beat, True)  # 끊긴 동안은 쉰다
    beats(j, 18.0, 22.5)
    assert not j.hung(22.9, beat, True)
    beats(j, 23.0, 23.0)
    assert j.hung(23.0, beat, True)
    heard = beat._replace(count=21, at=23.1)
    assert not j.convicted(heard, True) and not j.hung(23.2, heard, True)


def test_after_a_lost_link_the_fsm_gets_time_to_find_the_fleet_again():
    j = HangJudge()
    beats(j, 0.0, 10.0)
    beats(j, 60.0, 89.0)
    beat = Beat(1, 20, 10.0, 5)
    assert not j.hung(89.5, beat, True)
    beats(j, 89.5, 90.0)
    assert j.hung(90.0, beat, True)


def test_a_fsm_that_never_received_or_has_no_file_is_not_judged():
    j = HangJudge()
    beats(j, 0.0, 100.0)
    assert not j.hung(100.0, Beat(1, 0, 0.0, 5), True)
    assert not j.hung(100.0, None, False)


def test_a_watcher_that_never_received_does_not_judge():
    assert not HangJudge().hung(100.0, Beat(1, 5, 10.0, 5), True)


def test_stopped_needs_fresh_and_continuous_stillness():
    j = HangJudge()
    assert not j.stopped(0.0)  # odom이 없으면 섰다고 하지 않는다
    for i in range(11):
        j.odom(i * 0.1, 0.0, 0.0)
    assert j.stopped(1.0)
    assert not j.stopped(1.6)  # 낡음
    j.odom(1.6, 0.0, 0.0)  # 끊겼다 이어지면 처음부터 센다
    assert not j.stopped(1.7)
    for i in range(12):
        j.odom(1.7 + i * 0.1, 0.0, 0.0)
    assert j.stopped(2.8)
    j.odom(2.9, 0.05, 0.0)
    assert not j.stopped(2.9)
    j.odom(3.0, 0.0, 0.2)
    assert not j.stopped(3.0)


@pytest.mark.parametrize("v, w", [(math.nan, 0.0), (0.0, math.nan), (math.inf, 0.0)])
def test_a_speed_that_is_not_a_number_is_not_standing_still(v, w):
    j = HangJudge()
    for i in range(20):
        j.odom(i * 0.1, v, w)
    assert not j.stopped(1.9)


def test_restarts_are_limited_within_the_window():
    j = HangJudge(HangParams(restart_max=2, restart_window_s=100.0))
    for t in (0.0, 10.0):
        assert j.may_restart(t)
        j.restarted(t)
    assert not j.may_restart(50.0)
    assert j.may_restart(105.0)


# ---- 다시 띄우기 표 ----
def test_the_ticket_is_taken_once_and_becomes_the_note(tmp_path):
    path = tmp_path / "beat"
    assert take_ticket(path) is None
    write_ticket(path, 4827, 5.24, "/tmp/x")
    assert read_ticket(path)["pid"] == 4827
    note = restart_note(take_ticket(path))
    assert note.startswith(RESTARTED) and "4827" in note and "/tmp/x" in note
    assert take_ticket(path) is None
