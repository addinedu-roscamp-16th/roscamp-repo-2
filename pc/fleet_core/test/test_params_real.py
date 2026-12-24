"""실물 제안 설정(fleet_params_real.yaml)은 기본 파일과 정해진 키만 다르다."""
import dataclasses

from fleet_core.common.params import DEFAULT_PARAMS, load_params

REAL = DEFAULT_PARAMS.with_name("fleet_params_real.yaml")
# 실물 제안으로 바꾼 키. 늘리거나 줄이면 README(results/2026-12-06/fleet_config)도 고친다
# dock_front: 실물 도킹 노드를 붙이기 전까지 도크 자리까지 몰고 간다(S7-2)
# swap_timeout_by_arm arm_ship 120 s는 12-23부터 기본 파일에도 있어 차이가 아니다(PR #95 실측)
CHANGED = {"battery_low_pct": 20.0, "dock_front": False}


def test_the_real_file_differs_from_the_default_only_in_the_proposed_keys():
    default, real = load_params(), load_params(REAL)
    diff = {f.name: getattr(real, f.name) for f in dataclasses.fields(real)
            if getattr(real, f.name) != getattr(default, f.name)}
    assert diff == CHANGED


def test_the_default_file_keeps_the_battery_cut_off_off():
    assert load_params().battery_low_pct == 0.0
    # 출고 팔 120 s는 12-23부터 기본에도 있다(PR #95 실측 65 · 66 · 82 s)
    assert load_params().swap_timeout_by_arm == {"arm_ship": 120.0}
