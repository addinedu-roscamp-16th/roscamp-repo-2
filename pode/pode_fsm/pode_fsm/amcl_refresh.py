# ---- 서 있는 로봇의 AMCL 다시 맞추기: 언제 request_nomotion_update를 부를지 정한다 ----
# ROS 없이 계산만 한다. 노드 쪽 연결은 node.py(_refresh_amcl, odom을 받을 때마다)다.
# see() 다음에 due()를 묻고, 부르면 mark()한다.
#
# 실물 AMCL은 update_min_d 0.15 m · update_min_a 0.1 rad만큼 움직여야 필터를 갱신한다. 그래서 선 로봇은
# 멈추기 직전의 오차를 그대로 들고 있고, 다른 로봇의 오차와 더해진다
# (results/2026-12-18/cleaner_contact_cause의 lattice_3, 39 mm). 서 있는 동안 주기적으로
# 움직임 없는 갱신을 부르면 AMCL이 지금 스캔으로 다시 맞춘다.
from __future__ import annotations

import math
from dataclasses import dataclass

# 서 있음 문턱: 실물 odom은 서 있어도 바퀴 눈금 잡음으로 |w|가 0.03 ~ 0.05 rad/s까지 한 표본씩 튄다
# (12-14 · 12-16 실물 bag 13개, 1 s 동안 2 mm · 0.2도 안 움직인 표본 88083개의 99.9 % 값 0.036).
# 그래서 w는 0.05 rad/s로 둔다. 이 안에서 1 s 이어지는 동안 실제로 움직인 양은 많아야 8 mm · 0.8도였다
STILL_V = 0.01  # m/s
STILL_W = 0.05  # rad/s
MIN_PERIOD_S = 0.5
# 이보다 오래 답이 없는 요청은 버린다. AMCL이 요청 도중 다시 뜨면 그 답은 오지 않고,
# "앞 요청이 안 끝났으면 건너뜀" 때문에 그 뒤로 영영 부르지 않게 된다
CALL_STALE_S = 5.0
SLACK_S = 0.05  # odom이 조금 일찍 와도 주기를 odom 한 번만큼 넘기지 않게


@dataclass(frozen=True)
class RefreshParams:
    period_s: float = 2.0  # 서 있는 동안 부르는 간격
    still_s: float = 1.0  # 이만큼 서 있은 뒤 첫 번째를 부른다

    def __post_init__(self):
        if not (math.isfinite(self.period_s) and self.period_s >= MIN_PERIOD_S):
            raise ValueError(f"amcl refresh period_s must be >= {MIN_PERIOD_S}, got {self.period_s}")
        if not (math.isfinite(self.still_s) and self.still_s >= 0.0):
            raise ValueError(f"amcl refresh still_s must be >= 0, got {self.still_s}")


class AmclRefresh:
    """see()에 속도를 넣고(odom마다), due()가 참이면 부른 뒤 mark()한다.

    움직임이 보이면 서 있은 시각과 마지막으로 부른 시각을 모두 지운다. 그래서 다시 설 때마다
    still_s 뒤에 첫 번째를 부르고, 그 뒤 period_s마다 부른다.
    """

    def __init__(self, params: RefreshParams | None = None):
        self.params = params or RefreshParams()
        self._still_since: float | None = None
        self._last: float | None = None
        self.count = 0  # 실제로 부른 횟수(기록용)

    def see(self, now: float, v: float, w: float) -> None:
        if not (abs(v) <= STILL_V and abs(w) <= STILL_W):  # NaN도 움직임으로 본다
            self._still_since = None
            self._last = None
        elif self._still_since is None:
            self._still_since = now

    def still_for(self, now: float) -> float:
        """지금까지 이어서 서 있은 시간(s). 움직이는 중이면 0."""
        return 0.0 if self._still_since is None else max(now - self._still_since, 0.0)

    def due(self, now: float) -> bool:
        """지금 부를 때인가(상태는 바꾸지 않는다)."""
        p = self.params
        if self._still_since is None or now - self._still_since < p.still_s - SLACK_S:
            return False
        return self._last is None or now - self._last >= p.period_s - SLACK_S

    def mark(self, now: float, called: bool = True) -> None:
        """이번 주기를 썼다고 적는다. called=False면 부르지 못하고 건너뛴 것(다음 주기에 다시)."""
        self._last = now
        self.count += int(called)
