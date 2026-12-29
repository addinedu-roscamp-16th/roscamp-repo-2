"""두 카메라 영상 짝 맞추기(카메라 없음)."""
import pytest

pytest.importorskip("cv2")

from arm_stand_box.vision.camera import choose_pair  # noqa: E402


def test_the_closest_fresh_pair_is_chosen():
    left = [(1, 10.000, "a"), (2, 10.033, "b")]
    right = [(1, 10.030, "c"), (2, 10.070, "d")]
    pair = choose_pair(left, right, (0, 0), 10.08, 250)
    assert [f[2] for f in pair] == ["b", "c"]


def test_used_or_old_frames_are_never_paired():
    left, right = [(1, 10.0, "a")], [(1, 10.0, "c")]
    assert choose_pair(left, right, (1, 0), 10.01, 250) is None
    assert choose_pair(left, right, (0, 0), 10.5, 250) is None
