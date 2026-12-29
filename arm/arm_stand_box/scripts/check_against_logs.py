#!/usr/bin/env python3
"""실물 회차 로그(steps.jsonl)의 관절 · 상자 값을 다시 넣어, 같은 행동 · 목표 · 명령이 나오는지 본다(개발용).

로봇과 통신하지 않는다. 정책 원본 파일을 주면 패키지에 없는 정책의 회차도 본다.
  python scripts/check_against_logs.py ~/jetcobot_rl_real/logs [--policy ep18p5s=<원본.pt> ...]
  --export <파일.json> --episodes <회차 이름> ...   시험용 표본(test/data) 만들기
"""
import argparse
import json
from collections import Counter
from pathlib import Path

import numpy as np
from arm_stand_box.assets import MANIFEST
from arm_stand_box.motion import step_plan as sp
from arm_stand_box.policy.actor import load_actor, load_actor_file

STATUS = {"step": sp.OK, "step_ik_fail_hold": sp.IK_FAILED,
          "STOP_cmd_outside_firmware_limits": sp.OUTSIDE_FIRMWARE_LIMITS,
          "STOP_step_too_large": sp.STEP_TOO_LARGE, "STOP_floor_risk_before_step": sp.FLOOR_RISK}


def episode(path):
    """→ (StepParams, [걸음 기록]). 실행 옵션은 로그에 없으므로 걸음 기록에서 되짚는다."""
    rows = [json.loads(line) for line in path.open()]
    rows = [r for r in rows if r["kind"] in STATUS]
    scale = next((r["target_scale"] for r in rows if "target_scale" in r), 1.0)
    floor = 20.0 if any(r.get("height_clamped") for r in rows) else 0.0
    biggest = max((np.abs(np.subtract(r["q_cmd"], r["q"])).max() for r in rows
                   if r["kind"] == "step"), default=0.0)
    # 바닥 여유는 5 mm 또는 1 mm로 실행했다. 5 mm보다 작은 여유로 보낸 걸음이 있으면 1 mm다.
    tight = any(r["pred_real_clear_mm"] < 5.0 for r in rows if r["kind"] == "step")
    return sp.StepParams(target_scale=scale, min_tcp_h_mm=floor,
                         max_step_deg=30.0 if biggest > 15.0 else 15.0,
                         floor_margin_mm=1.0 if tight or floor else 5.0), rows


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("logs", type=Path)
    ap.add_argument("--policy", action="append", default=[])
    ap.add_argument("--export", type=Path)
    ap.add_argument("--episodes", nargs="*")
    a = ap.parse_args()
    actors = {name: load_actor(name) for name in MANIFEST}
    for item in a.policy:
        name, path = item.split("=", 1)
        actors[name] = load_actor_file(path)

    worst, statuses, skipped, sample = Counter(), Counter(), Counter(), {}
    for path in sorted(a.logs.glob("rl_episode_comp_*/steps.jsonl")):
        name = path.parent.name
        policy = name.rsplit("_", 1)[1]
        params, rows = episode(path)
        if policy not in actors:
            skipped[policy] += len(rows)
            continue
        for r in rows:
            box = np.array(r["box_mm"]) / 1000
            plan = sp.plan_step(actors[policy], r["q"], box, r["box_quat"], params,
                                r.get("track_sag_mm", 10.0))
            same = plan.status == STATUS[r["kind"]]
            statuses[(r["kind"], plan.status, "같음" if same else "다름")] += 1
            if not same:
                print("상태 다름:", name, r["step"], r["kind"], plan.status, params)
            pairs = [("행동", plan.action, r["action"]),
                     ("목표 TCP mm", plan.tcp_target_mm, r["tcp_target_mm"])]
            if "q_target" in r:
                pairs.append(("목표 관절 deg", plan.q_target, r["q_target"]))
            if "q_cmd" in r:
                pairs.append(("명령 관절 deg", plan.q_command, r["q_cmd"]))
            if "j2_twostage" in r:
                stages = sp.two_stage_j2(r["q"], plan, params)
                logged = r["j2_twostage"]
                pairs += [("B2 1단계 deg", stages[0], logged["stage1"]),
                          ("B2 2단계 deg", stages[1], logged["stage2"])]
            for label, new, old in pairs:
                worst[label] = max(worst[label], float(np.abs(np.subtract(new, old)).max()))
        if a.episodes and name in a.episodes:
            keep = ("step", "q", "box_mm", "box_quat", "action", "tcp_target_mm", "q_target",
                    "q_cmd", "track_sag_mm")
            sample[name] = {"policy": policy, "params": vars(params), "steps": [
                {"status": STATUS[r["kind"]], **{k: r[k] for k in keep if k in r}} for r in rows]}

    print("걸음 상태:", *(f"{k}: {v}" for k, v in sorted(statuses.items())), sep="\n  ")
    print("로그와 가장 크게 다른 값:", *(f"{k}: {v:.3g}" for k, v in worst.items()), sep="\n  ")
    if skipped:
        print("정책 파일이 없어 건너뜀:", dict(skipped))
    if a.export:
        a.export.write_text(json.dumps(sample, ensure_ascii=False) + "\n", encoding="utf-8")
        print("표본:", a.export, {k: len(v["steps"]) for k, v in sample.items()})


if __name__ == "__main__":
    main()
