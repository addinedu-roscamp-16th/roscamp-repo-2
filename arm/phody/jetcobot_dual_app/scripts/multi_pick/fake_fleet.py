"""시험용 가짜 관제(fleet). 팀 UI가 나오기 전까지 터미널에서 Phody에 명령을 보낸다.

작업 지시: docs/worklog/2026-11-26_fleet연결_작업지시.md (단계 7)

실행 (jazzy + ~/phody_fleet_ws source, 앱과 같은 ROS_DOMAIN_ID):
    python3 ~/pinky_ws/src/jetcobot_dual/jetcobot_dual_app/scripts/multi_pick/fake_fleet.py

명령:
    mode NORMAL | mode TEST      두 팔에 set_mode
    fill N [kind]                kind(기본 choco_bar) N개 담기 목표
    fill N kind N kind ...       여러 종류를 목표 하나로 (12-04, 예: fill 2 mentos 1 choco_bar)
    cancel                       진행 중 목표 취소 (Phody: 멈춘 뒤 C = 초기화)
    resume [left|right]          이어서 하기 (Phody: U와 같음, 기본 left)
    lock off|on [left|right]     락 해제 / 잠금 (해제 = 두 팔 see_center + 그리퍼 열기, 기본 left)
    fault [left|right]           장애 처리 완료 (기본 left)
    force left|right KIND [KEY [VALUE]]  12-09 시험 모드 강제 입력(ForceInput). KIND = STATE · CONDITION · CLEAR
                                 예: force left STATE ERROR test / force left CLEAR ERROR / force left CLEAR
    hb off | hb on               관제 신호(/fleet/heartbeat, 0.5초마다) 멈추기 / 다시 보내기
    estop on | estop off         12-16 비상정지(/safety/estop, LATCHED) 걸기 / 풀기. 켜질 때 off를 한 번 보낸다
                                 (estop 노드 대역, 7회차 2-2절 8번)
    state                        두 팔 상태 한 번 출력
    quit
"""
import sys
import threading
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from fleet_link import ARMS, PENDING_NAMES, _load_yaml, contract_path, qos_from_contract  # noqa: E402

HELP = ('commands: mode NORMAL|TEST, fill N [kind] [N kind ...], cancel, resume [arm], lock off|on [arm], '
        'fault [arm], force left|right KIND [KEY [VALUE]], hb off|on, estop on|off, state, quit')
SIDES = ('left', 'right')
DEFAULT_KIND = 'choco_bar'  # 팀 상품 코드 (PH-01)
SENDING = object()  # goal sent, handle not back yet (ClientGoalHandle == str raises)


def parse_command(line):
    """입력 한 줄 -> (명령, 인자들) 또는 ('error', 설명)."""
    words = line.split()
    if not words:
        return ('none',)
    cmd, args = words[0].lower(), words[1:]
    if cmd == 'mode' and len(args) == 1:
        return ('mode', args[0].upper())
    if cmd == 'fill' and len(args) in (1, 2):
        try:
            count = int(args[0])
        except ValueError:
            return ('error', f'count must be a number: {args[0]!r}')
        return ('fill', count, args[1] if len(args) == 2 else DEFAULT_KIND)
    if cmd == 'fill' and len(args) >= 4 and len(args) % 2 == 0:
        # 12-04: 여러 종류 = 목표 하나에 OrderItem 여러 개 (팀 central과 같은 모양)
        items = []
        for count, kind in zip(args[::2], args[1::2]):
            try:
                items.append((kind, int(count)))
            except ValueError:
                return ('error', f'count must be a number: {count!r}')
        return ('fill_items', items)
    if cmd in ('resume', 'fault') and len(args) <= 1 and (not args or args[0].lower() in SIDES):
        return (cmd, f'arm_{args[0].lower() if args else "left"}')
    if (cmd == 'lock' and len(args) in (1, 2) and args[0].lower() in ('off', 'on') and
            (len(args) == 1 or args[1].lower() in SIDES)):
        return ('lock', args[0].lower() == 'on', f'arm_{args[1].lower() if len(args) == 2 else "left"}')
    if cmd == 'force' and 2 <= len(args) and args[0].lower() in SIDES:
        # 12-09 RQ-H1: force <arm> <kind> [key] [value ...] (value는 띄어쓰기 포함 나머지 전부)
        key = args[2] if len(args) > 2 else ''
        if key.upper() in ('ERROR', 'PAUSED'):   # 12-09: 'clear error'도 받게 (fleet은 대문자 key)
            key = key.upper()
        return ('force', f'arm_{args[0].lower()}', args[1].upper(), key, ' '.join(args[3:]))
    if cmd == 'hb' and len(args) == 1 and args[0].lower() in ('off', 'on'):
        return ('hb', args[0].lower() == 'on')
    if cmd == 'estop' and len(args) == 1 and args[0].lower() in ('off', 'on'):
        return ('estop', args[0].lower() == 'on')
    if cmd in ('cancel', 'state', 'quit', 'exit', 'help') and not args:
        return ('quit',) if cmd == 'exit' else (cmd,)
    return ('error', HELP)


def arm_label(arm_id):
    """arm_left -> 'LEFT ', arm_right -> 'RIGHT', '' -> 'PHODY'."""
    return {'arm_left': 'LEFT ', 'arm_right': 'RIGHT'}.get(arm_id, 'PHODY')


def items_text(items):
    return ', '.join(f'{item.kind} x{item.count}' for item in items) or '-'


class FakeFleet:
    def __init__(self, out=print, node_name='phody_fake_fleet'):
        self.out = out
        self.node_name = node_name
        self.order_number = 0
        self._lock = threading.Lock()
        self._goal_handle = None
        self._requested = 0
        self._last_feedback = {}   # arm_id -> (phase, placed)
        self._last_state = {}      # arm_id -> (state, detail)
        self._boot = {}            # arm_id -> boot_id (바뀌면 [초기화] = 앱 또는 브리지 재시작)
        self.results = []          # 받은 결과 (시험용)
        self._context = self._node = self._executor = self._thread = None

    # ---- 켜고 끄기 ----
    def start(self):
        import rclpy
        from fleet_interfaces.action import FillBasket
        from fleet_interfaces.msg import ArmState
        from fleet_interfaces.srv import ForceInput, RobotCommand, SetLock, SetMode, SetPause
        from rclpy.action import ActionClient
        from rclpy.executors import MultiThreadedExecutor

        contract = _load_yaml(contract_path())
        state_entry = next(t for t in contract['topics'] if t['key'] == 'arm_state')  # contract 0.9 (PH-02)
        mode_name = next(s for s in contract['services'] if s['key'] == 'robot_set_mode')['name']
        fill_name = next(a for a in contract['actions'] if a['key'] == 'fill_basket')['name']
        services = {s['key']: s['name'] for s in contract['services']}
        qos = qos_from_contract(contract, state_entry['qos'])

        self._context = rclpy.Context()
        rclpy.init(context=self._context)
        self._node = rclpy.create_node(self.node_name, context=self._context)
        self._mode_clients = {arm: self._node.create_client(SetMode, mode_name.replace('{robot}', arm))
                              for arm in ARMS}
        self._fill = ActionClient(self._node, FillBasket, fill_name)
        self._admin_clients = {}
        for arm in ARMS:
            self._admin_clients[('lock', arm)] = self._node.create_client(
                SetLock, services['robot_set_lock'].replace('{robot}', arm))
            self._admin_clients[('fault', arm)] = self._node.create_client(
                RobotCommand, services['arm_fault_resolved'].replace('{arm}', arm))
            self._admin_clients[('resume', arm)] = self._node.create_client(   # 12-02: contract 1.3
                SetPause, services['arm_set_pause'].replace('{arm}', arm))
            self._admin_clients[('force', arm)] = self._node.create_client(    # 12-09 RQ-H1
                ForceInput, services['robot_force'].replace('{robot}', arm))
        for arm in ARMS:
            self._node.create_subscription(ArmState, state_entry['name'].replace('{arm}', arm),
                                           self._on_state, qos)
        # 11-27: 관제 신호. 진짜 관제처럼 0.5초마다 보낸다(통신 규칙 HEARTBEAT).
        from std_msgs.msg import Header
        hb = next(t for t in contract['topics'] if t['key'] == 'heartbeat')
        self._hb_pub = self._node.create_publisher(Header, hb['name'], qos_from_contract(contract, hb['qos']))
        self.heartbeat_on = True
        self._node.create_timer(0.5, self._send_heartbeat)
        # 12-16 RQ-H8: estop 노드 대역. contract 1.10 키 estop(LATCHED)으로 켜질 때 해제 값을 한 번 낸다.
        from fleet_interfaces.msg import EStop
        es = next(t for t in contract['topics'] if t['key'] == 'estop')
        self._estop_pub = self._node.create_publisher(EStop, es['name'], qos_from_contract(contract, es['qos']))
        self.send_estop(False)
        self._executor = MultiThreadedExecutor(context=self._context)
        self._executor.add_node(self._node)
        self._thread = threading.Thread(target=self._executor.spin, name='fake_fleet', daemon=True)
        self._thread.start()

    def _send_heartbeat(self):
        from std_msgs.msg import Header
        if self.heartbeat_on:
            self._hb_pub.publish(Header(stamp=self._node.get_clock().now().to_msg(), frame_id='fleet'))

    def send_estop(self, active):
        """/safety/estop을 낸다. 값이 바뀔 때마다 새 stamp(같은 stamp = 같은 정지로 보고 무시됨)."""
        from fleet_interfaces.msg import EStop
        msg = EStop(active=bool(active), source=EStop.SOURCE_ADMIN,
                    stamp=self._node.get_clock().now().to_msg())
        self._estop_pub.publish(msg)
        self.out(f'[ESTOP] /safety/estop active={str(bool(active)).lower()}')

    def stop(self):
        if self._executor is not None:
            self._executor.shutdown()
        if self._thread is not None:
            self._thread.join()
        if self._node is not None:
            self._node.destroy_node()
        if self._context is not None and self._context.ok():
            self._context.shutdown()
        self._context = self._node = self._executor = self._thread = None

    # ---- 명령 ----
    def send_mode(self, mode):
        from fleet_interfaces.srv import SetMode

        for arm, client in self._mode_clients.items():
            if not client.service_is_ready():
                self.out(f'[MODE ] {arm}: set_mode server not found')
                continue
            request = SetMode.Request(request_id=str(uuid.uuid4()), mode=mode)
            future = client.call_async(request)
            future.add_done_callback(lambda f, arm=arm: self._on_mode_reply(arm, f))

    def _on_mode_reply(self, arm, future):
        reply = future.result()
        text = 'accepted' if reply.accepted else f'rejected {reply.reason} {reply.detail}'.rstrip()
        self.out(f'[MODE ] {arm} {text}')

    def send_admin(self, name, arm, locked=None, force=None):
        from fleet_interfaces.srv import ForceInput, RobotCommand, SetLock, SetPause

        client = self._admin_clients[(name, arm)]
        if not client.service_is_ready():
            self.out(f'[ADMIN] {arm} {name}: server not found')
            return
        rid = str(uuid.uuid4())
        if name == 'lock':
            # 가짜 관제라 관리자 확인(confirm_drop)은 늘 한 것으로 보낸다.
            request = SetLock.Request(request_id=rid, robot_id=arm, locked=locked, confirm_drop=True)
            label = 'lock ' + ('on' if locked else 'off')
        elif name == 'force':
            kind, key, value = force
            request = ForceInput.Request(request_id=rid, robot_id=arm, kind=kind, key=key, value=value)
            label = f'force {kind} {key} {value}'.rstrip()
        elif name == 'resume':
            request = SetPause.Request(request_id=rid, paused=False)   # [복구] (12-02, contract 1.3)
            label = name
        else:
            request = RobotCommand.Request(request_id=rid, robot_id=arm)
            label = name
        future = client.call_async(request)
        future.add_done_callback(lambda f: self._on_admin_reply(arm, label, f))

    def _on_admin_reply(self, arm, label, future):
        reply = future.result()
        text = 'accepted' if reply.accepted else f'rejected {reply.reason} {reply.detail}'.rstrip()
        self.out(f'[ADMIN] {arm} {label} {text}')

    def send_fill(self, count, kind=DEFAULT_KIND):
        self.send_fill_items([(kind, count)])

    def send_fill_items(self, items):
        """items [(kind, count)] -> FillBasket 목표 하나 (12-04 여러 종류)."""
        from fleet_interfaces.action import FillBasket
        from fleet_interfaces.msg import OrderItem

        with self._lock:
            if self._goal_handle is not None:
                self.out('[GOAL ] a goal is still running; cancel it first')
                return
            if not self._fill.server_is_ready():
                self.out('[GOAL ] /workcell/fill_basket server not found (app with fleet:=true?)')
                return
            self.order_number += 1
            order_id = f'O-TEST-{self.order_number:04d}'
            self._requested = sum(count for _, count in items)
            self._last_feedback = {}
            self._goal_handle = SENDING
        # robot_id: 바구니를 실은 Pode. 가짜 관제라 비워 둔다.
        goal = FillBasket.Goal(order_id=order_id, robot_id='', station_id='WORK',
                               items=[OrderItem(kind=kind, count=count) for kind, count in items])
        self.out(f'[GOAL ] {order_id} sent: {", ".join(f"{kind} x{count}" for kind, count in items)}')
        future = self._fill.send_goal_async(goal, feedback_callback=self._on_feedback)
        future.add_done_callback(self._on_goal_response)

    def _on_goal_response(self, future):
        handle = future.result()
        if not handle.accepted:  # Phody는 항상 받는다. 받지 않으면 결과도 없음
            with self._lock:
                self._goal_handle = None
            self.out('[GOAL ] not accepted')
            return
        with self._lock:
            self._goal_handle = handle
        handle.get_result_async().add_done_callback(self._on_result)

    def _on_feedback(self, message):
        fb = message.feedback
        # 12-04 contract 1.5: feedback placed(종류별 누적). 1.5 전 빌드에는 칸이 없다.
        kinds = tuple((item.kind, item.count) for item in getattr(fb, 'placed', ()))
        key = (fb.phase, fb.placed_total, kinds)
        with self._lock:
            if self._last_feedback.get(fb.arm_id) == key:
                return
            self._last_feedback[fb.arm_id] = key
            requested = self._requested
        detail = f' ({", ".join(f"{kind} x{n}" for kind, n in kinds)})' if kinds else ''
        self.out(f'[{arm_label(fb.arm_id)}] {fb.phase:<10} placed {fb.placed_total}/{requested}{detail}')

    def _on_result(self, future):
        reply = future.result()
        result = reply.result
        with self._lock:
            self._goal_handle = None
            self.results.append(result)
        self.out(f'[RESULT] success={result.success} placed={items_text(result.placed)} '
                 f'missing={items_text(result.missing)} uncertain={items_text(result.uncertain)} '
                 f'reason={result.reason or "-"}')

    def cancel(self):
        with self._lock:
            handle = self._goal_handle
        if handle is None or handle is SENDING:
            self.out('[GOAL ] no running goal')
            return
        self.out('[GOAL ] cancel requested')
        handle.cancel_goal_async()

    def _on_state(self, msg):
        key = (msg.state, msg.detail, msg.mode, msg.lock, msg.holding, tuple(msg.forced))
        with self._lock:
            old_boot = self._boot.get(msg.arm_id)
            self._boot[msg.arm_id] = msg.boot_id
        if old_boot is not None and old_boot != msg.boot_id:
            # 진짜 관제는 여기서 set_mode를 다시 보낸다. 가짜 관제는 알리기만 한다.
            self.out(f'[BOOT ] {arm_label(msg.arm_id).strip()} boot_id changed '
                     f'({old_boot[:8]} -> {msg.boot_id[:8]}): restart; send mode again')
        with self._lock:
            if self._last_state.get(msg.arm_id) == key:
                return
            self._last_state[msg.arm_id] = key
        self.out(f'[STATE] {arm_label(msg.arm_id).strip()}={msg.state}'
                 + (f' ({msg.detail})' if msg.detail else '')
                 + f' mode={msg.mode or "-"} lock={"on" if msg.lock else "OFF"}'
                 + (' holding' if msg.holding else '')
                 + (f' forced={list(msg.forced)}' if msg.forced else ''))

    def print_state(self):
        with self._lock:
            states = dict(self._last_state)
        if not states:
            self.out('[STATE] no arm state received yet')
            return
        self.out('[STATE] ' + '  '.join(
            f'{arm_label(arm).strip()}={state}' + (f' ({detail})' if detail else '')
            for arm, (state, detail, *_rest) in sorted(states.items())))


def main():
    fleet = FakeFleet()
    fleet.start()
    print(HELP, flush=True)
    try:
        while True:
            try:
                line = input()
            except (EOFError, KeyboardInterrupt):
                break
            command = parse_command(line)
            name = command[0]
            if name == 'quit':
                break
            if name == 'mode':
                fleet.send_mode(command[1])
            elif name == 'fill':
                fleet.send_fill(command[1], command[2])
            elif name == 'fill_items':
                fleet.send_fill_items(command[1])
            elif name == 'cancel':
                fleet.cancel()
            elif name in ('resume', 'fault'):
                fleet.send_admin(name, command[1])
            elif name == 'lock':
                fleet.send_admin('lock', command[2], locked=command[1])
            elif name == 'force':
                fleet.send_admin('force', command[1], force=command[2:])
            elif name == 'hb':
                fleet.heartbeat_on = command[1]
                print(f'[HB   ] heartbeat {"on" if command[1] else "OFF (Phody shows HEARTBEAT_LOST after 30 s)"}',
                      flush=True)
            elif name == 'estop':
                fleet.send_estop(command[1])
            elif name == 'state':
                fleet.print_state()
            elif name in ('help', 'error'):
                print(command[1] if name == 'error' else HELP, flush=True)
    finally:
        fleet.stop()


if __name__ == '__main__':
    main()
