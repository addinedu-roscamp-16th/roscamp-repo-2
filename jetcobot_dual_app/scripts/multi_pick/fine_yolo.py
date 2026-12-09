"""Fine-alignment chocobar detector from the YOLO-seg model (2026-11-30, pick_mult only).

Same output as left_detail.WrapperDetector so auto_fine.py is unchanged:
  x = box centre X, y = topmost mask row in the central 50 % of the box
  (0 when the bar touches the image top), box = (x, y, w, h).
Several bars in view -> the one whose top centre is nearest the BEST point.
The stability filter (9 frames, 12 px) and the fine moves stay as before.
"""
import math

import cv2
import numpy as np

from left_detail import WrapperDetector

FINE_CONF = 0.3   # close-up frames scored 0.40 - 0.92 on the 11-30 stop images


class YoloFineDetector(WrapperDetector):
    """Subclass only so auto_fine passes prefer_xy (isinstance check)."""

    def __init__(self, model, device, conf=FINE_CONF, class_name='chocolate_bar'):
        super().__init__()
        self.model = model
        self.device = device
        self.conf = conf
        names = {int(k): v for k, v in model.names.items()}
        self.class_ids = [k for k, v in names.items() if v == class_name]
        # 12-09 user (가): a triangle is not 180 deg symmetric, so the box centre / top row moves
        # with the vertex direction. mnms uses the mask centroid for both x and y.
        self.centroid = class_name == 'mnms'
        if not self.class_ids:
            raise ValueError(f'YOLO model has no {class_name} class')

    def detect(self, bgr, prefer_xy=None):
        height, width = bgr.shape[:2]
        result = self.model.predict(bgr, conf=self.conf, classes=self.class_ids,
                                    device=self.device, retina_masks=True, verbose=False)[0]
        empty = np.zeros((height, width), np.uint8)
        if result.masks is None or len(result.masks.data) == 0:
            return None, empty
        candidates = []
        for data, box in zip(result.masks.data.cpu().numpy(), result.boxes.xyxy.cpu().numpy()):
            mask = (cv2.resize(data, (width, height), interpolation=cv2.INTER_NEAREST) > 0.5)
            x0, y0, x1, y1 = (int(round(v)) for v in box)
            x0, y0 = max(0, x0), max(0, y0)
            x1, y1 = min(width, x1), min(height, y1)
            if x1 - x0 < 10 or y1 - y0 < 10:
                continue
            c0, c1 = int(x0 + (x1 - x0) * 0.25), int(x0 + (x1 - x0) * 0.75)
            tops = [(xx, int(np.flatnonzero(mask[:, xx])[0])) for xx in range(c0, c1)
                    if mask[:, xx].any()]
            if not tops:
                continue
            top_y = min(y for _, y in tops)
            top_clipped = top_y <= 3
            if self.centroid:
                ys, xs = np.nonzero(mask)
                cx, cy = float(xs.mean()), float(ys.mean())
            candidates.append({
                'x': cx if self.centroid else (x0 + x1) / 2.0,
                'y': cy if self.centroid else (0.0 if top_clipped else float(top_y)),
                'top_x': float(np.mean([x for x, y in tops if y == top_y])),
                'box': (x0, y0, x1 - x0, y1 - y0),
                'edge': tops,
                'area': int(mask.sum()),
                'edge_spread': float(np.percentile([y for _, y in tops], 90) -
                                     np.percentile([y for _, y in tops], 10)),
                'top_clipped': top_clipped,
                'mask': mask,
            })
        if not candidates:
            return None, empty
        if prefer_xy is not None:
            px, py = prefer_xy
            chosen = min(candidates, key=lambda d: math.hypot(d['x'] - px, d['y'] - py))
        else:
            chosen = max(candidates, key=lambda d: d['area'])
        mask = chosen.pop('mask').astype(np.uint8) * 255
        for other in candidates:
            other.pop('mask', None)
        return chosen, mask
