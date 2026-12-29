"""비상정지 상태: 상태 파일 · stamp 규칙 · 켜질 때 값. ROS를 가져오지 않는다."""
import json
import os
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

SOURCES = ("ADMIN", "TABLET", "BOOT")
REPLY_CACHE_SIZE = 32
DEFAULT_STATE_FILE = "~/.ros/estop_state.json"
# ROS Time으로 나타낼 수 있는 가장 큰 값 (sec이 int32 최대)
MAX_STAMP_NS = (2**31 - 1) * 10**9 + 999_999_999
_VERSION = 1


@dataclass(frozen=True)
class EStopValue:
    active: bool
    source: str
    stamp_ns: int


def stamp_after(prev_ns, now_ns):
    """값이 바뀔 때마다 앞 값보다 큰 stamp. 같거나 작으면 앞 값 + 1 ns."""
    if prev_ns is None or now_ns > prev_ns:
        return now_ns
    return prev_ns + 1


def ns_from_time(sec, nanosec):
    """정규 Time(0 <= sec <= int32 최대, 0 <= nanosec < 1e9)만 ns로. 아니면 None."""
    if 0 <= sec <= 2**31 - 1 and 0 <= nanosec < 10**9:
        return sec * 10**9 + nanosec
    return None


class StateFile:
    def __init__(self, path):
        self.path = os.path.expanduser(str(path))

    def load(self):
        """읽은 값. 없음 · 깨짐 · 값이 틀림이면 None."""
        try:
            with open(self.path, encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            return None
        if not isinstance(data, dict):
            return None
        version = data.get("version")
        active = data.get("active")
        source = data.get("source")
        stamp = data.get("stamp_ns")
        if not (type(version) is int and version == _VERSION):
            return None
        if not isinstance(active, bool):
            return None
        if not isinstance(source, str) or source not in SOURCES:
            return None
        if type(stamp) is not int or not 1 <= stamp <= MAX_STAMP_NS:
            return None
        return EStopValue(active, source, stamp)

    def save(self, value):
        """임시 파일 쓰기 + fsync -> 교체 -> 폴더 fsync. 실패하면 OSError."""
        directory = os.path.dirname(self.path) or "."
        os.makedirs(directory, exist_ok=True)
        tmp = self.path + ".tmp"
        try:
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump({"version": _VERSION, "active": value.active,
                           "source": value.source,
                           "stamp_ns": value.stamp_ns}, f)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self.path)
            self._fsync_dir()
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise

    def _fsync_dir(self):
        fd = os.open(os.path.dirname(self.path) or ".", os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def invalidate(self):
        """상태 파일을 지운다. 지웠거나 원래 없으면 True."""
        try:
            os.unlink(self.path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return True


@dataclass(frozen=True)
class ReleaseReply:
    accepted: bool
    reason: str
    request_id: str
    detail: str


_INVALID = "INVALID_REQUEST"


class EStopCore:
    def __init__(self, store: StateFile, clock_ns: Callable[[], int],
                 publish: Callable[[EStopValue], None],
                 log: Callable[[str], None] | None = None):
        self._store = store
        self._clock_ns = clock_ns
        self._publish = publish
        self._log = log or (lambda msg: None)
        self._lock = threading.Lock()
        self._value = None
        # 메모리는 active인데 디스크가 비었거나 오래된 상태
        self._unsaved = False
        # request_id -> 처음 답 (최근 REPLY_CACHE_SIZE건, 메모리에만)
        self._replies = OrderedDict()

    @property
    def value(self):
        with self._lock:
            return self._value

    def _persist(self, value):
        """저장. 어디서든 실패하면 파일을 지워(다음 켬은 BOOT 정지) False."""
        try:
            self._store.save(value)
        except OSError as e:
            self._log(f"상태 파일 저장 실패: {e}")
            if not self._store.invalidate():
                self._log("상태 파일을 지우지 못함")
            return False
        return True

    def start(self):
        """저장한 값이 있으면 같은 stamp로 다시 내고, 없으면 BOOT 정지로 시작."""
        with self._lock:
            value = self._store.load()
            if value is None:
                value = EStopValue(True, "BOOT", self._clock_ns())
                self._unsaved = not self._persist(value)
            self._value = value
            self._publish(value)
            return value

    def request_stop(self, source):
        """정지. 이미 active면 (지금 값, False). 아니면 (새 값, True)."""
        with self._lock:
            if self._value.active:
                if self._unsaved and self._persist(self._value):
                    self._unsaved = False       # 저장만 다시, 발행 없음
                return self._value, False
            value = EStopValue(True, source, stamp_after(
                self._value.stamp_ns, self._clock_ns()))
            # 저장이 실패해도 정지는 막지 않는다
            self._unsaved = not self._persist(value)
            self._value = value
            self._publish(value)
            return value, True

    def release(self, request_id, stamp_ns):
        """그 정지의 stamp에만 푼다. 같은 request_id는 처음 답 그대로."""
        with self._lock:
            if request_id in self._replies:
                return self._replies[request_id]
            if request_id == "":
                return ReleaseReply(False, _INVALID, request_id,
                                    "request_id required")
            reply = self._decide_release(request_id, stamp_ns)
            self._replies[request_id] = reply
            while len(self._replies) > REPLY_CACHE_SIZE:
                self._replies.popitem(last=False)
            return reply

    def _decide_release(self, request_id, stamp_ns):
        def refuse(detail):
            return ReleaseReply(False, _INVALID, request_id, detail)

        if stamp_ns is None:
            return refuse("invalid stamp")
        if not self._value.active:
            return refuse("not in estop")
        if stamp_ns != self._value.stamp_ns:
            return refuse("stamp mismatch")
        value = EStopValue(False, "ADMIN", stamp_after(
            self._value.stamp_ns, self._clock_ns()))
        if not self._persist(value):
            self._unsaved = True                # 파일이 지워졌으므로
            return refuse("state save failed")
        self._unsaved = False
        self._value = value
        self._publish(value)
        return ReleaseReply(True, "", request_id, "")
