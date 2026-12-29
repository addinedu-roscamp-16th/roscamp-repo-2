"""기록 노드: 고른 토픽을 구독해 거른 뒤 대기열에 넣는다. 콜백은 DB를 건드리지 않는다(IR-31)."""
import time

from fleet_core.common.contract import to_ros_qos
from rclpy.node import Node
from rclpy.subscription_content_filter_options import ContentFilterOptions
from rosidl_runtime_py.utilities import get_message

from .buffer import Row, RowBuffer
from .config import TopicSpec
from .convert import pick_ts, to_jsonable
from .gate import CHANGED, PERIOD, StateGate

MODES = ("NORMAL", "TEST")
ERROR_LOG_EVERY_S = 10.0


class LogRecorderNode(Node):
    def __init__(self, specs: list[TopicSpec], buffer: RowBuffer, mode_topic: TopicSpec):
        super().__init__("log_recorder")
        self._buf = buffer
        self._gate = StateGate()
        self._mode = "UNKNOWN"
        self._mode_name = mode_topic.name
        self._errors = 0
        self._last_error_log = 0.0
        self._subs = []

        recorded = {s.name for s in specs}
        for spec in specs:
            self._subs.append(self._subscribe(spec, record=True))
        if mode_topic.name not in recorded:  # 따라가기만 하고 기록하지 않는다
            self._subs.append(self._subscribe(mode_topic, record=False))

    @property
    def system_mode(self) -> str:
        return self._mode

    def _subscribe(self, spec: TopicSpec, record: bool):
        msg_cls = get_message(spec.type)
        follow = spec.name == self._mode_name

        def callback(msg):
            try:
                recv_ns = time.time_ns()  # 벽시계. sim 시각이 아니다
                # 작성자 쪽 거르기가 안 될 때를 위해 펼치기 전에 먼저 버린다
                if spec.min_level is not None and msg.level < spec.min_level:
                    return
                data = to_jsonable(msg)
                if follow:
                    mode = data.get("mode")
                    self._mode = mode if mode in MODES else "UNKNOWN"
                if not record:
                    return
                ts_ns, source = pick_ts(data, recv_ns)
                row = Row(ts_ns, source, recv_ns, spec.name, spec.key, spec.type, self._mode, data)
                if spec.state:
                    reason = self._gate.admit(spec.name, data, time.monotonic())
                    if reason == CHANGED:  # 바뀐 값은 덮이지 않게 사건 대기열로(상한 · 버린 수 그대로)
                        self._buf.put_event(row)
                    elif reason == PERIOD:  # 같은 값의 주기 줄은 토픽별 한 칸이면 된다
                        self._buf.put_state(row)
                else:
                    self._buf.put_event(row)
            except Exception as exc:  # rclpy로 예외를 올리지 않는다
                self._on_error(spec.name, exc)

        if spec.min_level is None:
            return self.create_subscription(msg_cls, spec.name, callback, to_ros_qos(spec.qos))
        # 수준 거르기는 내용 거르기 구독으로: 미들웨어가 지원하면 작성자(로봇) 쪽에서 걸러
        # INFO가 망을 타지 않는다. 안 되면 콜백 앞의 수준 검사가 대신한다.
        sub = self.create_subscription(
            msg_cls, spec.name, callback, to_ros_qos(spec.qos),
            content_filter_options=ContentFilterOptions(
                filter_expression="level >= %0", expression_parameters=[str(spec.min_level)]))
        if not sub.is_cft_enabled:
            self.get_logger().warning(
                f"{spec.name}: 내용 거르기 구독이 켜지지 않았습니다. 작성자 쪽에서 걸러지지 않아 "
                f"수준 {spec.min_level} 미만도 망을 타고 오며, 기록 노드가 받은 뒤 버립니다")
        return sub

    def _on_error(self, topic: str, exc: Exception) -> None:
        self._errors += 1
        now = time.monotonic()
        if now - self._last_error_log >= ERROR_LOG_EVERY_S:
            self._last_error_log = now
            try:
                self.get_logger().warning(
                    f"{topic} 메시지를 버렸습니다: {type(exc).__name__}: {exc} (지금까지 {self._errors}개)")
            except Exception:
                pass
