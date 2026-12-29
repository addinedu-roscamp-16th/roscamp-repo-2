#!/usr/bin/env python3
"""로봇(Pi 4)에서 Nav2 컨테이너의 프로세스 · 스레드별 CPU와 보드 온도 · 쓰로틀을 CSV로 남긴다.

ROS 없이 돈다.
    python3 cpu_log.py --out logs/cpu_mppi.csv            (Ctrl+C로 끝낸다)
    python3 cpu_log.py --out x.csv --interval 0.5 --duration 300 \\
        --match component_container --match pode_fsm

한 간격마다 줄을 남긴다(열: t_s, kind, pid, tid, name, cpu_pct, temp_c, throttled).
- kind=proc: --match 글자가 명령줄에 든 프로세스 전체. cpu_pct는 한 코어 기준 %(4코어 다 쓰면 400)
- kind=thread: 그 프로세스의 스레드 하나(name은 커널 스레드 이름 15자)
- kind=board: 보드 전체 CPU %(모든 코어 평균, 0~100), vcgencmd measure_temp(°C),
  get_throttled(0x...)
vcgencmd가 없으면(PC) temp_c와 throttled는 빈칸이다. 첫 간격 뒤부터 적는다(차이로 재므로).
"""
import argparse
import csv
import os
import re
import subprocess
import sys
import time
from pathlib import Path

FIELDS = ("t_s", "kind", "pid", "tid", "name", "cpu_pct", "temp_c", "throttled")
DEFAULT_MATCH = ("component_container",)  # composition으로 뜬 Nav2(component_container_isolated)


# ---- /proc 읽기 ----
def _ticks(stat_text: str) -> tuple[str, int]:
    """/proc/<pid>/stat 한 줄에서 (이름, utime+stime)."""
    head, rest = stat_text.rsplit(")", 1)
    name = head.split("(", 1)[1]
    fields = rest.split()
    return name, int(fields[11]) + int(fields[12])  # 14, 15번째 필드


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:  # 그사이 끝난 프로세스 · 스레드
        return None


def matching_pids(proc: Path, patterns) -> list[int]:
    me = os.getpid()
    out = []
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        cmd = _read(entry / "cmdline")
        if cmd and any(p in cmd.replace("\0", " ") for p in patterns):
            out.append(int(entry.name))
    return sorted(out)


def snapshot(proc: Path, patterns) -> dict:
    """{(kind, pid, tid): (name, ticks)}와 보드 전체 (바쁜, 전체) jiffies."""
    seen = {}
    for pid in matching_pids(proc, patterns):
        text = _read(proc / str(pid) / "stat")
        if text is None:
            continue
        seen[("proc", pid, pid)] = _ticks(text)
        try:
            tids = list((proc / str(pid) / "task").iterdir())
        except OSError:  # 그사이 끝난 프로세스: 스레드는 다음 간격에 새 pid로 잰다
            tids = []
        for tid_dir in tids:
            text = _read(tid_dir / "stat")
            if text is not None and tid_dir.name.isdigit():
                seen[("thread", pid, int(tid_dir.name))] = _ticks(text)
    line = (_read(proc / "stat") or "cpu 0 0 0 0").splitlines()[0].split()[1:]
    jiffies = [int(x) for x in line]
    idle = sum(jiffies[3:5])  # idle + iowait
    return {"tasks": seen, "board": (sum(jiffies) - idle, sum(jiffies))}


# ---- vcgencmd ----
def _vcgencmd(*args) -> str:
    try:
        run = subprocess.run(["vcgencmd", *args], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return run.stdout.strip() if run.returncode == 0 else ""


def board_state() -> tuple[str, str]:
    """(온도 °C, 쓰로틀 0x...). 못 읽으면 빈칸."""
    temp = re.search(r"temp=([0-9.]+)", _vcgencmd("measure_temp"))
    throttled = re.search(r"throttled=(0x[0-9a-fA-F]+)", _vcgencmd("get_throttled"))
    return (temp.group(1) if temp else "", throttled.group(1) if throttled else "")


# ---- 두 스냅숏 사이 CPU % ----
def rows(t_s: float, before: dict, after: dict, wall_s: float, hz: float) -> list[dict]:
    out = []
    for key, (name, ticks) in sorted(after["tasks"].items()):
        if key not in before["tasks"]:
            continue  # 이번 간격에 새로 뜬 것은 다음 간격부터
        kind, pid, tid = key
        pct = (ticks - before["tasks"][key][1]) / hz / wall_s * 100.0
        out.append({"t_s": f"{t_s:.2f}", "kind": kind, "pid": pid, "tid": tid, "name": name,
                    "cpu_pct": f"{pct:.1f}", "temp_c": "", "throttled": ""})
    busy = after["board"][0] - before["board"][0]
    total = after["board"][1] - before["board"][1]
    temp, throttled = board_state()
    out.append({"t_s": f"{t_s:.2f}", "kind": "board", "pid": "", "tid": "", "name": "",
                "cpu_pct": f"{100.0 * busy / total:.1f}" if total > 0 else "",
                "temp_c": temp, "throttled": throttled})
    return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--out", required=True, type=Path, help="CSV 파일(있으면 덮어쓴다)")
    parser.add_argument("--interval", type=float, default=1.0, help="간격 s(기본 1.0)")
    parser.add_argument("--duration", type=float, default=0.0,
                        help="이만큼(s) 뒤 끝. 0이면 Ctrl+C까지")
    parser.add_argument("--match", action="append",
                        help="명령줄에 이 글자가 든 프로세스(여러 번 줄 수 있다,"
                             f" 기본 {DEFAULT_MATCH[0]})")
    parser.add_argument("--proc", type=Path, default=Path("/proc"), help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if not args.interval > 0 or args.duration < 0:
        print("cpu_log: --interval must be above 0 and --duration at least 0", file=sys.stderr)
        return 2
    patterns = tuple(args.match or DEFAULT_MATCH)
    hz = os.sysconf("SC_CLK_TCK")
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=FIELDS)
        writer.writeheader()
        start = last_t = time.monotonic()
        last = snapshot(args.proc, patterns)
        if not [k for k in last["tasks"] if k[0] == "proc"]:
            print(f"cpu_log: no process matches {', '.join(patterns)} yet; still logging",
                  file=sys.stderr)
        try:
            while not args.duration or last_t - start < args.duration:
                time.sleep(max(0.0, last_t + args.interval - time.monotonic()))
                now_t = time.monotonic()
                now = snapshot(args.proc, patterns)
                writer.writerows(rows(now_t - start, last, now, now_t - last_t, hz))
                f.flush()
                last, last_t = now, now_t
        except KeyboardInterrupt:
            pass
    print(f"cpu_log: wrote {args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
