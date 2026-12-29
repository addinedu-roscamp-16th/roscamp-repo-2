# ---- 상자 자세 한 번의 값 ----
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class BoxPose:
    pos_m: np.ndarray                # 로봇 베이스 기준
    quat_wxyz: np.ndarray
    received: float                  # 영상을 받은 시각(time.monotonic). 두 영상이면 먼저 받은 쪽
