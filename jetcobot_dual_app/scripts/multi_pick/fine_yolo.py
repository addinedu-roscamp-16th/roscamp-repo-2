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



def mnms_triangle(mask):
    """cv2.minEnclosingTriangle of the largest mask contour, (3, 2) float px; None if empty."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL,
                                   cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    _, triangle = cv2.minEnclosingTriangle(max(contours, key=cv2.contourArea).astype(np.float32))
    return triangle.reshape(3, 2)


def mnms_edge_tilt_deg(mask):
    """12-10 user: mnms grips when it looks like a right triangle in the fine camera: one edge
    from the top vertex runs straight down (screenshots 18-50-21: left edge 0 deg, 19-02-41:
    right edge 2 deg). Returns that edge's angle from vertical in degrees (the one of the two
    edges from the top vertex nearer to vertical; + = its lower end lies right of the vertex),
    from cv2.minEnclosingTriangle of the largest mask contour. None without a contour."""
    points = mnms_triangle(mask)
    if points is None:
        return None
    top = int(np.argmin(points[:, 1]))
    tilts = [math.degrees(math.atan2(p[0] - points[top][0], p[1] - points[top][1]))
             for k, p in enumerate(points) if k != top]
    return float(min(tilts, key=abs))

class YoloFineDetector(WrapperDetector):
    """Subclass only so auto_fine passes prefer_xy (isinstance check)."""

    def __init__(self, model, device, conf=FINE_CONF, class_name='chocolate_bar'):
        super().__init__()
        self.model = model
        self.device = device
        self.conf = conf
        names = {int(k): v for k, v in model.names.items()}
        self.class_ids = [k for k, v in names.items() if v == class_name]
        # 12-10 user: mnms aims its topmost vertex (topmost mask row, mean x on that row)
        # at the BEST point (was the mask centroid, 12-09).
        self.vertex = class_name == 'mnms'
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
            if self.vertex:
                # 12-10 21:15 the enclosing-triangle corner was tried as the vertex and reverted
                # (21:25 user: the triangle is wrong too often). Topmost mask pixel again; the
                # triangle is still drawn (J6 tilt uses it).
                ys, xs = np.nonzero(mask)
                vy = int(ys.min())
                vx = float(xs[ys == vy].mean())
                v_clipped = vy <= 3
                triangle = mnms_triangle(mask)
                edge_tilt = mnms_edge_tilt_deg(mask)
            candidates.append({
                'x': vx if self.vertex else (x0 + x1) / 2.0,
                'y': ((0.0 if v_clipped else float(vy)) if self.vertex
                      else (0.0 if top_clipped else float(top_y))),
                'top_x': float(np.mean([x for x, y in tops if y == top_y])),
                'box': (x0, y0, x1 - x0, y1 - y0),
                'edge': tops,
                'area': int(mask.sum()),
                'edge_spread': float(np.percentile([y for _, y in tops], 90) -
                                     np.percentile([y for _, y in tops], 10)),
                'top_clipped': top_clipped,
                # 12-10 mnms: mask centre x; vertex left of it = upper-left diagonal
                'mask_cx': float(np.nonzero(mask)[1].mean()) if self.vertex else None,
                # 12-10 mnms: tilt of the near-vertical triangle edge (J6 rotation step)
                'edge_tilt_deg': edge_tilt if self.vertex else None,
                'triangle': triangle.tolist() if self.vertex else None,   # 12-10: drawn in the view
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
