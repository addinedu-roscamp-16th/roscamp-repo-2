"""설정과 프로필 읽기, 기본값이 안전한 쪽인지. torch가 없어도 돈다."""
from pathlib import Path

import pytest
from arm_stand_box import assets
from arm_stand_box.settings import PACKAGE, load_config, load_profile

PROFILES = sorted(p.stem for p in (PACKAGE / "profiles").glob("*.toml"))


def test_the_packaged_config_cannot_reach_a_real_robot():
    config = load_config()
    assert config.robot.host == "" and config.robot.allow_real is False
    assert config.profile in PROFILES


@pytest.mark.parametrize("name", PROFILES)
def test_every_packaged_profile_points_to_packaged_files(name):
    profile = load_profile(name)
    assert assets.model_path(profile.policy).is_file()
    for file in (profile.compensation.servo, profile.compensation.j3):
        assert (assets.ASSETS / "calibration" / file).is_file()


@pytest.mark.parametrize("old, new, why", [
    ("j4_stop_c = 60.0", "j4_stop_x = 60.0", "unknown keys"),
    ("j4_stop_c = 60.0", 'j4_stop_c = "60"', "float expected"),
    ("j4_stop_c = 60.0", "j4_stop_c = 0", "above 0"),
    ("j4_stop_c = 60.0", "j4_stop_c = inf", "finite"),
    ('mode = "b1"', 'mode = "b9"', "compensation.mode"),
    ("steps = 20", "steps = 0", "1 or more"),
    ('policy = "ep20s"', "", "policy is missing"),
])
def test_a_wrong_profile_is_refused(tmp_path, old, new, why):
    text = (PACKAGE / "profiles" / "ep20s_b1.toml").read_text(encoding="utf-8")
    assert old in text
    path = Path(tmp_path) / "x.toml"
    path.write_text(text.replace(old, new), encoding="utf-8")
    with pytest.raises(ValueError, match=why):
        load_profile(str(path))


def test_an_unknown_profile_lists_the_known_ones():
    with pytest.raises(ValueError, match="ep20s_b1"):
        load_profile("nope")
