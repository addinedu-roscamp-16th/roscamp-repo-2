"""주행 관제 실행 창의 판단(fleet_launcher_core) 시험. ROS 없이 돈다.

설계: docs/superpowers/specs/2026-12-18-fleet-launcher-design.md
"""
import itertools
import json
from pathlib import Path

import pytest
from fleet_launcher_core import (
    ALWAYS_NODES,
    DEVICE_KEYS,
    DEVICE_LABELS,
    MOCK_ACTIONS,
    PODES,
    READ_FAIL_LIMIT,
    START_TIMEOUT_S,
    Choice,
    Observation,
    Proc,
    Status,
    action_names,
    button_for,
    check_server,
    choice_notes,
    default_server,
    descendants,
    fault_text,
    is_exe,
    launch_args,
    load_settings,
    network_verdict,
    owner_session,
    parse_names,
    read_procs,
    resolve_workspace,
    save_settings,
    shell_command,
    status_from,
    status_on_read_failure,
)


@pytest.mark.parametrize("p1,p2,p3,phody,phony", list(itertools.product([True, False], repeat=5)))
def test_launch_args_all_combinations(p1, p2, p3, phody, phony):
    a = launch_args(Choice(p1, p2, p3, phody, phony, "1.2.3.4:11811"))
    names = [n for n, m in zip(PODES, (p1, p2, p3), strict=True) if m]
    assert a["fake_robots"] == (" ".join(names) or "none")
    arms = (["arm_left", "arm_right"] if phody else []) + (["arm_ship"] if phony else [])
    assert a["fake_arms"] == (" ".join(arms) or "none")
    assert set(a) == {"fake_robots", "fake_arms"}


def test_launch_args_mixed_podes():
    assert launch_args(Choice(pode1_mock=False))["fake_robots"] == "pode2 pode3"
    assert launch_args(Choice(pode2_mock=False))["fake_robots"] == "pode1 pode3"


def test_launch_args_all_real_podes():
    c = Choice(pode1_mock=False, pode2_mock=False, pode3_mock=False)
    assert launch_args(c)["fake_robots"] == "none"


def test_real_devices_order():
    assert Choice(pode3_mock=False, phony_mock=False).real_devices() == ["pode3", "phony"]
    assert Choice().real_devices() == []
    assert list(Choice().mocks()) == list(DEVICE_KEYS)


def test_device_tables_keys():
    assert PODES == ("pode1", "pode2", "pode3")
    assert DEVICE_KEYS == ("pode1", "pode2", "pode3", "phody", "phony")
    assert list(MOCK_ACTIONS) == list(DEVICE_KEYS) and list(DEVICE_LABELS) == list(DEVICE_KEYS)
    assert DEVICE_LABELS["pode2"] == "Pode2"


def test_check_server_ok_and_trimmed():
    assert check_server(" 192.168.0.168:11811\n") == ("192.168.0.168:11811", None)
    assert check_server("10.0.0.1:1")[1] is None and check_server("10.0.0.1:65535")[1] is None


@pytest.mark.parametrize("bad", ["", "   ", "localhost:11811", "256.1.1.1:11811", "1.2.3:11811",
                                 "1.2.3.4", "1.2.3.4:0", "1.2.3.4:70000", "1.2.3.4:x",
                                 "1.2.3.4:11811,1.2.3.5:11811", "1.2.3.4:11811;1.2.3.5:11811",
                                 "1.2.3.4:１１８１１", "1.2.3.4:²", "１.2.3.4:11811", "1.2.3.4:123456"])
def test_check_server_rejects(bad):
    value, err = check_server(bad)
    assert value is None and err


def test_check_server_messages():
    assert "넣으세요" in check_server("")[1]
    assert "하나만" in check_server("1.2.3.4:1,1.2.3.5:1")[1]
    assert "IP:포트" in check_server("localhost:11811")[1]


def test_resolve_workspace(tmp_path):
    (tmp_path / "ws/install").mkdir(parents=True)
    (tmp_path / "ws/install/setup.bash").write_text("")
    assert resolve_workspace({"IPONIC_WS": str(tmp_path / "ws")}, tmp_path) == (tmp_path / "ws", None)
    path, err = resolve_workspace({}, tmp_path)          # 없으면 ~/iponic_ws
    assert path == tmp_path / "iponic_ws" and "빌드되지 않았습니다" in err and str(path) in err


def test_shell_command():
    cmd = shell_command(Path("/r"), Path("/w"), Choice(True, True, True, False, True, "1.2.3.4:11811"))
    assert cmd == ("export IPONIC_REPO=/r IPONIC_WS=/w FLEET_DS=1.2.3.4:11811 FLEET_DOMAIN_ID=6 "
                   "FLEET_LOCAL=0 && source tools/run/pane_env.sh ros real && ros2 launch "
                   "iponic_bringup estop_it.launch.py 'fake_robots:=pode1 pode2 pode3' "
                   "fake_arms:=arm_ship")


def test_shell_command_quotes_paths():
    cmd = shell_command(Path("/a b/r"), Path("/c d/w"), Choice(server="1.2.3.4:11811"))
    assert "IPONIC_REPO='/a b/r'" in cmd and "IPONIC_WS='/c d/w'" in cmd


def test_settings_round_trip(tmp_path):
    p = tmp_path / "x/fleet_launcher.json"
    c = Choice(False, True, False, False, True, "1.2.3.4:11811")
    save_settings(p, c)
    assert load_settings(p, "9.9.9.9:11811") == c


def test_default_server(tmp_path):
    (tmp_path / "tools/net").mkdir(parents=True)
    (tmp_path / "tools/net/net_ds.sh").write_text("# x\nDS_FLEET=10.0.0.9:11811   # 0번\nDS_CENTRAL=\n")
    assert default_server(tmp_path) == "10.0.0.9:11811"
    assert default_server(tmp_path / "none") == ""


def test_default_server_real_file_is_valid():
    repo = Path(__file__).resolve().parents[3]
    assert check_server(default_server(repo))[1] is None


def test_load_settings_old_pode_key_applies_to_all(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"pode": "real", "server": "1.2.3.4:11811"}))
    c = load_settings(p, "9.9.9.9:11811")
    assert (c.pode1_mock, c.pode2_mock, c.pode3_mock) == (False, False, False)


def test_load_settings_new_keys_win(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"pode": "real", "pode2": "mock"}))
    c = load_settings(p, "9.9.9.9:11811")
    assert (c.pode1_mock, c.pode2_mock, c.pode3_mock) == (False, True, False)


def test_save_settings_writes_only_new_keys(tmp_path):
    p = tmp_path / "s.json"
    save_settings(p, Choice(pode2_mock=False, server="1.2.3.4:11811"))
    data = json.loads(p.read_text())
    assert "pode" not in data
    assert (data["pode1"], data["pode2"], data["pode3"]) == ("mock", "real", "mock")


@pytest.mark.parametrize("text", [None, "not json", "[]", '{"pode": "real"}',
                                  '{"pode": 3, "phody": "x", "phony": null, "server": 5}'])
def test_load_settings_falls_back(tmp_path, text):
    p = tmp_path / "s.json"
    if text is not None:
        p.write_text(text)
    c = load_settings(p, "9.9.9.9:11811")
    assert isinstance(c, Choice) and isinstance(c.server, str)
    if text in (None, "not json", "[]", '{"pode": 3, "phody": "x", "phony": null, "server": 5}'):
        assert c == Choice(server="9.9.9.9:11811")
    if text == '{"pode": "real"}':
        assert c == Choice(False, False, False, server="9.9.9.9:11811")


@pytest.mark.parametrize("bad", ["1.2.3.4", "１.2.3.4:11811", "a, b", ""])
def test_load_settings_replaces_bad_server(tmp_path, bad):   # 모양이 틀린 저장값은 기본 주소로
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"pode": "real", "server": bad}))
    assert load_settings(p, "9.9.9.9:11811") == Choice(False, False, False, server="9.9.9.9:11811")


FM = "/a b/ws/install/fleet_manager/lib/fleet_manager/fleet_manager_node"   # 공백 든 경로
TREE = [
    (1, 0, ["/sbin/init"]),
    (100, 1, ["tmux", "new-session", "-d"]),
    (200, 100, ["bash"]),
    (300, 200, ["/usr/bin/python3", "/opt/ros/jazzy/bin/ros2", "launch", "iponic_bringup",
                "estop_it.launch.py"]),
    (400, 300, ["/usr/bin/python3", FM, "--ros-args", "-r", "__node:=fleet_manager"]),
    (500, 300, ["/a b/ws/install/estop/lib/estop/estop_node", "--ros-args"]),
    (600, 200, ["grep", "fleet_manager_node"]),
]


def make_proc(root, pid, ppid, argv, comm="x"):
    d = root / str(pid)
    d.mkdir(parents=True)
    (d / "stat").write_text(f"{pid} ({comm}) S {ppid} 1 1 0 -1\n")
    (d / "cmdline").write_bytes(b"".join(a.encode() + b"\0" for a in argv))


def procs_of(tree):
    return [Proc(pid, ppid, tuple(argv)) for pid, ppid, argv in tree]


def test_read_procs(tmp_path):
    for pid, ppid, argv in TREE:
        make_proc(tmp_path, pid, ppid, argv)
    make_proc(tmp_path, 700, 2, [], comm="kworker/0:1 (x) y")   # 커널 스레드, 이름에 괄호 · 공백
    (tmp_path / "self").mkdir()                                  # 숫자 아닌 이름
    (tmp_path / "800").mkdir()                                   # stat 없음(사라진 프로세스)
    procs = {p.pid: p for p in read_procs(tmp_path)}
    assert set(procs) == {1, 100, 200, 300, 400, 500, 600, 700}
    assert procs[400].ppid == 300 and procs[400].argv[1] == FM
    assert procs[700] == Proc(700, 2, ())


def test_read_procs_missing_root_raises(tmp_path):
    with pytest.raises(OSError):
        read_procs(tmp_path / "nope")


def test_is_exe_interpreter_or_direct():
    assert is_exe(("/usr/bin/python3", FM, "--ros-args"), "fleet_manager_node")
    assert is_exe(("/x/lib/estop/estop_node", "--ros-args"), "estop_node")
    assert is_exe(("python3.12", "/x/estop_node"), "estop_node")


def test_is_exe_not_tools_mentioning_name():
    assert not is_exe(("grep", "fleet_manager_node"), "fleet_manager_node")
    assert not is_exe(("vim", FM), "fleet_manager_node")
    assert not is_exe(("/usr/bin/python3", "-m", "pytest", "fleet_manager_node"), "fleet_manager_node")
    assert not is_exe((FM + "_old",), "fleet_manager_node")
    assert not is_exe((), "fleet_manager_node")


def test_descendants_and_owner():
    procs = procs_of(TREE)
    assert descendants([200], procs) == {200, 300, 400, 500, 600}
    assert owner_session(400, procs, {200: "iponic-fleet"}) == "iponic-fleet"
    assert owner_session(400, procs, {}) is None


def test_descendants_survives_cycle():
    assert descendants([1], [Proc(1, 2, ("a",)), Proc(2, 1, ("b",))]) == {1, 2}


def test_owner_session_survives_cycle():
    assert owner_session(1, [Proc(1, 2, ("a",)), Proc(2, 1, ("b",))], {}) is None


@pytest.mark.parametrize("obs,deadline,now,want", [
    (Observation(False, False, False), None, 0, Status.OFF),
    (Observation(False, True, True), 10, 0, Status.OFF),      # 세션 없으면 꺼짐
    (Observation(True, True, True), None, 0, Status.ON),
    (Observation(True, True, True), 10, 0, Status.ON),
    (Observation(True, False, True), 10, 5, Status.STARTING),
    (Observation(True, True, False), 10, 10, Status.FAULT),   # 기한이 되면 이상
    (Observation(True, False, False), None, 0, Status.FAULT),
    # 창을 다시 열어 기한을 모를 때는 세션 나이로 판단
    (Observation(True, False, True, age_s=5), None, 0, Status.STARTING),
    (Observation(True, False, True, age_s=START_TIMEOUT_S), None, 0, Status.FAULT),
    (Observation(True, True, True, age_s=5), None, 0, Status.ON),
])
def test_status_from(obs, deadline, now, want):
    assert status_from(obs, deadline, now) is want


def test_button_for():
    assert button_for(Status.OFF) == ("실행", True)
    assert button_for(Status.ON) == ("정지", True)
    assert button_for(Status.FAULT) == ("정지", True)
    assert button_for(Status.STARTING)[1] is False and button_for(Status.STOPPING)[1] is False


def test_fault_text():
    t = fault_text(Observation(True, False, True))
    assert t.startswith("주행 관제가 꺼졌습니다") and "tmux attach -t iponic-fleet" in t
    assert "정지하면 화면 로그가 지워집니다" in t and "~/.ros/log" in t
    assert fault_text(Observation(True, True, False)).startswith("비상정지가 꺼졌습니다")
    assert fault_text(Observation(True, False, False)).startswith("주행 관제와 비상정지가 꺼졌습니다")
    for t in (fault_text(Observation(True, a, b)) for a, b in [(False, True), (True, False)]):
        assert "fleet_manager" not in t and "estop" not in t   # 세션 이름 iponic-fleet은 쳐야 하므로 둠


ALL_MOCK = Choice(True, True, True, True, True, "1.2.3.4:11811")
ALL_REAL = Choice(False, False, False, False, False, "1.2.3.4:11811")
BRIDGE = {"/service_bridge"}


def svc(*actions):
    return {f"{a}/_action/send_goal" for a in actions} | {"/x/get_parameters"}


def test_parse_and_actions():
    assert parse_names("/a\n\n  /b \nWARNING x\n/_ros2cli_123/get_parameters\n") == {"/a", "/b"}
    assert action_names(svc("/pode1/move_to")) == {"/pode1/move_to"}


def test_mock_actions_table():
    for n in (1, 2, 3):
        assert MOCK_ACTIONS[f"pode{n}"] == tuple(f"/pode{n}/{a}" for a in ("move_to", "dock", "retreat"))
    assert MOCK_ACTIONS["phody"] == ("/workcell/fill_basket",)
    assert MOCK_ACTIONS["phony"] == ("/arm_ship/swap_basket",)


def test_network_clean_all_mock():
    assert network_verdict(BRIDGE, svc(), ALL_MOCK) == ([], [])


def test_network_empty_notes():
    blockers, notes = network_verdict(set(), set(), ALL_MOCK)
    assert blockers == [] and len(notes) == 1 and "아무것도 보이지 않습니다" in notes[0]


def test_network_services_only_still_blocks():          # 노드 목록이 비어도 서비스 증거로 막음
    blockers, notes = network_verdict(set(), svc("/pode3/dock"), ALL_MOCK)
    assert len(blockers) == 1 and "Pode" in blockers[0]
    assert not any("아무것도 보이지 않습니다" in n for n in notes)


@pytest.mark.parametrize("node", ["/fleet_manager", "/estop"])
def test_network_always_blocks_even_all_real(node):
    blockers, _ = network_verdict(BRIDGE | {node}, svc(), ALL_REAL)
    assert blockers == [ALWAYS_NODES[node]]


@pytest.mark.parametrize("dev,action,label", [("pode2", "/pode2/move_to", "Pode2"),
                                              ("phody", "/workcell/fill_basket", "Phody"),
                                              ("phony", "/arm_ship/swap_basket", "Phony")])
def test_network_mock_name_taken(dev, action, label):
    blockers, _ = network_verdict(BRIDGE, svc(action), ALL_MOCK)
    assert len(blockers) == 1 and label in blockers[0] and "목업" in blockers[0]
    blockers, _ = network_verdict(BRIDGE, svc(action), ALL_REAL)   # 실물로 고르면 정상
    assert blockers == []


def test_network_real_notes():
    _, notes = network_verdict(BRIDGE, svc(), ALL_REAL)
    assert [n for n in notes if "Pode" in n] == [
        f"실물 Pode{k}가 아직 망에 보이지 않습니다(켜지면 붙습니다)" for k in (1, 2, 3)]
    assert not any("로봇 쪽 도킹" in n for n in notes)      # 고를 때 choice_notes로
    _, notes = network_verdict(BRIDGE, svc(*MOCK_ACTIONS["pode1"], *MOCK_ACTIONS["pode2"], *MOCK_ACTIONS["pode3"]),
                              ALL_REAL)
    assert not any("실물 Pode" in n for n in notes)


def test_network_verdict_estop_expected_skips_estop():
    # 비상정지가 브리지에 이미 있어야 하는 경우: 그 노드는 거절이 아니다
    assert network_verdict({"/estop"}, svc(), ALL_MOCK, estop_expected=True) == ([], [])
    blockers, _ = network_verdict({"/estop"}, svc(), ALL_MOCK)
    assert blockers == [ALWAYS_NODES["/estop"]]


def test_network_verdict_estop_expected_keeps_fleet():
    blockers, _ = network_verdict({"/fleet_manager", "/estop"}, svc(), ALL_MOCK, estop_expected=True)
    assert blockers == [ALWAYS_NODES["/fleet_manager"]]


def test_network_verdict_per_pode():
    c = Choice(pode1_mock=False)
    blockers, _ = network_verdict(BRIDGE, svc("/pode2/move_to"), c)
    assert len(blockers) == 1 and blockers[0].startswith("망에 이미 Pode2가 보입니다")
    blockers, _ = network_verdict(BRIDGE, svc("/pode1/move_to"), c)   # pode1은 실물이라 막지 않음
    assert blockers == []


def test_choice_notes_any_real_pode():
    assert choice_notes(Choice(pode3_mock=False)) == ["실물 Pode는 로봇 쪽 도킹을 씁니다"]
    assert choice_notes(Choice(phody_mock=False)) == []


def test_choice_notes_docking():
    assert choice_notes(ALL_REAL) == ["실물 Pode는 로봇 쪽 도킹을 씁니다"]
    assert choice_notes(ALL_MOCK) == []


def test_network_texts_have_no_internal_names():
    blockers, notes = network_verdict(BRIDGE | set(ALWAYS_NODES),
                                      svc(*sum(MOCK_ACTIONS.values(), ())), ALL_MOCK)
    _, real_notes = network_verdict(BRIDGE, svc(), ALL_REAL)
    for t in blockers + notes + real_notes + choice_notes(ALL_REAL):
        assert "fleet" not in t and "estop" not in t and "_action" not in t


@pytest.mark.parametrize("current", [Status.ON, Status.STARTING])
def test_read_failures_turn_running_into_fault(current):
    assert status_on_read_failure(current, READ_FAIL_LIMIT - 1) is current
    assert status_on_read_failure(current, READ_FAIL_LIMIT) is Status.FAULT


@pytest.mark.parametrize("current", [Status.OFF, Status.FAULT, Status.STOPPING])
def test_read_failures_leave_other_states(current):
    assert status_on_read_failure(current, READ_FAIL_LIMIT + 5) is current
