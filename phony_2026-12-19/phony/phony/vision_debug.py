# ---- 빈 바구니 인식 내부 보기 (디버그 GUI) ----
#
# basket_vision.extract_candidates()가 안에서 하는 일을 화면에 펼쳐 보인다:
#   에지 마스크 · 적응 이진화 마스크 · 윤곽마다 어떤 조건에서 떨어졌는지 · 쪽별 "가장 아까운 후보"의 수치.
# 판정 수치는 basket_vision 상수를 그대로 읽는다. 아래 analyze_roi()는 extract_candidates()와 같은 순서로
# 계산하면서 떨어진 이유만 더 기록한다. 매 프레임 basket_vision.detect_baskets() 결과와 비교해서 다르면 화면에 MISMATCH.
# 이 파일은 basket_vision을 고치지 않는다. 팔은 움직이지 않는다.
#
# 실행 (ROS 없이도 됨):
#   cd ~/roscamp-repo-2/arm/phony && python3 -m phony.vision_debug                 # UDP 5003
#   python3 -m phony.vision_debug --device /dev/video0                             # 카메라 직접 (송신기 꺼져 있을 때)
#   python3 -m phony.vision_debug --image snap.png                                 # 저장한 사진
# 키: SPACE 멈춤/재생 · S 저장(원본+마스크+수치) · L/R 우선 쪽 · Q/ESC 끝
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import cv2
import numpy as np

from phony import basket_vision as bv

WINDOW = "phony vision_debug"
GREEN = (0, 220, 0)
YELLOW = (0, 220, 255)
RED = (0, 0, 255)
MAGENTA = (255, 0, 255)
CYAN = (255, 255, 0)
WHITE = (255, 255, 255)
GRAY = (150, 150, 150)
# 떨어진 이유별 색
REASON_COLOR = {"W": (0, 128, 255), "H": (0, 0, 255), "ASP": (255, 0, 255),
                "RECT": (255, 128, 0), "POLY": (255, 255, 0), "DUP": (160, 160, 160)}
SHOW_MIN_RATIO = 0.08   # 화면에 그릴 떨어진 윤곽: 가로 · 세로 모두 화면의 8% 이상만 (잡음 제외)


def put(img, text, org, color=WHITE, scale=0.45, thick=1):
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, (0, 0, 0), thick + 2, cv2.LINE_AA)
    cv2.putText(img, text, org, cv2.FONT_HERSHEY_SIMPLEX, scale, color, thick, cv2.LINE_AA)


# ---------------------------------------------------------------- extract_candidates()와 같은 계산 + 이유 기록
def analyze_roi(roi, full_w, full_h, x_offset):
    gray = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
    blur = cv2.GaussianBlur(gray, (5, 5), 0)
    k = getattr(bv, "CLOSE_KERNEL", 5)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (k, k))
    edge = cv2.morphologyEx(cv2.Canny(blur, getattr(bv, "CANNY_LOW", 30), getattr(bv, "CANNY_HIGH", 100)), cv2.MORPH_CLOSE, kernel, iterations=2)
    adaptive = cv2.adaptiveThreshold(blur, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C,
                                     cv2.THRESH_BINARY_INV, 31, 7)
    adaptive = cv2.morphologyEx(adaptive, cv2.MORPH_CLOSE, kernel, iterations=2)

    records = []          # 그릴 만한 크기의 윤곽 전부 (통과 · 탈락)
    passed = []
    for mask_name, mask in (("edge", edge), ("adaptive", adaptive)):
        contours, _ = cv2.findContours(mask, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            area = cv2.contourArea(contour)
            if area <= 0:
                continue
            x, y, w, h = cv2.boundingRect(contour)
            if w <= 0 or h <= 0:
                continue
            wr, hr = w / full_w, h / full_h
            aspect = w / float(h)
            rect = area / float(w * h)
            # 원본은 앞 조건에서 떨어지면 뒤를 계산하지 않지만, 보기용으로 모두 계산 (판정 순서는 같음)
            approx_n = len(cv2.approxPolyDP(contour, 0.025 * cv2.arcLength(contour, True), True))
            fails = []
            if not bv.MIN_WIDTH_RATIO <= wr <= bv.MAX_WIDTH_RATIO:
                fails.append("W")
            if not bv.MIN_HEIGHT_RATIO <= hr <= bv.MAX_HEIGHT_RATIO:
                fails.append("H")
            if not bv.MIN_ASPECT <= aspect <= bv.MAX_ASPECT:
                fails.append("ASP")
            if rect < bv.MIN_RECTANGULARITY:
                fails.append("RECT")
            if approx_n < 4 or approx_n > 10:
                fails.append("POLY")
            rec = {"mask": mask_name, "box": (x + x_offset, y, w, h), "wr": wr, "hr": hr,
                   "aspect": aspect, "rect": rect, "poly": approx_n, "fails": fails,
                   "contour": contour + np.array([[x_offset, 0]])}
            if not fails:
                aspect_score = 1.0 - min(abs(aspect - 1.15) / 1.15, 1.0)
                size_score = 1.0 - min(abs(hr - 0.40) / 0.40, 1.0)
                rec["score"] = aspect_score * 0.6 + size_score * 0.4
                passed.append(rec)
                records.append(rec)
            elif wr >= SHOW_MIN_RATIO and hr >= SHOW_MIN_RATIO:
                records.append(rec)

    # remove_duplicates와 같은 규칙: 점수 순, IoU 0.55 이상이면 버림
    passed.sort(key=lambda r: r["score"], reverse=True)
    kept = []
    for r in passed:
        if all(bv.calculate_iou(r["box"], k["box"]) < bv.DUPLICATE_IOU for k in kept):
            kept.append(r)
        else:
            r["fails"] = ["DUP"]
    return {"edge": edge, "adaptive": adaptive, "records": records, "kept": kept}


def best_rejected(records):
    """떨어진 것 중 가장 아까운 것: 실패 조건 수가 적고, 크기가 큰 것."""
    cands = [r for r in records if r["fails"] and r["fails"] != ["DUP"]]
    if not cands:
        return None
    return min(cands, key=lambda r: (len(r["fails"]), -r["box"][2] * r["box"][3]))


def fmt_rec(r):
    def mark(ok):
        return "" if ok else "!"
    return (f"{r['mask'][:4]} w={r['wr']:.2f}{mark('W' not in r['fails'])} "
            f"h={r['hr']:.2f}{mark('H' not in r['fails'])} "
            f"asp={r['aspect']:.2f}{mark('ASP' not in r['fails'])} "
            f"rect={r['rect']:.2f}{mark('RECT' not in r['fails'])} "
            f"poly={r['poly']}{mark('POLY' not in r['fails'])}")


def analyze(frame):
    h, w = frame.shape[:2]
    divider = int(w * bv.DIVIDER_RATIO)
    if not getattr(bv, "WHOLE_FRAME", False):          # 원본: 화면을 잘라 쪽마다 따로
        left = analyze_roi(frame[:, :divider], w, h, 0)
        right = analyze_roi(frame[:, divider:], w, h, divider)
        return divider, left, right
    # 전체에서 한 번 찾고, 상자 중심 x로 나눔 (basket_vision.detect_baskets와 같음)
    whole = analyze_roi(frame, w, h, 0)

    def on_left(r):
        return r["box"][0] + r["box"][2] / 2 < divider
    left = {"edge": whole["edge"][:, :divider], "adaptive": whole["adaptive"][:, :divider],
            "records": [r for r in whole["records"] if on_left(r)],
            "kept": [r for r in whole["kept"] if on_left(r)]}
    right = {"edge": whole["edge"][:, divider:], "adaptive": whole["adaptive"][:, divider:],
             "records": [r for r in whole["records"] if not on_left(r)],
             "kept": [r for r in whole["kept"] if not on_left(r)]}
    return divider, left, right


# ---------------------------------------------------------------- 화면
def draw(frame, divider, left, right, state):
    h, w = frame.shape[:2]
    view = frame.copy()
    cv2.line(view, (divider, 0), (divider, h), WHITE, 1)
    for side in (left, right):
        for r in side["records"]:
            if r["fails"]:
                color = REASON_COLOR[r["fails"][0]]
                cv2.drawContours(view, [r["contour"]], -1, color, 1)
                x, y, bw, bh = r["box"]
                cv2.rectangle(view, (x, y), (x + bw, y + bh), color, 1)
                put(view, "/".join(r["fails"]), (x + 2, y + bh - 4), color, 0.4)
        for i, r in enumerate(side["kept"]):
            x, y, bw, bh = r["box"]
            # 통과 후보: 실제 윤곽선(굵게) + 번호 · 크기. 영역 가장자리(경계선 · 화면 끝)에 붙었으면 TOUCH
            split = not getattr(bv, "WHOLE_FRAME", False)   # 자르는 방식일 때만 경계선도 가장자리
            touch = x <= 1 or x + bw >= w - 1 or y <= 1 or y + bh >= h - 1 \
                or (split and (abs(x - divider) <= 1 or abs(x + bw - divider) <= 1))
            color = MAGENTA if touch else GREEN
            cv2.drawContours(view, [r["contour"]], -1, color, 2)
            cv2.rectangle(view, (x, y), (x + bw, y + bh), color, 1)
            label = f"#{i} {bw}x{bh}{' TOUCH' if touch else ''}"
            put(view, label, (x + 4, y + 16 + 16 * i), color, 0.5, 1)
    if state["box"] is not None:
        x, y, bw, bh = state["box"]
        c = GREEN if state["stable"] else YELLOW
        cv2.rectangle(view, (x - 3, y - 3), (x + bw + 3, y + bh + 3), c, 3)
        put(view, f"TOP {state['side']}", (x, max(y - 8, 14)), c, 0.6, 2)
    put(view, "LEFT", (6, 18), CYAN, 0.55, 1)
    put(view, "RIGHT", (divider + 6, 18), CYAN, 0.55, 1)

    # 마스크 두 장 (쪽별로 따로 계산한 것을 붙임)
    def mask_view(name):
        m = np.hstack([left[name], right[name]])
        m = cv2.cvtColor(m, cv2.COLOR_GRAY2BGR)
        cv2.line(m, (divider, 0), (divider, h), (0, 0, 255), 2)
        m = cv2.resize(m, (w // 2, h // 2))
        put(m, f"{name} mask", (6, 16), YELLOW, 0.5)
        return m
    masks = np.vstack([mask_view("edge"), mask_view("adaptive")])
    top = np.hstack([view, masks])

    # 아래 글자 판
    panel = np.zeros((170, top.shape[1], 3), dtype=np.uint8)
    y = 18
    for name, side in (("LEFT", left), ("RIGHT", right)):
        reasons = {}
        for r in side["records"]:
            for f in r["fails"][:1]:
                reasons[f] = reasons.get(f, 0) + 1
        put(panel, f"{name}: kept={len(side['kept'])} "
                   + " ".join(f"#{i}({r['box'][2]}x{r['box'][3]})" for i, r in enumerate(side["kept"]))
                   + f"  rejected {reasons}", (6, y),
            GREEN if side["kept"] else RED, 0.5)
        y += 20
        best = best_rejected(side["records"])
        if best is not None:
            put(panel, f"   closest reject: {fmt_rec(best)}", (6, y), YELLOW, 0.45)
        y += 22
    put(panel, f"{'WHOLE+center-x' if getattr(bv, 'WHOLE_FRAME', False) else 'SPLIT'}  canny {getattr(bv, 'CANNY_LOW', 30)},{getattr(bv, 'CANNY_HIGH', 100)} close {getattr(bv, 'CLOSE_KERNEL', 5)}  limits: w {bv.MIN_WIDTH_RATIO}-{bv.MAX_WIDTH_RATIO}  h {bv.MIN_HEIGHT_RATIO}-{bv.MAX_HEIGHT_RATIO}  "
               f"asp {bv.MIN_ASPECT}-{bv.MAX_ASPECT}  rect>={bv.MIN_RECTANGULARITY}  poly 4-10  (! = fail)",
        (6, y), GRAY, 0.45)
    y += 22
    put(panel, f"preferred={state['preferred']} target={state['side']}"
               f"{' (fallback)' if state['fallback_used'] else ''}  stability {state['run']}/{bv.HISTORY_SIZE}: "
               f"{state['reason']}", (6, y), GREEN if state["stable"] else YELLOW, 0.5)
    y += 22
    put(panel, f"colors: W(width) H(height) ASP RECT POLY DUP | {state['status']}"
               f"{'  MISMATCH vs basket_vision!' if state['mismatch'] else ''}", (6, y),
        RED if state["mismatch"] else GRAY, 0.45)
    return np.vstack([top, panel])


# ---------------------------------------------------------------- 입력
class Source:
    def __init__(self, args):
        self.kind = "udp"
        if args.image:
            self.kind = "image"
            self.img = cv2.imread(args.image)
            if self.img is None:
                raise SystemExit(f"사진을 못 읽음: {args.image}")
        elif args.device:
            self.kind = "device"
            self.cap = cv2.VideoCapture(args.device, cv2.CAP_V4L2)
            self.cap.set(cv2.CAP_PROP_FRAME_WIDTH, 640)
            self.cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 480)
            if not self.cap.isOpened():
                raise SystemExit(f"카메라를 못 엶: {args.device} (송신기 gst-launch가 쓰고 있으면 먼저 끔)")
        else:
            from phony.vision_test import check_port_free
            check_port_free(args.port)
            self.cam = bv.BasketCamera(args.port)

    def read(self):
        if self.kind == "image":
            return self.img.copy()
        if self.kind == "device":
            ok, f = self.cap.read()
            return f if ok else None
        return self.cam._frame(wait_s=0.05)

    def close(self):
        if self.kind == "device":
            self.cap.release()
        elif self.kind == "udp":
            self.cam.close()


def main():
    p = argparse.ArgumentParser(description="빈 바구니 인식 내부 보기 (팔 안 움직임)")
    p.add_argument("--port", type=int, default=5003, help="UDP 수신 포트 (기본 5003)")
    p.add_argument("--device", help="카메라 장치 직접 열기, 예: /dev/video0")
    p.add_argument("--image", help="저장한 사진 파일")
    p.add_argument("--side", default="LEFT", choices=["LEFT", "RIGHT"])
    p.add_argument("--no-fallback", action="store_true")
    p.add_argument("--save-dir", default=str(Path.home() / "vision_debug_snaps"))
    args = p.parse_args()

    from phony.vision_test import diagnose   # 안정 판정 설명 (같은 함수)

    src = Source(args)
    preferred = args.side
    fallback = not args.no_fallback
    stabilizer = bv.DetectionStabilizer()
    paused = False
    frame = None
    last_frame_t = time.monotonic()
    cv2.namedWindow(WINDOW, cv2.WINDOW_AUTOSIZE)
    print(f"[DEBUG] 입력={src.kind}. 키: SPACE 멈춤 · S 저장 · L/R 쪽 · Q 끝")
    try:
        while True:
            if not paused:
                new = src.read()
                if new is not None:
                    frame = new
                    last_frame_t = time.monotonic()
            if frame is None:
                img = np.zeros((480, 960, 3), np.uint8)
                put(img, "waiting for frames...", (20, 240), YELLOW, 0.8, 2)
                cv2.imshow(WINDOW, img)
                if (cv2.waitKey(30) & 0xFF) in (ord("q"), 27):
                    break
                continue

            divider, left, right = analyze(frame)
            # basket_vision 결과와 같은지 확인 (다르면 이 도구가 틀린 것)
            bl, br = bv.detect_baskets(frame)
            mine_l = sorted((r["box"] for r in left["kept"]), key=lambda b: b[1])
            mine_r = sorted((r["box"] for r in right["kept"]), key=lambda b: b[1])
            mismatch = (sorted(bl) != sorted(mine_l)) or (sorted(br) != sorted(mine_r))

            side, box, fallback_used = bv.choose_active_target(preferred, bl, br, fallback)
            stable = False
            run, reason = 0, "PAUSED"
            if not paused:
                prev = stabilizer.last_side
                stable = stabilizer.update(side, len(bl), len(br), box)
                run, reason = diagnose(stabilizer, prev is not None and box is not None and prev != side,
                                       box, stable)
            age = time.monotonic() - last_frame_t
            status = "PAUSED" if paused else (f"NO FRAME {age:.1f}s" if age > 1.0 else "live")
            img = draw(frame, divider, left, right, dict(
                box=box, side=side, stable=stable, preferred=preferred, fallback_used=fallback_used,
                run=run, reason=reason, status=status, mismatch=mismatch))
            cv2.imshow(WINDOW, img)

            key = cv2.waitKey(1 if src.kind != "image" else 50) & 0xFF
            if key in (ord("q"), ord("Q"), 27):
                break
            if key == ord(" "):
                paused = not paused
            if key in (ord("l"), ord("L"), ord("r"), ord("R")):
                preferred = "LEFT" if key in (ord("l"), ord("L")) else "RIGHT"
                stabilizer = bv.DetectionStabilizer()
            if key in (ord("s"), ord("S")):
                out = Path(args.save_dir)
                out.mkdir(parents=True, exist_ok=True)
                stamp = time.strftime("%H%M%S")
                cv2.imwrite(str(out / f"{stamp}_raw.png"), frame)
                cv2.imwrite(str(out / f"{stamp}_debug.png"), img)
                info = {n: [{k: v for k, v in r.items() if k != "contour"} for r in s["records"]]
                        for n, s in (("LEFT", left), ("RIGHT", right))}
                (out / f"{stamp}_records.json").write_text(json.dumps(info, indent=1, default=str))
                print(f"[SAVE] {out}/{stamp}_raw.png · _debug.png · _records.json")
    except KeyboardInterrupt:
        pass
    finally:
        src.close()
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
