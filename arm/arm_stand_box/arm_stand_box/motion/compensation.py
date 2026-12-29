# ---- 프로필의 [compensation] → 보상 함수. 새 보상 방식은 여기에 더한다 ----
from functools import partial

import numpy as np

from arm_stand_box.assets import load_json
from arm_stand_box.motion.servo_comp import compensated_command


def make_compensation(settings):
    """→ (compensate(지금, 목표) 함수, J2를 두 번에 나눌지)."""
    if settings.mode == "none":
        return (lambda now, target: np.array(target, float)), False
    b1 = partial(compensated_command, fit=load_json(f"calibration/{settings.servo}"),
                 j3_model=load_json(f"calibration/{settings.j3}"))
    return b1, settings.mode == "b2"
