# ---- 시험용 상자: 저장한 자세를 걸음마다 하나씩 내놓는다(카메라 없음) ----
import time

import numpy as np

from arm_stand_box.vision.box_pose import BoxPose


class ReplayBox:
    def __init__(self, poses):
        self.poses = [(np.array(p["pos_m"]), np.array(p["quat_wxyz"])) for p in poses]
        self.step = 0                    # 끝난 걸음 수. worker가 걸음이 끝날 때마다 올린다

    def latest(self) -> BoxPose:
        return BoxPose(*self.poses[min(self.step, len(self.poses) - 1)], received=time.monotonic())

    def close(self):
        pass
