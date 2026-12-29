"""Phody ↔ 팀 관제(fleet) 연결 노드.

작업 지시: docs/worklog/2026-11-26_fleet연결_작업지시.md (단계 2: 뼈대)

- 픽 앱 프로세스 안에서 자기 ROS 노드와 실행기 스레드로 돈다.
- 앱 상태는 SnapshotBox로 읽기만 한다. 앱은 메인 스레드에서 매 프레임 써 둔다(R13).
- 앱에 시킬 일은 명령 큐에 넣기만 한다. 앱 메인 루프가 pop_commands()로 꺼낸다(R12).
- 단계 4: 팔 상태 /{arm}/state 발행(5 Hz). 단계 5: set_mode. 단계 6: /workcell/fill_basket.
"""
import copy
import queue
import threading
import time
import uuid
from collections import OrderedDict
from pathlib import Path

ARMS = ('arm_left', 'arm_right')
ARM_SIDE = {'arm_left': 'left', 'arm_right': 'right'}  # 팀 이름 -> 앱(WorkState) 이름
MODE_UNKNOWN = 'UNKNOWN'  # 켜질 때 모드(IR-72). SystemMode에는 NORMAL · TEST만 있다.
MODES = ('NORMAL', 'TEST')  # set_mode가 받는 값 (팀 pode_fsm/admin.py와 같음)
MODE_MISMATCH = 'MODE_MISMATCH'
NOT_READY = 'NOT_READY'
UNKNOWN_TARGET = 'UNKNOWN_TARGET'
NOT_TEST_MODE = 'NOT_TEST_MODE'     # 12-09 시험 모드 요청 RQ-H1: 강제 입력은 두 팔 TEST일 때만(IR-63)
NOT_FOUND = 'NOT_FOUND'
NOT_IMPLEMENTED = 'NOT_IMPLEMENTED'
# 12-16 RQ-H8 (contract 1.10): 비상정지 중이거나 /safety/estop 값을 아직 받지 못함. 거절 사유 · 결과 사유 ·
# 팔 상태(ArmState.STATE_ESTOP) 모두 같은 글자.
ESTOP = 'ESTOP'
# 12-09 RQ-H1: ForceInput kind -> 받는 key. 값 뜻은 요청서 2-2절(STATE: ERROR · PAUSED, CONDITION: hide_kind)
FORCE_KEYS = {'STATE': ('ERROR', 'PAUSED'), 'CONDITION': ('hide_kind',)}
FORCE_CLEAR = 'CLEAR'
# 앱에 반영이 들어간 key만 받는다. 아직 없는 key는 NOT_IMPLEMENTED로 거절(받아 놓고 아무 일도 안 하면
# 관리자 화면에 '강제 중'만 보이고 팔은 그대로라서). 12-09 RQ-H2: ERROR · PAUSED. RQ-H5: hide_kind
# (앱이 찍은 결과를 거를 때 hidden_class()로 직접 읽음; CLEAR · NORMAL로 지우면 바로 풀림).
FORCE_APPLIED = frozenset({'ERROR', 'PAUSED', 'hide_kind'})

# 12-09 RQ-H7 (H-8 회신 목록): fleet 모드에서 앱이 찍는 줄 중 이것만 /rosout에도 낸다.
ROSOUT_WARN = ('PRE-MOTION FAILURE', 'timed out', 'gate fault latched', 'PAIR CHECK skipped',
               'Scan move failed', 'AUTO FINE PAUSED', 'STATE: PAUSED', 'FLEET: fleet forced ERROR',
               'FLEET CAPTURE FAILED')
ROSOUT_INFO = ('FLEET GOAL ',)


def rosout_level(line):
    """12-09 RQ-H7: 앱 한 줄 -> 'warn' · 'info' · None."""
    if line.startswith('ERROR ') or any(word in line for word in ROSOUT_WARN):
        return 'warn'
    if 'worker exit=' in line and 'worker exit=0' not in line:
        return 'warn'
    if line.startswith('SCAN ') and ': skipped' in line:
        return 'warn'
    if any(line.startswith(word) for word in ROSOUT_INFO):
        return 'info'
    return None


class RosoutTee:
    """12-09 RQ-H7: stdout은 그대로 쓰고, rosout_level에 맞는 줄만 logger로도 낸다."""

    def __init__(self, stream, logger):
        self._stream, self._logger, self._buffer = stream, logger, ''

    def write(self, text):
        self._stream.write(text)
        self._buffer += text
        *lines, self._buffer = self._buffer.split('\n')
        for line in lines:
            level = rosout_level(line)
            if level is not None:
                try:
                    getattr(self._logger, level)(line[:500])
                except Exception:  # noqa: BLE001 (로그 실패가 앱을 멈추면 안 됨)
                    pass
        return len(text)

    def flush(self):
        self._stream.flush()

    def __getattr__(self, name):
        return getattr(self._stream, name)
LOCK_RELEASED = 'LOCK_RELEASED'   # 락이 풀린 동안 담기 거절 (팀 통합 절차 3.1)
NOT_STOPPED = 'NOT_STOPPED'       # 이어서 하기: 앱이 멈춰 있지 않음 (U와 같은 조건)
RESUME_SAME_PRESS_SEC = 2.0       # 두 팔에 온 이어서 하기를 한 번의 [재개]로 보는 간격
STATION = 'WORK'            # Phody 작업대 (팀 config/robots.yaml)
FEEDBACK_PERIOD_SEC = 0.5
# 피드백 phase (TODO(DECIDE-3): 팀이 값을 정하면 바꾼다)
PHASE_CAPTURING = 'CAPTURING'
PHASE_PICKING = 'PICKING'
PLACE_PHASE = {'STAGE2_ENTER': 'TO_BASKET', 'STAGE3_PLACE': 'PLACING', 'STAGE2_RETURN': 'RETURNING'}
STATE_PERIOD_SEC = 0.2    # 명세 3.5: 팔 상태 약 5 Hz
HEARTBEAT_LOST = 'HEARTBEAT_LOST'   # 11-27 Pode fleet: contract 0.10 사유 코드에 들어올 예정
HEARTBEAT_LOST_SEC = 30.0           # 11-27 Pode fleet: 30초 끊기면 detail에 싣고 작업은 계속
GATE_RESET_SERVICE = '/jetcobot_dual/reset_execution_fault'
BRIDGE_STATE_TOPIC = '/{side}/real_joint_states'  # Pi 브리지 노드가 직접 내보냄(재시작하면 GID가 바뀜)
BRIDGE_CHECK_SEC = 1.0  # 게이트(jetcobot_dual_control) 고장 잠금 해제
GATE_LATCHED_DETAIL = 'gate fault latched (motion canceled); fault_resolved needed'
PENDING_NAMES = Path(__file__).resolve().parents[2] / 'config' / 'fleet_names_pending.yaml'

# 앱 WorkState.arms 값 -> ArmState.state (contract 0.9, 명세 4.5. 11-27 PH-07)
APP_TO_ARM_STATE = {
    'idle': 'IDLE',
    'pick_waiting': 'PICK_WAITING',
    'picking': 'PICKING',
    'place_waiting': 'PLACE_WAITING',  # 물건을 쥐고 바구니 대기
    'placing': 'PLACING',        # B 진입 ~ C ~ B 복귀(바구니 점유). 두 팔 동시에 되지 않는다
    'paused': 'PAUSED',
    'error': 'ERROR',
}
# 11-27 회의: 한 팔이 멈추거나 고장 나면 두 팔 모두 그 상태로 보고한다(arm_state_fields).
# 미세조정 정지(AUTO FINE PAUSED)만으로는 앱이 picking 그대로라 PICKING으로 보인다(P 전까지 정상 대기).
# TODO(PH-11): gripper 칸은 아직 비워 둔다(/{side}/gripper_value를 이 노드가 받지 않음).


def arm_state_fields(snapshot, arm):
    """앱 스냅샷 -> (state, detail). 스냅샷에 팔 상태가 없으면 None.

    11-27 회의: 한 팔이 장애면 두 팔 모두 ERROR, 앱이 멈춰 있으면(P · worker 실패 정지) 두 팔 모두 PAUSED.
    """
    arms = snapshot.get('arms')
    if not arms:
        return None
    side = ARM_SIDE[arm]
    reasons = snapshot.get('reasons') or {}
    if any(state == 'error' for state in arms.values()):
        return 'ERROR', reasons.get('service') or reasons.get(side) or ''
    if snapshot.get('capture_error'):  # 12-09 H-7: capture failed twice -> ERROR until fault_resolved
        return 'ERROR', snapshot['capture_error']
    recovering = snapshot.get('self_recovery')
    if recovering:  # 11-27: Phody's own U retry -> the work state + "self-recovery n/2"
        state = recovering['state'] if arms[side] == 'paused' else APP_TO_ARM_STATE[arms[side]]
        return state, recovering['text']
    if snapshot.get('paused') or any(state == 'paused' for state in arms.values()):
        last = snapshot.get('last_pause') or ('',)
        detail = reasons.get(side) or next((r for r in reasons.values() if r), '') or str(last[0] or '')
        error = snapshot.get('last_error') or ''
        if error and error not in detail:  # 11-27: 일꾼 로그의 마지막 오류 줄
            detail = f'{detail} | {error}' if detail else error
        if snapshot.get('gate_latched'):  # 11-27 (가): 관리자가 fault_resolved를 보내야 함
            detail = f'{GATE_LATCHED_DETAIL}; {detail}' if detail else GATE_LATCHED_DETAIL
        return 'PAUSED', detail
    return APP_TO_ARM_STATE[arms[side]], reasons.get(side) or ''


def app_idle(snapshot):
    """앱이 새 담기 목표를 받을 수 있는 쉬는 상태인가 (작업지시서 단계 6 거절 조건)."""
    arms = snapshot.get('arms')
    return bool(arms) and all(state == 'idle' for state in arms.values()) and not (
        snapshot.get('queue_started') or snapshot.get('paused') or snapshot.get('held') or
        snapshot.get('motion_busy') or snapshot.get('place_busy') or snapshot.get('fleet_goal'))


def not_idle_reasons(snapshot):
    """12-03 log only: which app_idle condition failed (NOT_READY had no detail)."""
    arms = snapshot.get('arms') or {}
    reasons = [f'{arm}={state}' for arm, state in sorted(arms.items()) if state != 'idle']
    if not arms:
        reasons.append('no arm state yet')
    for key, text in (('paused', 'PAUSED (C or resume first)'), ('queue_started', 'queue running'),
                      ('held', 'holding an item'), ('motion_busy', 'pick worker running'),
                      ('place_busy', 'place worker running'), ('fleet_goal', 'goal still open')):
        if snapshot.get(key):
            reasons.append(text)
    return reasons


def fill_feedbacks(snapshot):
    """[(arm_id, phase, placed_total)]: 움직이는 팔마다 하나 (사용자 결정 11-26, 두 팔이면 둘)."""
    goal = snapshot.get('fleet_goal')
    if not goal:
        return []
    placed = int(goal.get('placed', 0))
    if not goal.get('captured'):
        return [('', PHASE_CAPTURING, placed)]
    out = []
    motion_stage = snapshot.get('motion_stage') if snapshot.get('motion_busy') else None
    place_stage = snapshot.get('place_stage') or (motion_stage if motion_stage in PLACE_PHASE else None)
    owner = snapshot.get('basket_owner')
    if place_stage in PLACE_PHASE and owner:
        out.append((f'arm_{owner}', PLACE_PHASE[place_stage], placed))
    active = snapshot.get('active_arm')
    if active and motion_stage and motion_stage not in PLACE_PHASE:
        out.append((f'arm_{active}', PHASE_PICKING, placed))
    return out


def placed_kinds(snapshot):
    """[(kind, n)]: 이 목표에서 두 팔이 담은 종류별 누적 (12-04 contract 1.5 feedback placed, 0은 뺌)."""
    goal = snapshot.get('fleet_goal') or {}
    return [(kind, int(n)) for kind, n in (goal.get('placed_kinds') or {}).items() if n]


def kind_results(items, placed, uncertain):
    """12-04 종류별 결과. items 요청 [(kind, count)], placed · uncertain {kind: n}
    -> (placed [(kind, n)], uncertain [(kind, n)], missing [(kind, n)]). missing = 요청 - placed - uncertain."""
    wanted = {}
    for kind, count in items:
        wanted[kind] = wanted.get(kind, 0) + count
    done = [(kind, int(n)) for kind, n in placed.items() if n]
    held = [(kind, int(n)) for kind, n in uncertain.items() if n]
    missing = [(kind, count - placed.get(kind, 0) - uncertain.get(kind, 0))
               for kind, count in wanted.items()
               if count - placed.get(kind, 0) - uncertain.get(kind, 0) > 0]
    return done, held, missing


def split_placed(items, placed):
    """요청 [(kind, count)]와 담은 수 -> (placed [(kind, n)], missing [(kind, n)]). 요청 순서대로 채운다."""
    done, missing = [], []
    for kind, count in items:
        n = max(0, min(count, placed))
        placed -= n
        if n:
            done.append((kind, n))
        if count - n:
            missing.append((kind, count - n))
    return done, missing


def _load_yaml(path):
    import yaml
    with open(path, encoding='utf-8') as stream:
        return yaml.safe_load(stream)


def contract_path():
    from ament_index_python.packages import get_package_share_directory
    return Path(get_package_share_directory('fleet_interfaces')) / 'contract.yaml'


def qos_from_contract(contract, key):
    from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
    profile = contract['qos_profiles'][key]
    return QoSProfile(depth=int(profile['depth']),
                      reliability=ReliabilityPolicy[profile['reliability'].upper()],
                      durability=DurabilityPolicy[profile['durability'].upper()])


class RequestMemory:
    """같은 request_id에는 같은 답을 돌려주기 위한 기억(IR-21: 최근 32건, 60초)."""

    def __init__(self, max_items=32, ttl_sec=60.0, clock=time.monotonic):
        self.max_items = max_items
        self.ttl_sec = ttl_sec
        self._clock = clock
        self._items = OrderedDict()  # request_id -> (저장 시각, 응답)
        self._lock = threading.Lock()

    def _drop_old(self, now):
        while self._items:
            key, (saved, _) = next(iter(self._items.items()))
            if now - saved <= self.ttl_sec:
                break
            del self._items[key]

    def get(self, request_id):
        """기억한 응답을 돌려준다. 없거나 60초가 지났으면 None."""
        with self._lock:
            self._drop_old(self._clock())
            item = self._items.get(request_id)
            return None if item is None else item[1]

    def put(self, request_id, response):
        with self._lock:
            now = self._clock()
            self._drop_old(now)
            self._items.pop(request_id, None)
            self._items[request_id] = (now, response)
            while len(self._items) > self.max_items:
                self._items.popitem(last=False)


class SnapshotBox:
    """앱(메인 스레드)이 쓰고 fleet 연결 스레드가 읽는 상태 사본."""

    def __init__(self, initial=None):
        self._lock = threading.Lock()
        self._data = copy.deepcopy(initial or {})

    def write(self, data):
        with self._lock:
            self._data = copy.deepcopy(data)

    def read(self):
        with self._lock:
            return copy.deepcopy(self._data)


class FleetLink:
    """fleet 연결 노드 뼈대. start()로 켜고 stop()으로 끈다."""

    def __init__(self, snapshot=None, node_name='phody_fleet_link', estop_required=True):
        self.node_name = node_name
        self.snapshot = snapshot if snapshot is not None else SnapshotBox()
        self.commands = queue.Queue()
        self.mode_requests = {arm: RequestMemory() for arm in ARMS}  # set_mode: 팔마다 따로 (IR-21)
        # 관리 명령도 서비스 · 팔마다 따로 기억한다 (IR-21)
        self.admin_requests = {(name, arm): RequestMemory()
                               for name in ('set_lock', 'fault_resolved', 'resume_arm', 'set_pause_true', 'force')
                               for arm in ARMS}
        self.last_request_id = {arm: '' for arm in ARMS}  # ArmState.last_request_id
        self._last_resume_at = float('-inf')
        self._bridge_gids = {}         # side -> 지금 boot_id 동안 본 브리지 publisher GID
        self._heartbeat_at = None      # 마지막 /fleet/heartbeat 받은 시각 (받은 적 없으면 None)
        self._heartbeat_lost = False
        # 켜질 때 상태 (IR-72, 작업지시서 단계 2)
        self.boot_id = str(uuid.uuid4())
        self.mode = {arm: MODE_UNKNOWN for arm in ARMS}
        self.lock = {arm: True for arm in ARMS}  # 켜질 때 잠김(IR-72). set_lock으로 바뀜
        # 12-09 RQ-H1 · H3 · H4: 강제 입력 key -> value. 두 팔 공용(H-1). 켜질 때 비어 있음(앱 재시작 = 새 FleetLink).
        self.forced = {}
        # 12-09 RQ-H2: 강제 ERROR로 들어간 멈춤. 강제 값을 지워도 남고 fault_resolved로 푼다(값 = detail 사유).
        self.forced_latched = None
        # 12-16 RQ-H8 (요청서 7회차 2-2절): /safety/estop 값. None = 아직 모름 = 정지와 같음(1번).
        # estop_required=False(estop 노드 없는 실행, 2-2절 8번)면 처음부터 정지 아님으로 보고 구독하지 않는다.
        self.estop_required = bool(estop_required)
        self.estop = None if self.estop_required else False
        self.estop_stamp = None        # 마지막으로 받은 EStop.stamp (sec, nanosec)
        self.estop_source = ''
        self.estop_seen_release = False   # 켜진 뒤 active=false를 받은 적 있나 (없이 풀리면 확인 불가)
        self.estop_cleanup = []        # H-15: 해제 뒤 정리할 것. 있으면 ERROR, fault_resolved가 지움
        self._state_lock = threading.Lock()
        self._context = None
        self._node = None
        self._state_pubs = {}
        self._executor = None
        self._thread = None
        self._gate_reset = None    # SetBool client (start()에서 만듦)
        self.kinds = dict(_load_yaml(PENDING_NAMES).get('kinds') or {})  # kind -> YOLO 클래스
        self._goal_lock = threading.Lock()
        self._goal = None          # 진행 중인 담기 목표 {'id', 'done', 'result'}
        self._goal_count = 0
        self._last_feedback = ('', '')  # 12-04: 마지막으로 보낸 feedback (arm_id, phase)
        self._stopping = threading.Event()

    # ---- 앱 ↔ fleet 연결 ----
    def push_command(self, command):
        """fleet 연결 콜백이 앱에 시킬 일을 넣는다. 기다리지 않는다."""
        self.commands.put(command)

    def pop_commands(self):
        """앱 메인 루프가 부른다. 쌓인 명령을 넣은 순서대로 모두 꺼낸다(기다리지 않음)."""
        items = []
        while True:
            try:
                items.append(self.commands.get_nowait())
            except queue.Empty:
                return items

    def read_snapshot(self):
        return self.snapshot.read()

    # ---- 켜고 끄기 ----
    @property
    def node(self):
        return self._node

    def start(self):
        import rclpy
        from rclpy.executors import MultiThreadedExecutor

        # 앱의 다른 ROS 사용과 섞이지 않게 자기 컨텍스트를 쓴다.
        self._context = rclpy.Context()
        rclpy.init(context=self._context)
        self._node = rclpy.create_node(self.node_name, context=self._context)
        self._make_state_publishers()
        self._make_heartbeat()
        self._make_mode_servers()
        self._make_admin_servers()
        self._make_fill_server()
        self._make_estop()
        self._executor = MultiThreadedExecutor(context=self._context)
        self._executor.add_node(self._node)
        self._thread = threading.Thread(target=self._executor.spin, name='fleet_link', daemon=True)
        self._thread.start()

    # ---- 단계 4: 팔 상태 ----
    def _make_state_publishers(self):
        from fleet_interfaces.msg import ArmState
        from rclpy.callback_groups import MutuallyExclusiveCallbackGroup

        # contract 0.9부터 arm_state가 팀 contract에 있다(FIX-1, PH-02). Phody 팔은 ARMS 둘만.
        contract = _load_yaml(contract_path())
        entry = next(item for item in contract['topics'] if item['key'] == 'arm_state')
        qos = qos_from_contract(contract, entry['qos'])
        for arm in ARMS:
            topic = entry['name'].replace('{arm}', arm)
            self._state_pubs[arm] = self._node.create_publisher(ArmState, topic, qos)
        self._node.create_timer(STATE_PERIOD_SEC, self.publish_arm_states,
                                callback_group=MutuallyExclusiveCallbackGroup())
        self._node.create_timer(BRIDGE_CHECK_SEC, self._check_bridges,
                                callback_group=MutuallyExclusiveCallbackGroup())

    # ---- 11-27: 브리지 재시작 = [초기화] -> 새 boot_id (사용자 결정: 앱 재시작 · 브리지 재시작 둘 다) ----
    def _check_bridges(self):
        for side in ARM_SIDE.values():
            infos = self._node.get_publishers_info_by_topic(BRIDGE_STATE_TOPIC.format(side=side))
            self.note_bridge_gids(side, {bytes(info.endpoint_gid) for info in infos})

    def note_bridge_gids(self, side, gids):
        """처음 본 GID는 기억만 한다. 아는 GID가 있는데 새 GID가 나타나면 그 브리지가 다시 켜진 것.

        Wi-Fi 끊김은 같은 프로그램이라 GID가 그대로다(관절 상태 끊김과 구분됨).
        """
        if not gids:
            return False
        seen = self._bridge_gids.get(side)
        if seen is None:
            self._bridge_gids[side] = set(gids)
            return False
        if gids <= seen:
            return False
        self._bridge_gids[side] = set(gids)
        self.restart_boot(f'{side} bridge restarted')
        return True

    def restart_boot(self, why):
        """IR-72 재시작: 새 boot_id, 모드 UNKNOWN, 락 잠김. 앱에는 멈추고 목표를 끝내라고 알린다."""
        with self._state_lock:
            self.boot_id = str(uuid.uuid4())
            self.mode = {arm: MODE_UNKNOWN for arm in ARMS}
            self.lock = {arm: True for arm in ARMS}
            self.last_request_id = {arm: '' for arm in ARMS}
        self.push_command({'type': 'bridge_restart', 'why': why})

    # ---- 12-16 RQ-H8: 비상정지 /safety/estop (contract 1.10) ----
    def _make_estop(self):
        # 2-2절 8번: 켜질 때 값을 로그에 남긴다(실물에서 인자를 빠뜨려 정지를 무시하지 않게).
        print(f'FLEET: estop_required={str(self.estop_required).lower()}'
              + ('' if self.estop_required else ' (no /safety/estop; ESTOP never blocks)'), flush=True)
        if not self.estop_required:
            return
        from fleet_interfaces.msg import EStop

        contract = _load_yaml(contract_path())
        entry = next(item for item in contract['topics'] if item['key'] == 'estop')
        self._node.create_subscription(EStop, entry['name'], self._on_estop,
                                       qos_from_contract(contract, entry['qos']))

    def estop_blocked(self):
        """비상정지 중이거나 값을 아직 모름(None). 움직이는 것은 모두 이것으로 막는다(2-2절 1 · 3번)."""
        with self._state_lock:
            return self.estop is not False

    def add_estop_cleanup(self, items):
        """앱이 정지 순간(또는 정지 중 브리지 재시작) 정리할 것을 넣는다(H-15)."""
        with self._state_lock:
            for item in items:
                if item not in self.estop_cleanup:
                    self.estop_cleanup.append(item)

    def _on_estop(self, msg):
        active = bool(msg.active)
        stamp = (int(msg.stamp.sec), int(msg.stamp.nanosec))
        with self._state_lock:
            was = self.estop
            if was is active and self.estop_stamp == stamp:
                return   # 같은 값 재수신(estop 노드 재시작): 아무것도 바꾸지 않음(EStop.msg 주석)
            self.estop, self.estop_stamp, self.estop_source = active, stamp, str(msg.source)
            dropped = {}
            if active and was is not True:
                # 2-2절 5번: 강제 값을 지운다. 강제 ERROR였으면 해제 뒤 정리할 것(전부터 ERROR).
                if self.forced_latched is not None and 'ERROR before ESTOP' not in self.estop_cleanup:
                    self.estop_cleanup.append('ERROR before ESTOP')
                dropped = dict(self.forced)
                self.forced.clear()
                self.forced_latched = None
            unknown = not active and was is True and not self.estop_seen_release
            if unknown and 'unknown after restart' not in self.estop_cleanup:
                self.estop_cleanup.append('unknown after restart')   # 켜진 뒤 처음 값이 정지였음
            if not active:
                self.estop_seen_release = True
        if active and was is not True:
            print(f'FLEET: ESTOP ON (source {msg.source})'
                  + (f'; forced values cleared: {dropped}' if dropped else ''), flush=True)
            self.push_command({'type': 'estop', 'source': str(msg.source)})
        elif not active and was is True:
            print('FLEET: ESTOP released', flush=True)
            self.push_command({'type': 'estop_release'})
        elif not active and was is None:
            print('FLEET: /safety/estop active=false received (not stopped)', flush=True)

    # ---- 11-27: 관제 신호 /fleet/heartbeat ----
    def _make_heartbeat(self):
        from std_msgs.msg import Header

        contract = _load_yaml(contract_path())
        entry = next(item for item in contract['topics'] if item['key'] == 'heartbeat')
        self._node.create_subscription(Header, entry['name'], self._on_heartbeat,
                                       qos_from_contract(contract, entry['qos']))

    def _on_heartbeat(self, _msg):
        with self._state_lock:
            self._heartbeat_at = time.monotonic()

    def heartbeat_lost(self, now=None):
        """한 번이라도 받은 뒤 HEARTBEAT_LOST_SEC 넘게 끊겼나. 바뀌면 앱 화면에 알린다."""
        now = time.monotonic() if now is None else now
        with self._state_lock:
            lost = self._heartbeat_at is not None and now - self._heartbeat_at > HEARTBEAT_LOST_SEC
            changed = lost != self._heartbeat_lost
            self._heartbeat_lost = lost
        if changed:
            self.push_command({'type': 'heartbeat', 'lost': lost})
        return lost

    def publish_arm_states(self):
        from fleet_interfaces.msg import ArmState

        snapshot = self.read_snapshot()
        lost = self.heartbeat_lost()
        stamp = self._node.get_clock().now().to_msg()
        held = set(snapshot.get('held_arms') or ())
        goal = snapshot.get('fleet_goal') or {}
        for arm, pub in self._state_pubs.items():
            fields = arm_state_fields(snapshot, arm)
            if fields is None:  # 앱이 아직 첫 스냅샷을 쓰지 않음(사용자 승인 11-26)
                return
            msg = ArmState()
            msg.arm_id = arm
            msg.state, msg.detail = self._estop_fields(fields, snapshot)
            if lost:  # 작업은 계속하고 사유만 싣는다
                msg.detail = f'{HEARTBEAT_LOST}; {msg.detail}' if msg.detail else HEARTBEAT_LOST
            # 11-27 PH-07 · PH-11 (contract 0.9 ArmState 칸)
            with self._state_lock:
                msg.boot_id = self.boot_id
                msg.mode = self.mode[arm]
                msg.lock = self.lock[arm]
                msg.last_request_id = self.last_request_id[arm]
                msg.forced = sorted(self.forced)   # 12-09 RQ-H3: 두 팔 모두 같은 목록
            msg.holding = ARM_SIDE[arm] in held        # B · C 동안 상품을 쥔 팔(앱 held_jobs)
            msg.order_id = str(goal.get('order_id') or '')
            msg.placed_total = int(goal.get('placed', 0))  # 이번 담기 목표에서 담은 수(두 팔 합)
            msg.stamp = stamp
            pub.publish(msg)

    def _estop_fields(self, fields, snapshot):
        """12-16 RQ-H8: 비상정지 중이면 ESTOP, 해제 뒤 정리할 것이 있으면 ERROR. 아니면 지금대로."""
        with self._state_lock:
            estop, source = self.estop, self.estop_source
            cleanup = list(self.estop_cleanup)
        if estop is not False:
            if estop is None:
                return ESTOP, 'ESTOP (no value yet)'
            state, detail = fields
            return ESTOP, f'ESTOP ({source}); was {state}' + (f': {detail}' if detail else '')
        if cleanup:
            return 'ERROR', 'after ESTOP: ' + ', '.join(cleanup)
        return self._forced_fields(fields, snapshot)

    def _forced_fields(self, fields, snapshot):
        """12-09 RQ-H2: 강제 값을 (state, detail)에 반영. 실제 error가 먼저(실제 장애 우선)."""
        state, detail = fields
        with self._state_lock:
            latched = self.forced_latched
            paused = self.forced.get('PAUSED') if 'PAUSED' in self.forced else None
        if state == 'ERROR':
            return state, detail
        if latched is not None:
            text = f'FORCED {latched}'.rstrip()
            if snapshot.get('gate_latched'):
                text = f'{text}; {GATE_LATCHED_DETAIL}'
            return 'ERROR', text
        if paused is not None and state == 'PAUSED':
            text = f'FORCED {paused}'.rstrip()
            return state, f'{text}; {detail}' if detail else text
        return state, detail

    # ---- 단계 5: set_mode ----
    def _make_mode_servers(self):
        from fleet_interfaces.srv import SetMode
        from rclpy.callback_groups import MutuallyExclusiveCallbackGroup

        contract = _load_yaml(contract_path())
        entry = next(item for item in contract['services'] if item['key'] == 'robot_set_mode')
        group = MutuallyExclusiveCallbackGroup()
        for arm in ARMS:
            name = entry['name'].replace('{robot}', arm)
            self._node.create_service(
                SetMode, name,
                lambda request, response, arm=arm: self._on_set_mode(arm, request, response),
                callback_group=group)

    def set_mode(self, arm, request_id, mode):
        """(accepted, reason, detail). 같은 request_id는 다시 반영하지 않고 같은 답 (IR-20 · IR-21)."""
        if request_id:
            seen = self.mode_requests[arm].get(request_id)
            if seen is not None:
                return seen
        if mode in MODES:
            with self._state_lock:
                self.mode[arm] = mode
                if mode == 'NORMAL':
                    self.forced.clear()   # 12-09 RQ-H4 · C-1: 같은 request_id 재요청은 위에서 돌아가 다시 지우지 않음
            reply = (True, '', '')
            if request_id:
                with self._state_lock:
                    self.last_request_id[arm] = request_id
        else:
            reply = (False, MODE_MISMATCH, f'unknown mode {mode!r}')
        if request_id:
            self.mode_requests[arm].put(request_id, reply)
        return reply

    def _on_set_mode(self, arm, request, response):
        response.accepted, response.reason, response.detail = self.set_mode(
            arm, request.request_id, request.mode)
        response.request_id = request.request_id
        return response

    def mode_ready(self):
        """담기 명령을 받아도 되는 모드인가. False면 MODE_MISMATCH로 거절 (IR-72, 단계 6).

        사용자 결정(11-26): 두 팔이 같은 모드(둘 다 NORMAL 또는 둘 다 TEST)일 때만 받는다.
        담기 명령 하나로 두 팔이 같이 움직이므로, 한 팔은 운영(NORMAL) · 한 팔은 시험(TEST)인
        상태는 관제 쪽 실수로 보고 거절한다. UNKNOWN(켜진 뒤 아직 안 받음)도 거절.
        """
        with self._state_lock:
            modes = set(self.mode.values())
        return len(modes) == 1 and modes <= set(MODES)

    # ---- 11-27: 관리 명령 (set_lock · fault_resolved · set_pause) ----
    def _make_admin_servers(self):
        from fleet_interfaces.srv import ForceInput, RobotCommand, SetLock, SetPause
        from rclpy.callback_groups import MutuallyExclusiveCallbackGroup
        from std_srvs.srv import SetBool

        self._gate_reset = self._node.create_client(SetBool, GATE_RESET_SERVICE)

        contract = _load_yaml(contract_path())
        services = {item['key']: item['name'] for item in contract['services']}
        group = MutuallyExclusiveCallbackGroup()
        for arm in ARMS:
            self._node.create_service(
                SetLock, services['robot_set_lock'].replace('{robot}', arm),
                lambda rq, rs, arm=arm: self._answer(rs, rq.request_id, self.set_lock(
                    arm, rq.request_id, rq.locked, rq.confirm_drop)),
                callback_group=group)
            self._node.create_service(
                RobotCommand, services['arm_fault_resolved'].replace('{arm}', arm),
                lambda rq, rs, arm=arm: self._answer(rs, rq.request_id, self.fault_resolved(
                    arm, rq.request_id)),
                callback_group=group)
            # 12-02: contract 1.3 /{arm}/set_pause (SetPause). 임시 /{arm}/resume_arm 대신.
            # 사용자 결정(가): paused=true = P, paused=false = [복구](U).
            self._node.create_service(
                SetPause, services['arm_set_pause'].replace('{arm}', arm),
                lambda rq, rs, arm=arm: self._answer(rs, rq.request_id, self.set_pause(
                    arm, rq.request_id, rq.paused)),
                callback_group=group)
            # 12-09 RQ-H1: /{robot}/force (ForceInput, contract robot_force)
            self._node.create_service(
                ForceInput, services['robot_force'].replace('{robot}', arm),
                lambda rq, rs, arm=arm: self._answer(rs, rq.request_id, self.force(
                    arm, rq.request_id, rq.robot_id, rq.kind, rq.key, rq.value)),
                callback_group=group)

    @staticmethod
    def _answer(response, request_id, reply):
        response.accepted, response.reason, response.detail = reply
        response.request_id = request_id
        return response

    def _admin(self, name, arm, request_id, decide):
        """같은 request_id는 다시 반영하지 않고 같은 답 (IR-21). decide() -> (accepted, reason, detail)."""
        memory = self.admin_requests[(name, arm)]
        if request_id:
            seen = memory.get(request_id)
            if seen is not None:
                return seen
        reply = decide()
        if request_id:
            memory.put(request_id, reply)
            if reply[0]:
                with self._state_lock:
                    self.last_request_id[arm] = request_id
        return reply

    def hidden_class(self):
        """12-09 RQ-H5: 강제 hide_kind 중인 Phody 클래스(없으면 None)."""
        with self._state_lock:
            kind = self.forced.get('hide_kind')
        return self.kinds.get(kind) if kind else None

    def force(self, arm, request_id, robot_id, kind, key, value):
        """12-09 RQ-H1: 시험 모드 강제 입력. 어느 팔 서버로 받아도 두 팔 공용(H-1).

        거절: 다른 팔 이름 UNKNOWN_TARGET, 두 팔이 모두 TEST가 아님 NOT_TEST_MODE,
        모르는 kind · key · 값 NOT_FOUND, 앱 반영이 아직 없는 key NOT_IMPLEMENTED(FORCE_APPLIED).
        CLEAR는 key 검사 없이 그 key(빈 값이면 전부)를 지운다.
        """
        def decide():
            if robot_id != arm:
                return (False, UNKNOWN_TARGET, f'this is {arm}')
            if self.estop_blocked():   # 12-16 RQ-H8: 모드 검사보다 먼저, CLEAR도
                return (False, ESTOP, 'emergency stop')
            with self._state_lock:
                modes = dict(self.mode)
            if any(mode != 'TEST' for mode in modes.values()):
                return (False, NOT_TEST_MODE, 'both arms must be TEST')
            if kind == FORCE_CLEAR:
                with self._state_lock:
                    if key:
                        self.forced.pop(key, None)
                    else:
                        self.forced.clear()
                return (True, '', '')
            if kind not in FORCE_KEYS or key not in FORCE_KEYS[kind]:
                return (False, NOT_FOUND, f'unknown {kind} key {key!r}')
            if key == 'hide_kind' and value not in self.kinds:
                return (False, NOT_FOUND, f'unknown kind {value!r}')
            if key not in FORCE_APPLIED:
                return (False, NOT_IMPLEMENTED, f'{key} not applied in the app yet')
            with self._state_lock:
                self.forced[key] = value
                if key == 'ERROR':
                    self.forced_latched = value
            # 12-09 RQ-H2: 사유를 'fleet '로 시작해 앱이 스스로 풀지 않게(self-recovery 안 함)
            if key == 'ERROR':
                self.push_command({'type': 'forced_error', 'reason': f'fleet forced ERROR: {value}'})
            elif key == 'PAUSED':
                self.push_command({'type': 'pause', 'reason': f'fleet forced PAUSED: {value}'})
            return (True, '', '')
        return self._admin('force', arm, request_id, decide)

    def set_lock(self, arm, request_id, locked, confirm_drop=False):
        """락 (11-27 회의: 우리 안). 해제 = 두 팔 see_center + 그리퍼 열기, 모터 힘 유지.

        해제는 잠김 -> 풀림으로 바뀔 때만 앱에 한 번 시킨다. 다시 잠그면 값만 바꾸고 팔은 안 움직인다.
        쥔 상품 확인(confirm_drop · HOLDING_ITEM)은 fleet이 보내기 전에 한다(PI-27).
        """
        def decide():
            # 12-16 RQ-H8 (H-14): 비상정지 중 해제는 움직임(see_center · 그리퍼 열기)이 따르므로 거절.
            # 다시 잠그기는 값만 바뀌므로 받는다.
            if not locked and self.estop_blocked():
                with self._state_lock:
                    still_locked = self.lock[arm]
                if still_locked:
                    return (False, ESTOP, 'lock release refused during ESTOP')
            with self._state_lock:
                was_locked = self.lock[arm]
                self.lock[arm] = bool(locked)
            if was_locked and not locked:
                self.push_command({'type': 'lock_release', 'arm': ARM_SIDE[arm]})
            return (True, '', '')
        return self._admin('set_lock', arm, request_id, decide)

    def fault_resolved(self, arm, request_id):
        """장애 처리 완료 = 게이트 고장 잠금 해제 요청 (11-27 사용자 결정 (가)).

        관리자가 로봇이 멈춘 것을 확인한 뒤 보낸다. 게이트가 스스로 두 팔 정지 · 새 관절 상태를
        확인한 뒤에만 푼다. 콜백 안에서 기다리지 않고(IR-31) 받았다고 먼저 답한다(답변 2-5 Phody 제안).
        결과는 앱에 넘기고, 팔 상태 detail의 잠금 문구가 사라지는 것으로 보인다.
        TODO(PI-2C): 회의에서 "받음 ≠ 끝남"이 정해지면 다시 본다.
        """
        def decide():
            from std_srvs.srv import SetBool
            if self.estop_blocked():   # 12-16 RQ-H8: 정지 중에는 거절, 해제 뒤 정리(H-15)에만
                return (False, ESTOP, 'emergency stop; release first')
            # 12-16 H-15: 해제 뒤 정리할 것을 지운다. 게이트가 잠겼으면 아래 지금 길로 이어서 푼다.
            with self._state_lock:
                estop_cleared, self.estop_cleanup = self.estop_cleanup, []
            if estop_cleared:
                print(f'FLEET: after-ESTOP cleanup cleared ({", ".join(estop_cleared)})', flush=True)
                snapshot = self.read_snapshot()
                if not snapshot.get('gate_latched') and not snapshot.get('capture_error'):
                    return (True, '', 'after ESTOP cleared')
            # 12-09 RQ-H2: 강제 ERROR는 강제 값을 지운 뒤에만 푼다. 게이트는 잠겼을 때만 부른다.
            with self._state_lock:
                if 'ERROR' in self.forced:
                    return (False, NOT_READY, 'forced ERROR; clear first')
                forced_latched = self.forced_latched is not None
            snapshot = self.read_snapshot()
            capture_error = bool(snapshot.get('capture_error'))
            if capture_error:  # 12-09 H-7: 찍기 실패 ERROR도 fault_resolved로 푼다
                self.push_command({'type': 'capture_error_clear'})
            if (forced_latched or capture_error) and not snapshot.get('gate_latched'):
                with self._state_lock:
                    self.forced_latched = None
                return (True, '', 'capture error cleared' if capture_error and not forced_latched
                        else 'forced ERROR cleared')
            client = self._gate_reset
            if client is None or not client.service_is_ready():
                return (False, NOT_READY, f'{GATE_RESET_SERVICE} not found')
            with self._state_lock:
                self.forced_latched = None
            future = client.call_async(SetBool.Request(data=True))
            future.add_done_callback(self._on_gate_reset)
            return (True, '', 'gate reset requested')
        return self._admin('fault_resolved', arm, request_id, decide)

    def _on_gate_reset(self, future):
        try:
            reply = future.result()
            ok, message = bool(reply.success), str(reply.message)
        except Exception as exc:  # noqa: BLE001 (서비스 실패도 앱에 알림)
            ok, message = False, f'gate reset call failed: {exc}'
        self.push_command({'type': 'gate_reset', 'ok': ok, 'message': message})

    def set_pause(self, arm, request_id, paused):
        """11-27 Pode fleet: set_pause(true) = P, set_pause(false) = [복구].

        12-02: contract 1.3 /{arm}/set_pause(SetPause) 서버가 이것을 부른다(_make_admin_servers).
        """
        if paused:
            return self._admin('set_pause_true', arm, request_id, lambda: (
                self.push_command({'type': 'pause', 'arm': ARM_SIDE[arm]}) or (True, '', '')))
        return self.resume_arm(arm, request_id)

    def resume_arm(self, arm, request_id):
        """이어서 하기 = 앱 U와 같다 (11-27 사용자 결정). 두 팔이 함께 멈추므로 어느 팔로 와도 앱 전체.

        U처럼 앱이 멈춰 있을 때만 받는다. 실제 복구 성공 여부는 팔 상태(PAUSED를 벗어남)로 보인다.
        """
        def decide():
            if self.estop_blocked():   # 12-16 RQ-H8
                return (False, ESTOP, 'emergency stop')
            with self._state_lock:
                forced_paused = 'PAUSED' in self.forced
                forced_error = self.forced_latched is not None
                after_estop = bool(self.estop_cleanup)
            if after_estop:   # 12-16 H-15: 정리 → [장애 처리 완료] → [복구] 순서
                return (False, NOT_READY, 'after ESTOP; fault_resolved first')
            if forced_paused:  # 12-09 RQ-H2
                return (False, NOT_READY, 'forced PAUSED; clear first')
            if forced_error:
                return (False, NOT_READY, 'forced ERROR; clear it, then fault_resolved')
            snapshot = self.read_snapshot()
            if not snapshot.get('paused'):
                return (False, NOT_STOPPED, 'app is not paused')
            with self._state_lock:
                unlocked = not all(self.lock.values())
            if unlocked:  # 11-27 팔 관제 계약 2판: 먼저 다시 잠근 뒤에 [복구]
                return (False, LOCK_RELEASED, 'lock released; lock again before resume')
            if snapshot.get('gate_latched'):  # 11-27 사용자 승인: 순서를 틀리면 팔에 보내지 않음
                return (False, NOT_READY, 'gate fault latched; send fault_resolved first')
            # 11-27 관제 답: [재개] 때 관제가 두 팔 모두에 보낸다. 두 팔이 한 앱이라 U는 한 번만.
            now = time.monotonic()
            with self._state_lock:
                recent = now - self._last_resume_at < RESUME_SAME_PRESS_SEC
                if not recent:
                    self._last_resume_at = now
            if recent:
                return (True, '', 'resume already requested by the other arm')
            self.push_command({'type': 'resume', 'arm': ARM_SIDE[arm]})
            return (True, '', '')
        return self._admin('resume_arm', arm, request_id, decide)

    # ---- 단계 6: 담기 명령 /workcell/fill_basket ----
    def _make_fill_server(self):
        from fleet_interfaces.action import FillBasket
        from rclpy.action import ActionServer, CancelResponse, GoalResponse
        from rclpy.callback_groups import ReentrantCallbackGroup

        contract = _load_yaml(contract_path())
        entry = next(item for item in contract['actions'] if item['key'] == 'fill_basket')
        # 팀 pode_fsm/server_ros.py와 같게: 목표는 항상 받고, 거절은 결과(success=false, reason)로 알린다.
        self._fill_server = ActionServer(
            self._node, FillBasket, entry['name'],
            execute_callback=self._execute_fill,
            goal_callback=lambda _goal: GoalResponse.ACCEPT,
            cancel_callback=lambda _handle: CancelResponse.ACCEPT,
            callback_group=ReentrantCallbackGroup())

    def check_fill_goal(self, goal, snapshot):
        """거절 사유 또는 None. 작업지시서 단계 6 표의 조건만 본다(R9)."""
        if self.estop_blocked():   # 12-16 RQ-H8: MODE_MISMATCH보다 먼저(IR-72), 값을 모를 때도
            return ESTOP
        with self._state_lock:
            after_estop = list(self.estop_cleanup)
        if after_estop:   # 12-16 H-15: 해제 뒤 ERROR 동안 담기를 받지 않음
            print(f'FLEET NOT_READY: after ESTOP ({", ".join(after_estop)}); fault_resolved first.',
                  flush=True)
            return NOT_READY
        if not self.mode_ready():
            return MODE_MISMATCH
        with self._state_lock:
            unlocked = not all(self.lock.values())
        if unlocked:  # 팀 통합 절차 3.1: 락이 풀린 동안 담기는 LOCK_RELEASED
            return LOCK_RELEASED
        if self._goal is not None:
            print('FLEET NOT_READY: the previous fill goal is still running.', flush=True)
            return NOT_READY
        if not app_idle(snapshot):
            print(f'FLEET NOT_READY: {", ".join(not_idle_reasons(snapshot))}.', flush=True)
            return NOT_READY
        if goal.station_id != STATION:
            return UNKNOWN_TARGET
        if any(item.kind not in self.kinds for item in goal.items):
            return UNKNOWN_TARGET
        return None

    def finish_fill(self, goal_id, success, placed, reason, uncertain=0, missing=None):
        """앱 메인 스레드가 부른다: 목표 결과를 넘기고 끝낸다(기다리지 않음).

        uncertain = 끝날 때 쥐고 있던 상품 수(PH-09).
        12-04: placed · uncertain은 종류별 {kind: n}으로도 받는다(앱은 이쪽). 숫자면 예전처럼
        요청 순서대로 나눈다(시작 전 거절 등 0일 때).
        """
        with self._goal_lock:
            slot = self._goal
        if slot is None or slot['id'] != goal_id:
            return
        if isinstance(placed, dict):
            placed, uncertain = dict(placed), dict(uncertain or {})
        else:
            placed, uncertain = int(placed), int(uncertain)
        # 12-09 RQ-H6: missing {kind: n}을 주면 그 값(이번 차례 모자란 수)을 싣는다
        slot['result'] = (bool(success), placed, str(reason), uncertain, missing)
        slot['done'].set()

    def _fill_result(self, goal, success, placed, reason, uncertain=0, missing_by=None):
        from fleet_interfaces.action import FillBasket
        from fleet_interfaces.msg import OrderItem

        items = [(item.kind, int(item.count)) for item in goal.items]
        if isinstance(placed, dict):
            # 12-04 관제 K-I6: 종류별 실제 값 (종류를 섞어 담으므로 요청 순서로 나누지 않는다)
            done, held, missing = kind_results(items, placed, uncertain)
        else:
            done, rest = split_placed(items, placed)
            # PH-09: 쥐고 있던 상품은 못 담은 것(missing)에서 빼서 uncertain으로 싣는다(겹쳐 세지 않음).
            held, missing = split_placed(rest, uncertain)
        if missing_by is not None:
            missing = [(kind, int(n)) for kind, n in missing_by.items() if n]
        result = FillBasket.Result()
        result.success = success
        result.placed = [OrderItem(kind=kind, count=n) for kind, n in done]
        result.placed_confirmed = [OrderItem(kind=kind, count=n) for kind, n in done]  # 그리퍼를 연 수
        result.missing = [OrderItem(kind=kind, count=n) for kind, n in missing]
        result.uncertain = [OrderItem(kind=kind, count=n) for kind, n in held]
        result.reason = reason
        return result

    def _publish_fill_feedback(self, handle, snapshot=None):
        snapshot = self.read_snapshot() if snapshot is None else snapshot
        kinds = placed_kinds(snapshot)
        for arm_id, phase, placed in fill_feedbacks(snapshot):
            self._send_feedback(handle, arm_id, phase, placed, kinds)

    def _send_feedback(self, handle, arm_id, phase, placed_total, kinds):
        from fleet_interfaces.action import FillBasket
        from fleet_interfaces.msg import OrderItem

        feedback = FillBasket.Feedback(arm_id=arm_id, phase=phase, placed_total=int(placed_total))
        # 12-04 contract 1.5(관제 K-I1 · K-I5): 종류별 누적 담은 수. 1.5 전 빌드에는 칸이 없어 건너뛴다.
        if hasattr(feedback, 'placed'):
            feedback.placed = [OrderItem(kind=kind, count=n) for kind, n in kinds]
        handle.publish_feedback(feedback)
        self._last_feedback = (arm_id, phase)

    def _execute_fill(self, handle):
        goal = handle.request
        with self._goal_lock:
            reason = self.check_fill_goal(goal, self.read_snapshot())
            if reason is None:
                self._goal_count += 1
                slot = self._goal = {'id': self._goal_count, 'done': threading.Event(),
                                     'result': None}
        if reason is not None:
            handle.abort()
            return self._fill_result(goal, False, 0, reason)
        self.push_command({
            'type': 'fill', 'goal': slot['id'], 'order_id': goal.order_id,
            'items': [(item.kind, self.kinds[item.kind], int(item.count)) for item in goal.items]})
        cancel_sent = False
        next_feedback = 0.0
        last_kinds = []
        self._last_feedback = ('', '')
        # 팀 server_ros.py와 같은 실행 루프: 결과를 기다리며 취소 전달과 피드백만 한다.
        while not slot['done'].wait(0.02):
            if self._stopping.is_set():
                break
            if handle.is_cancel_requested and not cancel_sent:
                self.push_command({'type': 'cancel', 'goal': slot['id']})
                cancel_sent = True
            now = time.monotonic()
            snapshot = self.read_snapshot()
            kinds = placed_kinds(snapshot)
            # 12-04 관제 K-S3: 담은 수가 바뀌면 0.5초를 기다리지 않고 바로 보낸다.
            if now >= next_feedback or kinds != last_kinds:
                next_feedback = now + FEEDBACK_PERIOD_SEC
                last_kinds = kinds
                self._publish_fill_feedback(handle, snapshot)
        with self._goal_lock:
            self._goal = None
        if slot['result'] is None:  # 노드를 끄는 중
            handle.abort()
            return self._fill_result(goal, False, 0, NOT_READY)
        success, placed, reason, uncertain, missing_by = slot['result']
        # 12-15 7회차 (12-10 잡기 실패 회신 5번): 결과보다 팔 상태를 먼저 한 번 보낸다(0.2 s 주기 밖 1회).
        self.publish_arm_states()
        if isinstance(placed, dict):
            # 12-04 관제 K-I5-7: 결과 직전에 한 번 더 — 마지막 feedback placed = 결과 placed.
            # 팔은 마지막으로 보낸 feedback의 팔 · phase(움직이는 팔이 없으면 빈 값).
            arm_id, phase = self._last_feedback
            kinds = [(kind, int(n)) for kind, n in placed.items() if n]
            self._send_feedback(handle, arm_id, phase, sum(n for _, n in kinds), kinds)
        if success:
            handle.succeed()
        elif handle.is_cancel_requested:
            handle.canceled()
        else:
            handle.abort()
        return self._fill_result(goal, success, placed, reason, uncertain, missing_by)

    def stop(self):
        self._stopping.set()
        if self._executor is not None:
            self._executor.shutdown()
        if self._thread is not None:
            self._thread.join()
        if self._node is not None:
            self._node.destroy_node()
        if self._context is not None and self._context.ok():
            self._context.shutdown()
        self._executor = self._thread = self._node = self._context = None
        self._state_pubs = {}
