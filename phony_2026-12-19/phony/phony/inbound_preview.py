import os
import time
import threading

import cv2

from phony import basket_vision as bv
from phony.inbound_poses import level_for_count


class LiveBasketCamera(bv.BasketCamera):

    def __init__(self, port, preferred="LEFT", fallback=True):
        super().__init__(port)

        self.preferred = preferred
        self.fallback = fallback
        self.stabilizer = bv.DetectionStabilizer()

        self.condition = threading.Condition()
        self.result = None
        self.waiting = False
        self.request_time = 0.0
        self.last_frame_time = 0.0

        self.show = (
            os.environ.get("PHONY_VISION_PREVIEW") == "1"
            and bool(os.environ.get("DISPLAY")
                     or os.environ.get("WAYLAND_DISPLAY"))
        )

    def preview_tick(self):

        tick = time.monotonic()
        frame = self._frame(wait_s=0.1)

        if frame is None:

            if time.monotonic() - self.last_frame_time > 0.5:
                with self.condition:
                    self.stabilizer = bv.DetectionStabilizer()

            if self.show:
                cv2.waitKey(1)

            return

        self.last_frame_time = time.monotonic()

        with self.condition:

            left, right = bv.detect_baskets(frame)

            side, box, fallback_used = bv.choose_active_target(
                self.preferred, left, right, self.fallback
            )

            stable = False

            if tick >= self.request_time:
                stable = self.stabilizer.update(
                    side, len(left), len(right), box
                )

            count = len(left) if side == "LEFT" else len(right)
            level = level_for_count(count)

            if (
                self.waiting
                and self.result is None
                and stable
                and level is not None
                and box is not None
            ):
                self.result = bv.Detection(
                    side, box, fallback_used,
                    len(left), len(right)
                )

                self.condition.notify_all()

        if not self.show:
            return

        image = frame.copy()
        height, width = image.shape[:2]

        divider = int(width * bv.DIVIDER_RATIO)

        cv2.line(
            image, (divider, 0), (divider, height),
            (255, 255, 255), 2
        )

        for boxes, color in [
            (left, (255, 150, 0)),
            (right, (0, 150, 255))
        ]:

            for x, y, w, h in boxes:
                cv2.rectangle(
                    image, (x, y), (x + w, y + h),
                    color, 2
                )

        if box is not None:

            x, y, w, h = box

            color = (
                (0, 255, 0)
                if stable and level is not None
                else (0, 255, 255)
            )

            cv2.rectangle(
                image, (x, y), (x + w, y + h),
                color, 3
            )

            cv2.putText(
                image,
                f"TOP {side} LEVEL {level}",
                (x, max(20, y - 10)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.6, color, 2
            )

        status = (
            "STABLE"
            if stable and level is not None
            else "DETECTING"
        )

        cv2.putText(
            image,
            f"L={len(left)} R={len(right)} {status}",
            (10, height - 15),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7, (0, 255, 255), 2
        )

        cv2.imshow("Phony Inbound Vision", image)
        cv2.waitKey(1)

    def detect(
        self, preferred_side, fallback, timeout_s,
        should_stop=lambda: False, log=print
    ):

        deadline = time.monotonic() + timeout_s

        with self.condition:

            self.preferred = preferred_side
            self.fallback = fallback

            self.stabilizer = bv.DetectionStabilizer()
            self.request_time = time.monotonic()
            self.result = None
            self.waiting = True

            try:

                while (
                    time.monotonic() < deadline
                    and not should_stop()
                ):

                    if self.result is not None:
                        return self.result

                    self.condition.wait(timeout=0.05)

            finally:
                self.waiting = False

        log("[VISION] Stable basket not found")

        return None

    def close(self):
        super().close()

        if self.show:
            cv2.destroyAllWindows()