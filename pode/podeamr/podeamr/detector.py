"""YOLO 감싸기 (ROS를 import하지 않음). 회피 문제정의 4.1 · 4.3.

원본 `sensor_fusion_avoid_learn_fleet.py`(#22)의 YOLO 부분을 설정 그대로 옮겼다.
- 모델: `share/podeamr/models/best.pt`(원본 36 ~ 40행). `model_path`로 바꿀 수 있음
- 인식 설정: `imgsz` = `yolo_image_size` 640, `conf` = `yolo_confidence` 0.5(원본 105 · 106행), `verbose=False`
- 장치: 원본 61행 `0 if cuda else "cpu"`와 같게, `device`가 비면 GPU가 있으면 `cuda:0`, 없으면 `cpu`
- 영상: YOLO 전에 180° 돌린다(원본 855행, 문서 4.3 `image_rotate_180` 기본 true)
- 모델 클래스(회피 S3 확인): {0: 'person', 1: 'amr_pode', 2: 'cart'}

`detect()`는 상자를 픽셀 좌표로 돌려준다. 각도 변환은 `fusion.boxes_from_xyxy`가 한다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass

DEFAULT_IMAGE_SIZE = 640
DEFAULT_CONFIDENCE = 0.5


@dataclass
class PixelBox:
    """돌린 영상 기준 상자(원본 878 ~ 895행에서 꺼내던 값)."""
    x1: float
    y1: float
    x2: float
    y2: float
    confidence: float
    class_name: str


def default_model_path() -> str:
    """`share/podeamr/models/best.pt`(설치된 패키지 안 모델)."""
    from ament_index_python.packages import get_package_share_directory
    return os.path.join(get_package_share_directory("podeamr"), "models", "best.pt")


def pick_device(device: str = "") -> str:
    """비면 GPU가 있으면 `cuda:0`, 없으면 `cpu`(원본 61행과 같은 선택)."""
    if device:
        return device
    import torch
    return "cuda:0" if torch.cuda.is_available() else "cpu"


class Detector:
    """YOLO 모델을 한 번 불러 두고 영상마다 상자 목록을 낸다."""

    def __init__(self, model_path: str = "", device: str = "",
                 image_size: int = DEFAULT_IMAGE_SIZE, confidence: float = DEFAULT_CONFIDENCE,
                 rotate_180: bool = True):
        from ultralytics import YOLO
        self.model_path = model_path or default_model_path()
        if not os.path.isfile(self.model_path):
            raise FileNotFoundError(f"YOLO model not found: {self.model_path}")
        self.device = pick_device(device)
        self.image_size = int(image_size)
        self.confidence = float(confidence)
        self.rotate_180 = bool(rotate_180)
        self.model = YOLO(self.model_path)
        self.names = dict(self.model.names)

    def prepare(self, frame):
        """YOLO에 넣을 영상: `rotate_180`이면 180° 돌린다(원본 855행)."""
        if not self.rotate_180:
            return frame
        import cv2
        return cv2.rotate(frame, cv2.ROTATE_180)

    def detect(self, frame) -> tuple:
        """BGR 영상 → (돌린 영상 폭, PixelBox 목록). 원본 863 ~ 902행."""
        image = self.prepare(frame)
        width = image.shape[1]
        results = self.model.predict(image, imgsz=self.image_size, conf=self.confidence,
                                     device=self.device, verbose=False)
        result = results[0]
        boxes = []
        if result.boxes is not None and len(result.boxes) > 0:
            xyxy = result.boxes.xyxy.cpu().numpy()
            confidences = result.boxes.conf.cpu().numpy()
            class_ids = result.boxes.cls.cpu().numpy().astype(int)
            for (x1, y1, x2, y2), confidence, class_id in zip(xyxy, confidences, class_ids,
                                                             strict=True):
                name = self.names.get(int(class_id), str(class_id))
                boxes.append(PixelBox(float(x1), float(y1), float(x2), float(y2),
                                      float(confidence), str(name)))
        return width, boxes
