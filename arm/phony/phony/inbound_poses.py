# ---- 입고(빈 바구니 → 핑키) 관절각: ~/inbound_trajectory 녹화(2026-12-08, 0.2s 간격)에서 뽑은 값 ----
#
# 입고 단독 시험(vision_test)용. swap_node.STACK_POSES · AMR_PLACE는 건드리지 않는다.
#
# 층: 녹화 파일 _2 = 위층(잡는 높이 z≈218mm), _1 = 아래층(z≈164mm). 차이 ≈ 바구니 1개 높이.
#   → 그 쪽 바구니가 2개 보이면 2(위층), 1개면 1(아래층) 관절각을 쓴다.
#
# 값 출처 (FK 높이는 MyCobot280 DH로 계산, 녹화 coords와 평균 4mm 차이):
#   ABOVE  : 집기 전 더미 위 (아래층은 녹화 시작 자세, 위층 LEFT는 집은 뒤 들어 올린 3~4s 자세)
#   PICK   : 녹화에서 멈춘 구간(=집는 순간)의 가운데 샘플
#   TRANSIT: 더미 → 핑키로 도는 중간의 녹화 샘플. 관절각만 보내면(ABOVE→PINKY_ABOVE 직행)
#            녹화 경로에서 47~86mm 벗어나서, 녹화에서 고른 경유점 1개를 넣었다 (넣으면 15~47mm,
#            남은 차이는 대부분 녹화보다 높은 쪽 · 핑키 쪽 끝 자세 차이).
#   PINKY_ABOVE / PLACE: left_1 녹화 (놓는 자리가 가장 안정적이던 녹화). 네 경우 공통.
from __future__ import annotations

POSES = {
    # (쪽, 층): ABOVE, PICK, TRANSIT
    ("LEFT", 2): {   # left_2.jsonl
        "ABOVE":   [-82.3, 13.3, -90.9, 14.8, 11.4, 9.9],        # z≈254, 3~4s
        "PICK":    [-82.44, 5.44, -91.58, 9.31, 4.48, 8.52],     # z≈220, 0.0~1.2s 정지
        "TRANSIT": [6.94, 10.19, -91.49, 4.83, -1.84, 83.32],    # z≈228, 6.2s
    },
    ("LEFT", 1): {   # left_1.jsonl
        "ABOVE":   [-77.95, 6.32, -96.15, 11.25, -2.72, 12.12],  # z≈211, 시작 자세
        "PICK":    [-77.34, -11.25, -96.15, 17.13, -0.61, 17.92],  # z≈165, 2.6~6.0s 정지
        "TRANSIT": [-5.71, -4.83, -95.44, 21.53, 5.88, 78.04],   # z≈194, 8.4s
    },
    ("RIGHT", 2): {  # right_2.jsonl
        "ABOVE":   [-105.9, -10.54, -57.83, -3.16, 1.49, -14.85],  # z≈256, 시작 자세
        "PICK":    [-105.29, -18.63, -57.91, -7.38, 1.75, -13.18],  # z≈221, 2.4~4.0s 정지
        "TRANSIT": [5.8, -16.25, -57.21, -5.36, 9.4, 85.6],      # z≈235, 7.4s
    },
    ("RIGHT", 1): {  # ~/inbound_trajectory_v2/right_1.jsonl (2026-12-08 20:33 재녹화 v5, 원래 파일명 taught_..._351af92e)
        # 이전 녹화: right_1_v4.jsonl(20:29), right_1_v3.jsonl(20:22), right_1_old.jsonl(20:04). 백업 ~/phony_backup/inbound_poses.py.before_right1_v5_*
        # 13~15.6s(z186까지 내려갔다 다시 올라감 = 손으로 고쳐 잡은 구간)는 쓰지 않음
        "PRE": [
            ("ROTATE_HIGH", [-93.33, -0.87, -0.61, -9.75, 11.25, 6.41]),       # 4.4s, z≈402
            ("APPROACH", [-94.57, -30.93, -1.14, -55.19, -10.28, -1.93]),      # 7.4~8.0s 정지, z≈266
            ("APPROACH2", [-94.65, -18.98, -42.62, -26.19, -11.86, -4.13]),    # 10.6~11.6s 정지, z≈240
        ],
        "ABOVE":   [-95.62, -21.18, -74.61, 6.02, -10.72, 0.0],     # 16.0~16.8s 정지(집기 전), z≈180
        # PICK: 녹화(19.2~22.0s 정지, z≈145) [-97.82, -32.91, -74.61, 13.89, -6.28, -2.42]에서 25mm 위로
        #       (사용자 결정: +10mm → +15mm → +25mm. 15mm 값은 [-97.82, -30.99, -68.51, 5.88, -6.28, -2.42])
        "PICK":    [-97.82, -30.33, -63.56, 0.26, -6.28, -2.42],    # z≈170, 그리퍼 방향 그대로
        "LIFT":    [-97.82, 6.41, -74.35, -23.02, 4.13, 1.23],      # 24.0~27.0s 중앙값(집은 뒤), z≈230
        "MID": [
            ("TRANSIT", [-67.5, 5.8, -74.53, -26.27, 5.18, 19.86]),           # 27.8s, z≈224
            ("PINKY_HIGH", [3.69, 5.62, -74.53, -21.7, 15.02, 85.69]),        # 29.4s, z≈231
        ],
        "PINKY_ABOVE": [5.71, -33.92, -74.35, 12.48, 12.91, 92.98], # 34.0s, z≈141
        # PLACE: 녹화(36.4~41.0s 정지, z≈85) [5.27, -55.63, -73.82, 37.0, 13.18, 92.81]에서
        #        로봇 바깥쪽 수평으로 10mm (시험에서 잘 됨, 사용자 결정으로 고정). 높이 · 그리퍼 방향 그대로
        # 왼쪽(로봇이 앞을 볼 때 왼쪽, 수평)으로 10mm 더 (사용자 결정). 앞 10mm만 한 값: [4.77, -60.2, -63.59, 31.22, 13.16, 92.3]
        "PLACE":   [7.0, -60.32, -63.82, 32.09, 13.25, 94.59],
    },
}
PINKY_ABOVE = [11.5, -30.1, -96.1, 43.1, 5.7, 98.2]       # z≈134, left_1 10s
PLACE = [13.88, -41.3, -96.15, 53.34, 5.09, 97.47]        # z≈106, left_1 12.2~13.0s 정지
HOME = [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]                     # 시작할 때 먼저 이동 · 끝난 뒤 복귀

LEVEL_NAME = {2: "TOP(2)", 1: "BOTTOM(1)"}


def level_for_count(count: int) -> int | None:
    """그 쪽에 보이는 바구니 개수 → 집을 층. 2개면 위층(2), 1개면 아래층(1). 그 밖은 None(동작 거부)."""
    return count if count in (1, 2) else None


def build_plan(side: str, level: int, use_transit: bool = True, start_home: bool = True,
               place_fwd: int = 0) -> list[dict]:
    """Pi 스크립트가 순서대로 실행할 단계 목록. move는 관절각 이동(도착 확인), gripper는 열기/닫기."""
    p = POSES[(side, level)]
    tag = f"{side}_{level}"
    # 어느 자세(PICK · PLACE · PINKY_ABOVE)에서 HOME으로 가도 출발 높이보다 낮아지지 않음 (FK 확인)
    plan = [{"op": "move", "name": "HOME", "angles": HOME}] if start_home else []
    pinky_above = p.get("PINKY_ABOVE", PINKY_ABOVE)   # 경우별 값이 있으면 그것, 없으면 공통
    place = p.get("PLACE", PLACE)
    place_name = "PLACE"
    if place_fwd and place_fwd in p.get("PLACE_FWD", {}):   # 놓는 자리를 앞으로 (값이 있는 경우만)
        place, place_name = p["PLACE_FWD"][place_fwd], f"PLACE_FWD{place_fwd}MM"
    plan += [{"op": "gripper", "action": "open", "name": "GRIPPER_OPEN_INITIAL"}]
    plan += [{"op": "move", "name": f"{tag}_{name}", "angles": angles} for name, angles in p.get("PRE", [])]
    plan += [
        {"op": "move", "name": f"{tag}_ABOVE", "angles": p["ABOVE"]},
        {"op": "move", "name": f"{tag}_PICK", "angles": p["PICK"]},
        {"op": "gripper", "action": "close", "name": "GRIPPER_CLOSE", "stage": "EMPTY_PICKED"},
        {"op": "move", "name": f"{tag}_ABOVE_LIFT", "angles": p.get("LIFT", p["ABOVE"])},   # LIFT 녹화가 있으면 그것
    ]
    if "MID" in p:   # 녹화의 LIFT → 핑키 사이 정지 자세들 (TRANSIT 대신)
        plan += [{"op": "move", "name": f"{tag}_{name}", "angles": angles} for name, angles in p["MID"]]
    elif use_transit:
        plan.append({"op": "move", "name": f"{tag}_TRANSIT", "angles": p["TRANSIT"]})
    plan += [
        {"op": "move", "name": "PINKY_ABOVE", "angles": pinky_above},
        {"op": "move", "name": place_name, "angles": place},
        {"op": "gripper", "action": "open", "name": "GRIPPER_OPEN_RELEASE", "stage": "EMPTY_PLACED"},
        {"op": "move", "name": "PINKY_ABOVE_RETREAT", "angles": pinky_above},
    ]
    plan += [{"op": "move", "name": f"{tag}_{name}", "angles": angles} for name, angles in p.get("POST", [])]
    if start_home:   # PINKY_ABOVE → HOME: 출발 높이(z≈134)보다 낮아지지 않음 (FK 확인)
        plan.append({"op": "move", "name": "HOME_RETURN", "angles": HOME})
    return plan


def plan_lines(plan: list[dict]) -> list[str]:
    out = []
    for i, s in enumerate(plan, 1):
        if s["op"] == "move":
            out.append(f"{i:2d}. MOVE    {s['name']:22s} {s['angles']}")
        else:
            stage = f"  -> [{s['stage']}]" if s.get("stage") else ""
            out.append(f"{i:2d}. GRIPPER {s['action'].upper():22s}{stage}")
    return out


if __name__ == "__main__":   # python3 -m phony.inbound_poses : 네 경우 계획 전부 출력 (팔 안 움직임)
    for key in POSES:
        print(f"\n== {key[0]} {LEVEL_NAME[key[1]]}")
        print("\n".join(plan_lines(build_plan(*key))))
