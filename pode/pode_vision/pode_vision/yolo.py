"""YOLO 모델 감싸기 (ROS 없이 돈다).

모델과 인식 값은 팀 저장소 `feat/pode-avoid-vision`(015fd440e)의 `podeamr/detector.py`와 같다.
torch · ultralytics는 만들 때만 import한다(이 모듈의 다른 시험은 가상환경 없이 돈다).
"""

import os

from pode_vision.matching import PixelBox

MODEL_PACKAGE = "podeamr"


def default_model_path():
    from ament_index_python.packages import get_package_share_directory

    return os.path.join(get_package_share_directory(MODEL_PACKAGE), "models", "best.pt")


class Yolo:
    def __init__(self, model_path="", device="", image_size=640, confidence=0.5, rotate_180=True):
        self.model_path = model_path or default_model_path()
        if not os.path.isfile(self.model_path):
            raise FileNotFoundError(f"YOLO model not found: {self.model_path}")
        import numpy as np
        import torch
        from ultralytics import YOLO

        self.device = device or ("cuda:0" if torch.cuda.is_available() else "cpu")
        self.image_size = int(image_size)
        self.confidence = float(confidence)
        self.rotate_180 = bool(rotate_180)
        self.model = YOLO(self.model_path)
        self.names = dict(self.model.names)
        # 첫 추론은 GPU 준비로 느리다. 구독 전에 한 번 돌려 둔다
        self(np.zeros((480, 640, 3), dtype=np.uint8))

    def __call__(self, frame):
        """BGR 영상 → (YOLO가 본 영상의 폭, PixelBox 튜플)."""
        if self.rotate_180:
            import cv2

            frame = cv2.rotate(frame, cv2.ROTATE_180)
        found = self.model.predict(frame, imgsz=self.image_size, conf=self.confidence,
                                   device=self.device, verbose=False)[0].boxes
        if found is None:
            return frame.shape[1], ()
        rows = zip(found.xyxy.tolist(), found.conf.tolist(), found.cls.tolist(), strict=True)
        return frame.shape[1], tuple(
            PixelBox(*xyxy, score, str(self.names.get(int(c), int(c)))) for xyxy, score, c in rows)
