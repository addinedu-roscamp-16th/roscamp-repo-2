"""tools/ci/check_contract.py 시험. 작은 가짜 저장소를 만들어 각 검사가 맞게 걸리는지 본다."""
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_contract as cc  # noqa: E402

CONTRACT = """\
version: 1.0
qos_profiles:
  STATE: {reliability: best_effort, durability: volatile, depth: 5}
topics:
  - {key: robot_state, name: "/{pode}/state", type: fleet_interfaces/msg/RobotState, qos: STATE}
services:
  - {key: hello, name: /bridge/hello, type: fleet_interfaces/srv/Hello}
actions: []
"""

NODE_OK = """\
from fleet_core.common.contract import load_contract

class Node:
    def __init__(self):
        self.contract = load_contract("x")
        name = self.contract.name
        self.create_publisher(T, name("robot_state"), self._qos("robot_state"))
        self.create_client(H, self.contract.name("hello"))

    def _qos(self, key):
        return self.contract.qos(key)
"""


def make_repo(root: Path, contract: str = CONTRACT, node: str = NODE_OK) -> Path:
    (root / "interfaces/fleet_interfaces/msg").mkdir(parents=True)
    (root / "interfaces/fleet_interfaces/srv").mkdir(parents=True)
    (root / "interfaces/fleet_interfaces/msg/RobotState.msg").write_text("int32 a\n")
    (root / "interfaces/fleet_interfaces/srv/Hello.srv").write_text("---\nbool ok\n")
    (root / "interfaces/fleet_interfaces/contract.yaml").write_text(contract)
    (root / "docs/설계").mkdir(parents=True)
    (root / "docs/설계/인터페이스_명세.md").write_text("# 명세\n")
    (root / "pc/pkg/pkg").mkdir(parents=True)
    (root / "pc/pkg/pkg/node.py").write_text(node)
    return root


def run(root: Path, *extra: str) -> tuple[int, str]:
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = cc.main(["--repo", str(root), *extra])
    return code, buf.getvalue()


def git(root: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True)


def commit_all(root: Path, msg: str) -> None:
    git(root, "add", "-A")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", msg)


@pytest.fixture(autouse=True)
def _no_actions(monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)


def test_clean_repo_passes_and_follows_aliases_and_wrappers(tmp_path):
    code, out = run(make_repo(tmp_path))
    assert code == 0
    assert "contract 준수 검사: 준수" in out
    assert "contract 키 2개 중 코드에서 찾은 키 2개" in out  # 별명 name(), 감싼 _qos() 모두 읽음


def test_unknown_key_is_serious(tmp_path):
    node = NODE_OK.replace('name("robot_state")', 'name("robot_stat")')
    code, out = run(make_repo(tmp_path, node=node))
    assert code == 1
    assert "[심각] C1" in out and "robot_stat" in out


def test_bad_contract_file_is_serious(tmp_path):
    bad = """\
version: 1.0
qos_profiles:
  STATE: {reliability: best_effort, durability: volatile, depth: 5}
topics:
  - {key: robot_state, name: "/{pode}/state", type: fleet_interfaces/msg/RobotState, qos: LATCHED}
services:
  - {key: hello, name: /bridge/hello, type: fleet_interfaces/srv/Missing}
  - {key: hello, name: /bridge/hello_again, type: fleet_interfaces/srv/Hello}
actions: []
"""
    code, out = run(make_repo(tmp_path, contract=bad))
    assert code == 1
    assert "QoS `LATCHED`" in out  # 없는 QoS 프로필
    assert "Missing" in out        # 없는 타입 파일
    assert "두 번" in out          # 키 중복


def test_bad_qos_values_are_serious(tmp_path):
    bad = CONTRACT.replace("{reliability: best_effort, durability: volatile, depth: 5}",
                           "{reliability: reliabel, durability: volatile, depth: 0}")
    code, out = run(make_repo(tmp_path, contract=bad))
    assert code == 1
    assert "reliability `reliabel`" in out and "depth `0`" in out
    assert "durability `" not in out  # 맞는 durability는 걸리지 않음


def test_literal_name_is_only_a_warning_and_standard_names_are_ignored(tmp_path):
    node = NODE_OK + (
        "\ndef f(n):\n"
        "    n.create_publisher(T, '/my/topic', 10)\n"
        "    n.create_subscription(T, '/clock', cb, 10)\n")
    code, out = run(make_repo(tmp_path, node=node))
    assert code == 0
    assert "[주의] W1" in out and "/my/topic" in out
    assert "/clock" not in out


def test_tests_and_skipped_packages_are_not_scanned(tmp_path):
    root = make_repo(tmp_path)
    (root / "pc/pkg/test").mkdir()
    (root / "pc/pkg/test/test_x.py").write_text('contract.name("nope")\n')
    (root / "pode/podeamr/podeamr").mkdir(parents=True)
    (root / "pode/podeamr/podeamr/n.py").write_text('n.create_publisher(T, "/cmd_x", 10)\n')
    code, out = run(root)
    assert code == 0 and "nope" not in out and "/cmd_x" not in out


def _diff_repo(tmp_path):
    root = make_repo(tmp_path)
    git(root, "init", "-q", "-b", "dev")
    commit_all(root, "base")
    git(root, "switch", "-q", "-c", "work")
    return root


def test_interface_change_without_spec_and_version_is_serious(tmp_path):
    root = _diff_repo(tmp_path)
    (root / "interfaces/fleet_interfaces/msg/RobotState.msg").write_text("int32 a\nint32 b\n")
    commit_all(root, "change msg")
    code, out = run(root, "--base", "dev")
    assert code == 1
    assert out.count("[심각] C3") == 2  # 명세 없음 + contract 그대로


def test_contract_change_needs_version_bump(tmp_path):
    root = _diff_repo(tmp_path)
    c = root / "interfaces/fleet_interfaces/contract.yaml"
    c.write_text(c.read_text().replace("/bridge/hello", "/bridge/hello2"))
    (root / "docs/설계/인터페이스_명세.md").write_text("# 명세\n바뀜\n")
    commit_all(root, "rename")
    code, out = run(root, "--base", "dev")
    assert code == 1 and "version이 올라가지 않았습니다(1.0 → 1.0)" in out


def test_complete_interface_change_passes(tmp_path):
    root = _diff_repo(tmp_path)
    (root / "interfaces/fleet_interfaces/msg/RobotState.msg").write_text("int32 a\nint32 b\n")
    c = root / "interfaces/fleet_interfaces/contract.yaml"
    c.write_text(c.read_text().replace("version: 1.0", "version: 1.1\n# 1.1: RobotState.b"))
    (root / "docs/설계/인터페이스_명세.md").write_text("# 명세\nb 추가\n")
    commit_all(root, "full change")
    code, out = run(root, "--base", "dev")
    assert code == 0, out


def test_comment_only_contract_change_needs_no_version_or_spec(tmp_path):
    root = _diff_repo(tmp_path)
    c = root / "interfaces/fleet_interfaces/contract.yaml"
    c.write_text("# 설명 고침\n" + c.read_text())
    commit_all(root, "comment")
    code, out = run(root, "--base", "dev")
    assert code == 0, out


def test_unrelated_change_skips_diff_check(tmp_path):
    root = _diff_repo(tmp_path)
    (root / "README.md").write_text("x\n")
    commit_all(root, "docs")
    code, _ = run(root, "--base", "dev")
    assert code == 0


def test_wrapper_only_counts_own_calls_and_finds_key_position(tmp_path):
    node = NODE_OK + (
        "\nimport re, os\n"
        "def sub(msg_type, key, cb):\n"
        "    return contract.name(key)\n"
        "def g(n):\n"
        "    re.sub('x', 'y', 'z')\n"            # 남의 sub: 키로 보지 않음
        "    os.environ.get('HOME')\n"
        "    contract_path.name('abc')\n"        # contract 객체가 아님
        "    sub(T, 'robot_state', None)\n")     # 둘째 인자가 키
    code, out = run(make_repo(tmp_path, node=node))
    assert code == 0, out
    node_bad = node.replace("sub(T, 'robot_state', None)", "sub(T, 'robot_sta', None)")
    code, out = run(make_repo(tmp_path / "b", node=node_bad))
    assert code == 1 and "robot_sta" in out


def test_non_interface_file_in_msg_folder_is_ignored(tmp_path):
    root = _diff_repo(tmp_path)
    (root / "interfaces/fleet_interfaces/msg/README.md").write_text("x\n")
    commit_all(root, "readme")
    code, out = run(root, "--base", "dev")
    assert code == 0, out


def _bump(tmp_path, old, new):
    root = make_repo(tmp_path, contract=CONTRACT.replace("version: 1.0", f"version: {old}"))
    git(root, "init", "-q", "-b", "dev")
    commit_all(root, "base")
    c = root / "interfaces/fleet_interfaces/contract.yaml"
    c.write_text(c.read_text().replace(f"version: {old}", f"version: {new}")
                 .replace("/bridge/hello", "/bridge/hello2"))
    (root / "docs/설계/인터페이스_명세.md").write_text("# 명세\n바뀜\n")
    commit_all(root, "bump")
    return run(root, "--base", "dev~1")


def test_version_is_compared_as_text_not_float(tmp_path):
    code, out = _bump(tmp_path, "1.9", "1.10")
    assert code == 0, out


def test_lowered_version_is_serious(tmp_path):
    code, out = _bump(tmp_path, "1.6", "1.5")
    assert code == 1 and "1.6 → 1.5" in out


def test_pr_is_judged_on_the_merge_result_not_the_branch_head(tmp_path):
    """dev와 PR이 따로 1.0 → 1.1로 올리면, 브랜치 끝만 보면 통과지만 병합 결과는 버전이 그대로다."""
    root = _diff_repo(tmp_path)  # work 브랜치
    c = root / "interfaces/fleet_interfaces/contract.yaml"
    spec = root / "docs/설계/인터페이스_명세.md"
    c.write_text(c.read_text().replace("version: 1.0", "version: 1.1")
                 .replace("/bridge/hello", "/bridge/hello_pr"))
    spec.write_text("# 명세\nPR 변경\n")
    commit_all(root, "pr change")
    git(root, "switch", "-q", "dev")
    c.write_text(c.read_text().replace("version: 1.0", "version: 1.1")
                 .replace("RobotState, qos: STATE}", "RobotState, qos: STATE}\n  - {key: extra, name: /extra, type: fleet_interfaces/msg/RobotState, qos: STATE}"))
    spec.write_text("# 명세\ndev 변경\n")
    commit_all(root, "dev change")
    code, _ = run(root, "--base", "dev", "--head", "work")  # 예전 방식: 브랜치 끝 비교
    assert code == 0
    # GitHub가 PR마다 만드는 병합 커밋(첫 부모 = 기준 브랜치 끝)을 흉내 낸다
    git(root, "switch", "-q", "--detach", "dev")
    git(root, "-c", "user.name=t", "-c", "user.email=t@t", "merge", "-q", "--no-ff", "-X", "theirs",
        "-m", "merge", "work")
    code, out = run(root, "--base", "HEAD^1", "--head", "HEAD")
    assert code == 1 and "1.1 → 1.1" in out


def test_missing_contract_is_serious(tmp_path):
    root = make_repo(tmp_path)
    (root / "interfaces/fleet_interfaces/contract.yaml").unlink()
    code, out = run(root)
    assert code == 1 and "[심각] C2" in out
