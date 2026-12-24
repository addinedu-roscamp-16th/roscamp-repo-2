"""vision.launch.py: detector · camera 인자가 띄우는 노드(launch만 풀고 노드는 띄우지 않는다)."""

import importlib.util
from pathlib import Path

import pytest

launch = pytest.importorskip("launch")
pytest.importorskip("launch_ros")
from launch import LaunchContext  # noqa: E402

PKG = Path(__file__).resolve().parents[1]
REPO = PKG.parents[1]


@pytest.fixture
def started(monkeypatch):
    spec = importlib.util.spec_from_file_location("vision_launch", PKG / "launch" / "vision.launch.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "get_package_share_directory", lambda name: str(PKG))
    for name in module.DDS_PROFILE_ENV:
        monkeypatch.delenv(name, raising=False)

    def run(**args):
        context = LaunchContext()
        given = {"robot": "pode2", "robots_file": str(REPO / "config" / "robots.yaml"), **args}
        for action in module.generate_launch_description().entities:
            if isinstance(action, launch.actions.DeclareLaunchArgument):
                default = "".join(s.perform(context) for s in action.default_value or [])
                context.launch_configurations[action.name] = given.get(action.name, default)
        return {n._Node__node_executable: n for n in module._setup(context)}

    return run


def extra_env(node):
    return {"".join(s.text for s in k): "".join(s.text for s in v)
            for k, v in node.process_description._Executable__additional_env or []}


def test_default_is_the_camera_only(started):
    nodes = started()
    assert list(nodes) == ["camera_rx"]
    assert extra_env(nodes["camera_rx"]) == {}


def test_detector_comes_with_a_bigger_shared_memory_for_images(started):
    nodes = started(detector="true")
    assert list(nodes) == ["camera_rx", "detector"]
    path, = extra_env(nodes["camera_rx"]).values()
    assert Path(path).is_file()


def test_given_dds_profile_is_kept(started, monkeypatch):
    monkeypatch.setenv("FASTRTPS_DEFAULT_PROFILES_FILE", "/some/profile.xml")
    assert extra_env(started(detector="true")["camera_rx"]) == {}


def test_camera_can_be_left_out(started):
    assert list(started(detector="true", camera="false")) == ["detector"]


def test_tracks_node_is_off_by_default_and_in_the_robot_namespace(started):
    assert "track_node" not in started(detector="true")
    nodes = started(detector="true", tracks="true")
    assert list(nodes) == ["camera_rx", "detector", "track_node"]
    node = nodes["track_node"]
    context = LaunchContext()

    def text(value):
        return value if isinstance(value, str) else "".join(s.perform(context) for s in value)

    assert text(node._Node__node_namespace) == "pode2"
    assert [(text(a), text(b)) for a, b in node._Node__remappings] == [("/tf", "tf"),
                                                                       ("/tf_static", "tf_static")]


@pytest.mark.parametrize("args", [{"detector": "true", "with_avoid": "true"}, {"detector": "yes"},
                                  {"robot": "pode9"}])
def test_refuses(started, args):
    with pytest.raises(Exception):
        started(**args)
