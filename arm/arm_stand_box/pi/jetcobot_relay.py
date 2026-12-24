#!/usr/bin/env python3
"""출고 팔 Pi에서 도는 중계: PC의 세우기 프로세스 ↔ 로봇 시리얼 포트. ROS와 이 패키지를 쓰지 않는 파일 하나다.

  실물은 상자 세우기 노드가 회차마다 ssh로 켜고 끈다(arm_stand_box/relay.py). 손으로 켤 때:
  python jetcobot_relay.py --max-step-deg 30                      실물
  python jetcobot_relay.py --dry-run --port 0                     가짜 로봇(시리얼 · pymycobot 없음)

켜지면 "relay listening <주소>:<포트> dry_run=<True|False>" 한 줄을 낸다(--port 0이면 빈 포트를 고름).
끝내라는 신호(Ctrl-C · SIGTERM · ssh 끊김)를 받으면 팔을 세우고 "[RELAY_CLOSED] still=<True|False>" 한 줄을 내고 끝난다.
프로토콜: TCP, 한 줄에 JSON 하나. 요청의 id를 응답에 그대로 돌려준다. 한 번에 한 연결.

원본: 실물 코드 pi/jetcobot_relay.py(v8). 관절 한계 · 한 걸음 각도 · 순서 · 값 검사와 빠른 관절 조회는 그대로다.
바꾼 것:
  - 큰 이동(move_to)도 응답을 기다리지 않고 보낸다. 원본은 보내는 동안 약 1.5 s 막혀 그동안 stop도 못 받았다.
  - 연결이 끊기면 움직이는 중일 때만 stop()을 보낸다(원본은 PC 쪽 프록시가 하던 일). 확인하지 못하면 보낸다.
  - 잠금 파일로 시리얼 포트를 한 프로그램만 쓰게 한다. 잠금을 모르는 프로그램이 포트를 열고 있어도 시작하지 않는다.
  - 팔을 처음 움직이기 전에 <잠금 파일>.hold를 만든다. 이 파일이 있으면 교환(Phony)이 시작되지 않는다.
    사람이 지우거나, --return-home이면 confirm_home으로 HOME을 확인했을 때 지운다.
  - --return-home · --refuse-hold이면 이 파일이 남아 있을 때 시작하지 않는다. ping은 이 파일이 있는지(hold)도 알려 준다.
  - 서보 힘 풀기(release)와 진단 명령은 넣지 않았다.
"""
import argparse
import fcntl
import json
import math
import os
import signal
import socket
import threading
import time

LIMIT_DEG = [168.0, 140.0, 131.78, 148.97, 143.24, 162.72]     # RL 기구학 한계(± 대칭)
FAST_TIMEOUT_S, FAST_TRIES = 0.06, 6                            # 관절 조회 한 번의 대기와 시도 수


STILL_DEG = 0.5                                                 # 0.2 s 사이 관절이 이보다 덜 움직이면 선 것


def farthest(a, b):
    return max(abs(a[i] - b[i]) for i in range(6))


def say(text):
    """터미널이 끊겨 출력할 수 없어도 하던 일(정지 · watchdog)을 계속한다."""
    try:
        print(text, flush=True)
    except OSError:
        pass


# ---- 가짜 로봇: 정해진 속도로 목표까지 곧게 움직이고, stop이면 그 자리에 선다 ----
class FakeRobot:
    def __init__(self, deg_per_s, ends=()):
        self.rate = deg_per_s
        self.ends = list(ends)                       # 명령 순서대로 실제 도착할 관절각(실물 기록). None이면 명령대로
        self.start = self.goal = [0.0] * 6
        self.t0 = time.monotonic()
        self.gripper = 100
        self.log = []                                # [종류, 값]. dry_state로 본다

    def _progress(self):
        distance = farthest(self.start, self.goal)
        if distance == 0:
            return 1.0
        return min(1.0, (time.monotonic() - self.t0) * self.rate / distance)

    def angles(self):
        s = self._progress()
        return [self.start[i] + (self.goal[i] - self.start[i]) * s for i in range(6)]

    def moving(self):
        return self._progress() < 1.0

    def send(self, q, speed):
        end = self.ends.pop(0) if self.ends else None
        self.start, self.goal, self.t0 = self.angles(), list(end or q), time.monotonic()
        self.log.append(["send", list(q)])

    def stop(self):
        self.start = self.goal = self.angles()
        self.log.append(["stop", self.angles()])

    def set_gripper(self, value, speed):
        self.gripper = value
        self.log.append(["gripper", value])

    def gripper_state(self):
        return self.gripper, False

    def servo_temps(self):
        return [30] * 6, [0] * 6


# ---- 실물 로봇 ----
class RealRobot:
    def __init__(self, port, baud):
        from pymycobot.common import ProtocolCode
        from pymycobot.mycobot280 import MyCobot280
        self.code = ProtocolCode
        self.mc = MyCobot280(port, baud)
        self.mc.thread_lock = True

    def angles(self):
        """관절각. 기본 조회는 명령 직후 0.5 s씩 기다릴 수 있어, 짧게 기다리고 다시 묻는다."""
        mc, genre = self.mc, self.code.GET_ANGLES
        for _ in range(FAST_TRIES):
            with mc.lock:
                command, _, _ = super(type(mc), mc)._mesg(genre)
                mc._serial_port.reset_input_buffer()
                mc._write(mc._flatten(command))
                data = mc._read(genre, timeout=FAST_TIMEOUT_S)
                good = bool(data) and len(data) >= 4 and data[3] == genre
                values = mc._process_received(data, genre) if good else None
            if values and len(values) == 6:
                return six([mc._int2angle(v) for v in values])
        raise RuntimeError(f"get_angles failed {FAST_TRIES} times")

    def moving(self):
        return self.mc.is_moving() == 1

    def send(self, q, speed):
        self.mc.send_angles(q, speed, _async=True)

    def stop(self):
        self.mc.stop()

    def set_gripper(self, value, speed):
        self.mc.set_gripper_value(value, speed)

    def gripper_state(self):
        return self.mc.get_gripper_value(), bool(self.mc.is_gripper_moving())

    def servo_temps(self):
        return self.mc.get_servo_temps(), self.mc.get_servo_status()


# ---- 요청 값 검사 ----
def number(x):
    return not isinstance(x, bool) and isinstance(x, (int, float)) and math.isfinite(x)


def six(values):
    if not isinstance(values, (list, tuple)) or len(values) != 6 or not all(map(number, values)):
        raise ValueError(f"six finite numbers expected, got {values!r}")
    return [float(x) for x in values]


def target_of(request):
    q = six(request.get("angles"))
    for i in range(6):
        if abs(q[i]) > LIMIT_DEG[i]:
            raise ValueError(f"J{i + 1} {q[i]:.2f} deg is outside +-{LIMIT_DEG[i]}")
    return q


def number_of(request, name):
    value = request.get(name)
    if not number(value):
        raise ValueError(f"{name} must be a number")
    return value


def speed_of(request, cap):
    speed = request.get("speed")
    if isinstance(speed, bool) or not isinstance(speed, int) or not 1 <= speed <= cap:
        raise ValueError(f"speed must be an integer in 1..{cap}")
    return speed


class Relay:
    def __init__(self, robot, args):
        self.robot = robot
        self.args = args
        self.lock = threading.Lock()
        self.last_seq = None
        self.last_command = time.monotonic()
        self.last_request = time.monotonic()
        self.closing = False
        self.sockets = []                  # 끝낼 때 닫아서 기다리는 중인 accept · 읽기를 깨운다

    def close(self):
        """새 명령을 받지 않고 끝낸다. 다른 스레드에서 부른다."""
        self.closing = True
        for sock in list(self.sockets):
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    def handle(self, request):
        if self.closing:
            raise RuntimeError("the relay is closing")
        command = request.get("cmd")
        robot, args = self.robot, self.args
        if command == "ping":
            return {"dry_run": args.dry_run, "max_step_deg": args.max_step_deg,
                    "session": args.session, "hold": os.path.exists(args.lock_file + ".hold")}
        if command == "get_angles":
            return {"angles": robot.angles()}
        if command == "is_moving":
            return {"moving": robot.moving()}
        if command == "stop":
            robot.stop()
            return {}
        if command == "get_servo_temps":
            temps, status = robot.servo_temps()
            return {"temps": temps, "status": status}
        if command == "get_gripper":
            value, moving = robot.gripper_state()
            return {"value": value, "moving": moving}
        if command == "gripper":
            value = request.get("value")
            if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
                raise ValueError("value must be an integer in 0..100")
            robot.set_gripper(value, speed_of(request, args.max_speed))
            return {}
        if command == "reset_seq":
            self.last_seq = None
            return {}
        if command == "step":
            q, speed, seq = target_of(request), speed_of(request, args.max_speed), request.get("seq")
            if isinstance(seq, bool) or not isinstance(seq, int):
                raise ValueError("seq must be an integer")
            if self.last_seq is not None and seq <= self.last_seq:
                raise ValueError(f"seq {seq} is not after {self.last_seq}")
            step = farthest(q, robot.angles())
            if step > args.max_step_deg:
                raise ValueError(f"step {step:.1f} deg is over {args.max_step_deg}")
            self.mark_moved()
            robot.send(q, speed)
            self.last_seq = seq
            return {}
        if command == "move_to":
            q, speed = target_of(request), speed_of(request, args.max_move_speed)
            self.mark_moved()
            robot.send(q, speed)
            return {}
        if command == "confirm_home":
            return {"home": self.confirm_home(number_of(request, "tolerance_deg"))}
        if command == "dry_state" and args.dry_run:
            return {"angles": robot.angles(), "moving": robot.moving(), "log": robot.log}
        raise ValueError(f"unknown cmd {command!r}")

    def mark_moved(self):
        """팔이 홈을 떠난다는 표시. 남기지 못하면 예외가 나고 팔을 움직이지 않는다."""
        if not self.args.dry_run:
            open(self.args.lock_file + ".hold", "a").close()

    def confirm_home(self, tolerance_deg):
        """모든 관절이 0도 근처에서 멈춰 있으면 팔이 홈을 떠났다는 표시를 지운다. → 홈인가."""
        before = self.robot.angles()
        time.sleep(0.2)
        now = self.robot.angles()
        if (self.robot.moving() or farthest(before, now) >= STILL_DEG
                or farthest(now, [0.0] * 6) > tolerance_deg):
            return False
        hold = self.args.lock_file + ".hold"
        if not self.args.dry_run and os.path.exists(hold):
            os.remove(hold)
        return True

    def stop_if_moving(self, why):
        with self.lock:
            try:
                moving = self.robot.moving()
            except Exception:
                moving = True
            if moving:
                self.robot.stop()
                say(f"{why}: stop()")

    def settle(self, timeout_s=2.0):
        """팔을 세우고, 관절각이 더 바뀌지 않는지 확인한다. → 섰는가."""
        deadline, before = time.monotonic() + timeout_s, None
        with self.lock:
            while time.monotonic() < deadline:
                try:
                    moving, now = self.robot.moving(), self.robot.angles()
                    if moving:
                        self.robot.stop()
                        now = None
                    elif before and farthest(before, now) < STILL_DEG:
                        return True
                    before = now
                except Exception as exc:
                    say(f"settle: {exc}")
                    before = None
                    try:
                        self.robot.stop()
                    except Exception:
                        pass
                time.sleep(0.2)
        return False

    def watchdog(self):
        """움직이는 중에 watchdog_s 동안 요청이 없으면 멈춘다."""
        while True:
            time.sleep(0.2)
            if time.monotonic() - self.last_command > self.args.watchdog_s:
                try:
                    self.stop_if_moving("watchdog")
                except Exception as exc:
                    say(f"watchdog error: {exc}")
                self.last_command = time.monotonic()

    def exit_when_unused(self):
        """켠 쪽이 사라져 요청이 오래 없으면 스스로 끝난다. 팔과 잠금 파일을 계속 쥐고 있지 않게 한다."""
        while time.monotonic() - self.last_request < self.args.idle_exit_s:
            time.sleep(0.2)
        say("no request: closing")
        self.close()

    def serve(self, conn):
        stream = conn.makefile("rwb")
        try:
            for line in stream:
                self.last_command = self.last_request = time.monotonic()
                request = {}
                try:
                    request = json.loads(line)
                    with self.lock:
                        answer = {"ok": True, **self.handle(request)}
                except Exception as exc:
                    answer = {"ok": False, "error": str(exc)}
                answer["id"] = request.get("id") if isinstance(request, dict) else None
                stream.write((json.dumps(answer) + "\n").encode())
                stream.flush()
        except (ConnectionError, OSError) as exc:
            say(f"connection error: {exc}")
        finally:
            try:
                self.stop_if_moving("client gone")
            except Exception as exc:
                say(f"stop failed: {exc}")
            conn.close()


def port_users(port):
    """팔 시리얼 포트를 열고 있는 다른 프로세스 번호(같은 사용자 것만 보인다)."""
    port, users = os.path.realpath(port), []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            for fd in os.listdir(f"/proc/{pid}/fd"):
                if int(pid) != os.getpid() and os.path.realpath(f"/proc/{pid}/fd/{fd}") == port:
                    users.append(int(pid))
                    break
        except OSError:
            continue
    return users


def take_arm(path, port, refuse_hold):
    """잠금 파일을 잡는다. 다른 프로그램이 팔을 쓰고 있으면 연결하지 않고 끝난다.

    refuse_hold: 앞 작업이 팔을 홈이 아닌 곳에 두고 끝났다는 표시가 있을 때도 끝난다.
    """
    try:
        lock_file = open(path, "a")
        fcntl.flock(lock_file, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        say(f"[ARM_IN_USE] {path}: {exc}")
        raise SystemExit(75) from None
    if refuse_hold and os.path.exists(path + ".hold"):
        say(f"[ARM_IN_USE] {path}.hold: the arm was left away from home, a person must check it")
        raise SystemExit(75)
    users = port_users(port)
    if users:
        say(f"[ARM_IN_USE] pid {users} opened {port}")
        raise SystemExit(75)
    return lock_file


SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)


def main():
    # 종료 신호는 전용 스레드가 기다린다(아래 sigwait). 보통의 처리 함수는 accept · 읽기에 막 들어가는 순간에 온 신호를 놓친다.
    # 막는 것은 다른 스레드가 생기기 전에 해야 한다. pymycobot은 불러올 때 스레드를 만드는데, 그쪽으로 신호가 가면
    # 팔을 세우지 못하고 죽는다.
    signal.pthread_sigmask(signal.SIG_BLOCK, SIGNALS)
    ap = argparse.ArgumentParser()
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=5099)
    ap.add_argument("--serial", default="/dev/ttyJETCOBOT")
    ap.add_argument("--baud", type=int, default=1000000)
    ap.add_argument("--max-step-deg", type=float, default=15.0)
    ap.add_argument("--max-speed", type=int, default=50)
    ap.add_argument("--max-move-speed", type=int, default=30)
    ap.add_argument("--watchdog-s", type=float, default=5.0)
    ap.add_argument("--idle-exit-s", type=float, default=0.0,
                    help="요청이 이만큼 없으면 팔을 세우고 끝남. 0이면 끝나지 않음")
    ap.add_argument("--session", default="", help="켠 쪽이 정한 이름. ping이 돌려준다")
    ap.add_argument("--return-home", action="store_true",
                    help="회차가 끝나면 홈으로 돌아오는 방식. 앞 작업의 .hold가 남아 있으면 시작하지 않는다")
    ap.add_argument("--refuse-hold", action="store_true",
                    help="앞 작업의 .hold가 남아 있으면 시작하지 않는다(--return-home 없이도)")
    ap.add_argument("--lock-file", default="/tmp/jetcobot_serial.lock")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--dry-run-deg-per-s", type=float, default=60.0)
    ap.add_argument("--dry-run-ends", help="가짜 로봇이 명령마다 실제 도착할 관절각 목록(JSON)")
    args = ap.parse_args()

    if args.dry_run:
        ends = []
        if args.dry_run_ends:
            with open(args.dry_run_ends, encoding="utf-8") as f:
                ends = json.load(f)
        robot = FakeRobot(args.dry_run_deg_per_s, ends)
    else:
        args.arm_lock = take_arm(args.lock_file, args.serial, args.return_home or args.refuse_hold)      # 끝날 때까지 열어 둔다
        robot = RealRobot(args.serial, args.baud)
    relay = Relay(robot, args)
    threading.Thread(target=lambda: (signal.sigwait(SIGNALS), relay.close()), daemon=True).start()
    listen(relay, args)
    say(f"[RELAY_CLOSED] still={relay.settle()}")


def listen(relay, args):
    threading.Thread(target=relay.watchdog, daemon=True).start()
    if args.idle_exit_s > 0:
        threading.Thread(target=relay.exit_when_unused, daemon=True).start()
    server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    server.bind((args.host, args.port))
    server.listen(1)
    relay.sockets.append(server)
    host, port = server.getsockname()
    say(f"relay listening {host}:{port} dry_run={args.dry_run}")
    while not relay.closing:
        try:
            conn, _ = server.accept()
        except OSError:
            if relay.closing:
                break
            raise
        relay.sockets[1:] = [conn]
        if relay.closing:
            break
        # 상대가 말없이 사라져도(망 끊김) 약 11 s 안에 연결을 정리해 다음 연결을 받는다.
        conn.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for option, value in (("TCP_KEEPIDLE", 5), ("TCP_KEEPINTVL", 2), ("TCP_KEEPCNT", 3)):
            conn.setsockopt(socket.IPPROTO_TCP, getattr(socket, option), value)
        relay.serve(conn)


if __name__ == "__main__":
    main()
