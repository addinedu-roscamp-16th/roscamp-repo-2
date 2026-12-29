# CI 안내

- 버전 v1.3 (2026-12-23). PR을 처음 여는 팀원도 읽을 수 있게 썼습니다.
- CI 담당: (팀이 정해 이름을 적습니다). 이 문서에서 "CI 담당"은 이 사람을 말합니다.
- 설정 파일
  - `.github/workflows/ci.yml`: CI 본체
  - `ruff.toml`: 린트 규칙
  - `requirements-dev.txt`: 검사 도구 버전
  - `.gitleaks.toml`: 비밀 검사 규칙
  - `.gitleaksignore`: 비밀 검사의 오탐 예외(한 줄에 한 건. 5장 "지금 걸어 둔 예외")
  - `tools/ci/run_ros_local.sh`: ROS 빌드 · 시험을 내 PC에서(CI의 `ros`와 같은 대상)
  - `.github/pull_request_template.md`: PR 본문의 확인 칸
  - `.github/dependabot.yml`: CI에 쓰는 GitHub Action의 새 버전 알림
  - `tools/git-hooks/pre-commit`: 내 PC에서 커밋 직전에 도는 비밀 검사
  - `tools/ci/check_contract.py`: contract 준수 검사(정적 검사)
  - `tools/lint_ros.sh`: ROS 공식 린트(내 PC에서 PR 전에)
- 함께 볼 문서: [브랜치 운영 안내](브랜치_운영_안내.md)(PR · 병합 절차), [개발 규칙](개발_규칙.md)(설치 · 실행)

## 꼭 할 일 세 가지

1. PR 화면의 검사 작업이 **모두 초록(✅) 또는 회색(건너뜀)일 때만** 병합합니다. 노란색(진행 중)이나 빨간색(❌)이면 병합하지 않습니다.
2. 빨간색이 뜨면 그 검사 작업의 **Details**를 눌러 원인을 봅니다(3장).
3. "ruff 정리 PR"이 병합된 날에는 내 브랜치에 `dev`를 합쳐(merge) 둡니다(4-1).

## 1. CI가 무엇인가요

CI(Continuous Integration, 지속적 통합)는 코드를 올릴 때마다 **GitHub가 대신 검사를 돌려 주는 것**입니다. 우리 저장소에서는 `dev`나 `main`으로 PR을 열거나 그 PR에 새로 푸시하면, GitHub Actions가 자동으로 아래를 확인합니다.

- 코드에 흔한 실수가 없는지 (린트, `ruff`)
- 비밀번호 · 키가 커밋에 섞이지 않았는지 (비밀 검사, `gitleaks`)
- 코드와 인터페이스 파일이 `contract.yaml`(ROS 통신 이름 · 타입 · QoS의 원본)과 맞는지 (contract 준수 검사)
- 시험(pytest, colcon test)이 통과하는지

목적은 병합 **전에** 문제를 잡는 것입니다. 내 PC에서는 되는데 다른 사람 PC에서 깨지는 일, 모르고 남의 기능을 망가뜨리는 일이 여기에 들어갑니다.

## 2. PR 하나가 CI를 지나가는 순서

1. 작업 브랜치를 푸시하고 `dev`로 PR을 엽니다(지금 하던 그대로).
2. 몇 초 뒤 PR 화면 아래 병합 상자에 검사 작업 목록이 생기고, 노란 점(진행 중)이 돕니다. 위쪽 **Checks** 탭에서도 같은 내용을 볼 수 있습니다.
3. 검사 작업마다 결과가 나옵니다.
   - ✅ 초록: 통과
   - ❌ 빨강: 실패. 고쳐야 합니다
   - 회색(건너뜀, Skipped): 이번 PR과 관계없어 돌리지 않은 검사 작업. **정상이고, 통과로 칩니다**
4. 실패하면 고쳐서 같은 브랜치에 다시 푸시합니다. 앞의 실행은 저절로 취소되고, 새 실행이 처음부터 돕니다.
5. 모두 초록 또는 회색이 되면 지금처럼 본인이 **Squash and merge** 합니다.
6. `dev`에 병합되면 같은 검사가 `dev`에서 한 번 더 돕니다. 여기서 ❌가 나면 병합한 사람이 바로 고치거나 되돌립니다(**Revert**).

검사 결과는 PR 화면과 저장소 위쪽 **Actions** 탭에 남습니다. 로그는 90일 동안 보관합니다.

## 3. 결과 읽기와 실패했을 때

### 성공하면 이렇게 보입니다

PR 화면 맨 아래(Conversation 탭)의 검사 상자입니다.

![CI 성공 화면: All checks have passed, 1 skipped, 3 successful](images/ci_success.png)

- **All checks have passed**: 실패(❌)가 하나도 없다는 뜻입니다. 이 상태에서 병합합니다.
- **3 successful checks**: `changes` · `lint` · `pytest`가 초록(✅)입니다.
- **1 skipped check**: `ros`가 회색(건너뜀)입니다. `ci-ros` 라벨을 붙이지 않았으면 이렇게 나오는 것이 정상입니다(5장).
- **No conflicts with base branch**: `dev`와 충돌이 없다는 뜻입니다. 충돌이 있으면 먼저 풀어야 병합할 수 있습니다.

### 로그 찾는 법

1. PR 화면 아래 빨간 ❌ 검사 작업 오른쪽의 **Details**를 누릅니다.
2. 가운데에 단계(step) 목록이 보입니다. 빨간 X가 붙은 단계를 눌러 펼칩니다.
3. 맨 아래부터 위로 읽으며 `FAILED`, `Error`, `error:`가 들어간 줄을 찾습니다. 원인은 대부분 그 근처 몇 줄에 있습니다.
4. ruff 결과는 PR의 **Files changed** 탭에서 해당 줄 옆에도 표시됩니다. 다만 처음 몇 건(단계마다 10건 정도)만 줄 옆에 보이고, 전체는 로그에서 봅니다.

### 증상별 할 일

| 어디서 | 보이는 것 | 할 일 |
|---|---|---|
| `lint` › ruff check | `F841`, `I001` 같은 규칙 번호와 파일:줄 | 내 PC에서 가상환경을 켜고 `ruff check --fix <파일>`을 먼저 돌립니다. 남은 것은 규칙 번호를 [ruff 규칙 목록](https://docs.astral.sh/ruff/rules/)에서 찾아 고칩니다 |
| `lint` › gitleaks | `leaks found`와 규칙 이름(값은 `REDACTED`로 가려짐) | 진짜 비밀번호: 고치지 말고 팀 채널에 바로 알립니다.<br>가짜 비밀번호: 한 글자(`x` 또는 `p`)로 바꿉니다.<br>비밀이 아닌 값(예: 시험용 UUID 키)이 걸림: 아직 커밋 전이면 그 줄 끝에 `# gitleaks:allow`를 붙입니다. 이미 커밋됐으면 로그의 `Fingerprint:` 값(커밋:파일:규칙:줄)을 저장소 맨 위 `.gitleaksignore`에 한 줄로 더하고, 바로 위 줄에 까닭을 적습니다. 리뷰어가 진짜 비밀이 아닌지 확인합니다 |
| `lint` › contract 준수 검사 | `[심각] C1`, `[심각] C2`, `[심각] C3`와 파일:줄 | **C1** 코드가 찾는 키가 `contract.yaml`에 없음 → 키 이름 오타인지, contract에 새 항목을 더해야 하는지 봅니다.<br>**C2** `contract.yaml` 자체가 틀림(키 중복, 없는 QoS 프로필 · 타입, QoS 값 오류: `reliability` · `durability`에 쓸 수 없는 값, `depth`가 1보다 작음) → 표시된 키나 프로필을 `contract.yaml`에서 고칩니다.<br>**C3** 인터페이스를 바꿨는데 명세 · contract 버전이 그대로 → `docs/설계/인터페이스_명세.md`와 contract의 `version` · 변경 이력을 같이 고칩니다(IR-90, `docs/설계/통신_규칙.md`의 규칙).<br>`[주의] W0`(파이썬 문법 오류라 그 파일을 읽지 못함), `[주의] W1`(7장)은 실패가 아닙니다 |
| `pytest` | 단계 이름(예: "fleet_core")과 `FAILED test_…::…` | 그 묶음만 내 PC에서 다시 돌려 봅니다(4-2의 명령). 내가 건드리지 않은 시험이 실패하면 `dev`에서도 실패하는지 먼저 확인하고 팀 채널에 알립니다 |
| `pytest` › DB를 쓰는 단계 | `IFP_PG_DSN이 없습니다` | CI 설정 문제입니다. CI 담당에게 알립니다 |
| `ros` › 시험 결과 판정 | `Summary: N tests, M errors, K failures` | 같은 단계 위쪽에 실패한 시험 이름이 있습니다. 전체 로그는 실행 화면 왼쪽 **Summary** → 아래 **Artifacts**의 `colcon-logs`에 있습니다(실패했을 때만 올라가고 7일 뒤 지워짐).<br>⚠ **코드에 오류가 없어도 실패할 수 있습니다.** 실패 메시지가 시간 · 속도 비교(예: `assert 9.63 == 8.25 ± 0.8`, `too late`, `no result`)이면 GitHub 서버가 느려서일 가능성이 큽니다. 7장 "`ros`가 실패했어요"대로 판단합니다 |
| 어디든 | `The job was canceled` | 같은 PR에 새로 푸시해서 앞 실행이 취소된 것입니다. 새 실행 결과를 보면 됩니다 |
| 어디든 | 네트워크 · 내려받기 오류 | GitHub 쪽 일시 문제일 수 있습니다. 화면 오른쪽 위 **Re-run jobs** → **Re-run failed jobs**를 누릅니다 |

- 지금은 ruff가 실패해도 `lint` 검사 작업은 초록으로 끝납니다. 결과는 보여 주지만 ❌로 만들지 않는 "표시만" 상태입니다(6장).
- 진짜 비밀번호가 커밋에 들어갔다면 이력에서 지우고 비밀번호를 바꿔야 해서 혼자 처리하기 어렵습니다. 그래서 바로 알립니다.

## 4. 팀원이 할 일과 준비

꼭 할 일은 4-1 하나입니다. 4-2 ~ 4-5는 선택입니다(ROS 코드를 고쳤다면 4-3은 권장). 하지 않아도 CI가 최종 판정을 하므로 병합에는 문제가 없습니다. 다만 해 두면 푸시하기 전에 같은 결과를 미리 볼 수 있습니다. 4-6은 해당하는 분만 읽습니다.

### 4-1. (필수) ruff 정리 PR이 병합된 날, 내 브랜치에 `dev` 합치기

ruff 정리 PR은 파일 60개(2026-12-09 기준)의 import 순서와 몇몇 줄을 고칩니다. 같은 파일을 고치고 있던 브랜치는 충돌이 날 수 있습니다.

- 정리 PR은 4차 연동 시험(2026-12-12 오후 예정)이 끝난 뒤 병합합니다.
- 병합 30분 전에 CI 담당이 팀 채널에 알립니다.
- 병합 뒤 30분 동안 CI 담당이 팀 채널에서 충돌 해결을 돕습니다.

```bash
git switch <내 브랜치>
git fetch origin
git merge origin/dev
```

충돌이 나면:
- **import 줄끼리 충돌**이면 충돌 표시(`<<<<<<<`, `=======`, `>>>>>>>`)를 지우고 **두 쪽의 import 줄을 모두 남깁니다.** 그다음 ruff로 다시 정리합니다. 한쪽만 고르면 상대가 새로 넣은 import가 사라질 수 있습니다.
  ```bash
  ruff check --fix <충돌 난 파일>          # 가상환경을 켠 터미널에서(4-2). 겹친 줄 지우기 · 순서 맞추기
  git add <충돌 난 파일>
  git commit --no-edit                               # 병합 메시지를 그대로 씀(편집기가 열리지 않음)
  git push
  ```
- **코드 줄 충돌**이면 평소처럼 두 쪽을 보고 고칩니다. 어렵다면 `git merge --abort`로 병합 전으로 돌아간 뒤 도움을 요청합니다.

### 4-2. (선택) 내 PC에서 CI와 같은 검사 돌리기

내가 쓰는 파이썬 가상환경에 CI와 같은 버전의 도구를 설치합니다. **가상환경의 이름과 위치는 사람마다 다를 수 있습니다.** [개발 규칙](개발_규칙.md)의 예는 `~/venv/iponic`이고, 아래 `<내 가상환경 폴더>`에는 각자 만든 폴더를 넣습니다. 가상환경을 켠 터미널에서는 `python`, `ruff`를 경로 없이 그대로 씁니다. 켜졌는지는 `which python`이 내 가상환경 폴더 안을 가리키는지로 확인합니다. Ubuntu 24.04에서 가상환경을 켜지 않고 `pip install`을 하면 "externally-managed-environment" 오류가 납니다. 아래 `$IPONIC_REPO`는 저장소 폴더입니다([개발 규칙](개발_규칙.md)에서 정함).

```bash
cd "$IPONIC_REPO"
source <내 가상환경 폴더>/bin/activate                # 예: source ~/venv/iponic/bin/activate
python -m pip install -r requirements-dev.txt  # ruff · pytest · numpy · PyYAML (CI와 같은 버전)
```

검사 명령(가상환경을 켠 터미널, 저장소 폴더에서):

```bash
ruff check .                                                     # 린트
python -m pytest tests/service_bridge/unit -q                    # 서비스 브리지 단위(DB 없음)
PYTHONPATH=pode/pode_fsm python -m pytest pode/pode_fsm/test -q  # pode_fsm 순수 시험
PYTHONPATH=pc/estop python -m pytest pc/estop/test -q          # estop 순수 시험
PYTHONPATH=tools/run python -m pytest tools/run/test -q        # 주행 관제 실행 창 판단
PYTHONPATH=tools/ops:tools/run python -m pytest tools/ops/test -q  # 운영 화면 판단
PYTHONPATH=pc/fleet_core python -m pytest pc/fleet_core/test -q  # fleet_core (2분 남짓)
git fetch origin                                                 # 비교 기준(origin/dev)을 최신으로
python tools/ci/check_contract.py --base origin/dev              # contract 준수 (1~2초)
python -m pytest tools/ci -q                                     # CI 도구 시험
```

`check_contract.py --base`의 C3(명세 · 버전 확인)는 **커밋한 것만** 비교합니다. 커밋하기 전 변경은 커밋한 뒤 다시 돌립니다.

DB를 쓰는 시험(`pc/service_bridge/test`, `design/db/tests`)은 이렇게 다릅니다.
- 내 PC에서는 [개발 규칙](개발_규칙.md)대로 내 PC의 DB와 `IFP_PG_DSN=service=ifp_test_admin`을 씁니다.
- CI의 DB는 매번 새로 만들고 버리는 시험 전용이라 비밀번호가 `p`입니다.
- **CI의 주소(`postgresql://postgres:p@…`)를 내 PC에서 따라 쓰지 않습니다.**

### 4-3. (권장, ROS 코드를 고쳤을 때) PR 전에 ROS 빌드 · 시험과 공식 린트를 내 PC에서 돌리기

**ROS 빌드 · 시험.** ROS 2 Jazzy가 깔린 PC에서 돌립니다. 파이썬 가상환경을 켠 터미널에서 돌리면 그 가상환경의 패키지(`psycopg` 등)로 시험합니다.

```bash
cd "$IPONIC_REPO"
source <내 가상환경 폴더>/bin/activate                # 예: source ~/venv/iponic/bin/activate
bash tools/ci/run_ros_local.sh --build-only            # 빌드만 (처음 몇 분, 두 번째부터 빠름)
bash tools/ci/run_ros_local.sh fleet_manager central   # 내가 고친 패키지만 빌드 · 시험
bash tools/ci/run_ros_local.sh                         # CI의 `ros`와 같은 패키지 전부 (20~35분)
```

- 마지막 줄이 `run_ros_local: 통과 — 시험 N개`이면 됩니다. **colcon test가 정상으로 끝나고, 이번에 돌린 시험 결과가 1개 이상이고, 실패가 0일 때만** 통과입니다. 지난 실행의 결과는 시험 전에 지우므로 섞이지 않습니다.
- 실패는 까닭을 나눠 보여 줍니다: `colcon test가 비정상으로 끝났습니다`(시험을 시작하지 못함), `시험 결과가 하나도 없습니다`, `실패한 시험이 있습니다`(위쪽에 시험 이름). 셋 다 로그 위치를 함께 알려 줍니다.
- 시험이 없는 패키지(예: 지금의 `arm_control`)와 건너뛴 `service_bridge` 시험은 통과 줄 끝 괄호에 따로 적힙니다.
- 빌드 결과는 저장소 밖 `~/.cache/iponic_ci/<저장소 폴더 이름>-<번호>`에 둡니다. 저장소 사본(worktree · clone)마다 따로 두어, 다른 사본의 파일로 시험하는 일이 없습니다. 내 작업 공간(`$IPONIC_WS`)의 `build` · `install`은 건드리지 않습니다.
- 시험 환경은 CI와 같습니다: 도메인 42, 이 PC 안에서만 찾기(`LOCALHOST`), 디스커버리 서버 끔. 터미널에서 물려받은 디스커버리 · Fast DDS 설정(`ROS_DISCOVERY_SERVER`, `FASTDDS_ENVIRONMENT_FILE` 등)은 시작할 때 지우고 무엇을 지웠는지 알려 줍니다. 그래서 실물 로봇이나 다른 팀원의 PC와 섞이지 않습니다. 실물 로봇을 돌리는 중이면 끝난 뒤에 돌립니다(노드 시험이 컴퓨터를 많이 씁니다).
- `service_bridge` 시험은 DB가 필요하고, 시험이 그 DB 서버에서 시험용 DB(`sb_tmpl` 등)를 **지우고 다시 만듭니다.** 그래서 **이 PC 안의 DB(localhost · 소켓)일 때만** 시험합니다. [개발 규칙](개발_규칙.md)대로 DB를 준비했으면(`~/.pg_service.conf`의 `ifp_test_admin`) 그것을 씁니다. DB가 없거나 `IFP_PG_DSN`이 다른 PC의 DB를 가리키면 `service_bridge` 시험만 건너뛰고 까닭을 알려 줍니다. 접속 정보(비밀번호 등)는 화면에 찍지 않습니다.
- CI와 다른 점: 패키지 설치(rosdep · pip)는 하지 않고 내 PC에 깔린 것으로 돕니다. 모자란 것이 있으면 맨 앞 점검에서 알려 줍니다. PC마다 설치 상태가 달라 결과가 CI와 다를 수 있으니, 꼭 확인하고 싶으면 PR에 `ci-ros` 라벨을 붙여 CI에서도 돌립니다(5장).

**ROS 공식 린트.** `package.xml`, `CMakeLists.txt`, C++ 코드를 고쳤다면 PR을 열기 전에 ROS 공식 린트(ament_lint)를 돌립니다. CI는 이 검사를 하지 않습니다(6장).

```bash
cd "$IPONIC_REPO"
bash tools/lint_ros.sh          # package.xml · CMakeLists.txt 검사, C++ 지적 수 요약
bash tools/lint_ros.sh --cpp    # C++ 지적을 줄마다 보기
```

- `package.xml`(`ament_xmllint`)이나 `CMakeLists.txt`(`ament_lint_cmake`)에서 걸리면 "고칠 것이 있습니다"로 끝납니다. 고친 뒤 PR을 엽니다.
- `package.xml`은 인터넷에서 스키마(XSD)를 받아 검사합니다. 인터넷이 안 되면 "스키마(XSD)를 내려받지 못했습니다"가 나오고, 스키마 없이 XML 문법만 봅니다. 문법이 맞으면 통과로 두니, 인터넷이 될 때 한 번 더 돌립니다.
- C++ 결과(`ament_cpplint`, `ament_uncrustify`)는 이미 남아 있는 지적이 많아 개수만 보여 주고, 실패로 치지 않습니다. 내가 고친 파일의 지적은 같이 고치면 좋습니다.

### 4-4. (선택) gitleaks 설치와 커밋 전 검사 켜기

[개발 규칙](개발_규칙.md)의 "비밀번호가 커밋에 들어가지 않게 (gitleaks)"를 따릅니다. `apt install gitleaks`는 버전이 낮아(8.16) 우리 설정을 읽지 못합니다. 그래서 쓰지 않습니다.

### 4-5. (선택) 실패 알림 받기

GitHub 오른쪽 위 내 사진 → **Settings** → **Notifications** → **System** 칸의 **Actions**에서 "Only notify for failed workflows"를 켭니다. 그러면 내가 올린 코드의 CI가 실패했을 때만 알림이 옵니다.

### 4-6. (해당자) GitHub 웹에서 `dev`에 바로 올리던 분

웹의 **Add file → Upload files**나 연필(편집) 버튼으로 `dev`에 바로 커밋하면, PR 검사 없이 `dev`에 들어갑니다. 그 커밋이 `dev`를 깨뜨리면, 다음에 PR을 연 사람이 자기 실수로 오해합니다. 웹에서 고칠 때도 커밋 화면에서 **Create a new branch for this commit and start a pull request**를 골라 PR로 올립니다.

## 5. 우리 CI 한눈에

| 검사 작업(job) | 무엇을 | 언제 | 걸리는 시간(어림) |
|---|---|---|---|
| `lint` | ruff 린트(지금은 표시만), contract 준수 검사, gitleaks 비밀 검사(새 커밋만) | `dev` · `main`으로 여는 PR, `dev` 푸시 | 1~2분 |
| `pytest` | ROS 없이 도는 시험 9묶음: 서비스 브리지 단위(DB 없음), `pode_fsm` 순수 시험, `estop` 순수 시험, 주행 관제 실행 창 판단(`tools/run/test`), 운영 화면 판단(`tools/ops/test`), 주문 DB, 서비스 브리지(DB 사용, PostgreSQL 16), `fleet_core`(계약 시험 포함), CI 도구 시험(`tools/ci`) | 위와 같음 | 5~6분 |
| `changes` | ROS 쪽 파일(`arm/`, `pc/`, `pode/`, `sim/`, `interfaces/`, `design/db/`, `bringup/`, `config/`, `requirements-dev.txt`, `.github/workflows/`)이 바뀌었는지 판단. PR이 아니면(`dev` 푸시) 늘 "바뀜"으로 봄 | 위와 같음 | 수 초 |
| `ros` | ROS 2 Jazzy 컨테이너에서 rosdep → colcon build → colcon test(노드 시험, C++ gtest). 대상: `fleet_manager` `central` `service_bridge` `fake_robots` `pode_fsm` `pode_nav_config` `pode_follow_wall` `pode_timing_shim` `arm_control` `arm_vision` `estop` `iponic_bringup`(빌드는 이들이 쓰는 패키지까지). `tools/ci/run_ros_local.sh`도 같은 목록 | **지금은 필요할 때만**: PR에 `ci-ros` 라벨을 붙이면 돎. 나중에 `CI_ROS_ENABLED`를 켜면 ROS 쪽이 바뀐 PR과 모든 `dev` 푸시에서 돎(6장) | 25~35분 |

`lint`, `pytest`, `changes`는 동시에 돌고, `ros`는 `changes`가 끝나기를 기다렸다가 돕니다.

### 검사별 역할과 특징

검사는 크게 두 가지입니다. **정적 검사**는 코드를 실행하지 않고 읽기만 해서 빠르고, **실행 검사**는 코드를 실제로 돌려 보므로 느리지만 동작까지 확인합니다.

| 검사 | 검사 작업 | 종류 | 역할(무엇을 지키나) | 특징 |
|---|---|---|---|---|
| ruff | `lint` | 정적 | 파이썬의 흔한 실수: 안 쓰는 변수 · import, import 순서, 실수하기 쉬운 문법 | 몇 초면 끝나고 ROS가 필요 없음. 잘못 걸리는 일(오탐)이 거의 없고 대부분 `ruff check --fix`로 자동 수정됨. 지금은 표시만 |
| gitleaks | `lint` | 정적 | 비밀번호 · 키 · 토큰이 커밋에 들어가는 것 | 이번 PR의 새 커밋만 봄. 찾은 값은 가려서(`REDACTED`) 보여 줌. 걸리면 이력에 남은 것이라 혼자 해결하기 어려움(3장) |
| ROS 없는 시험 | `pytest` | 실행 | 관제 로직(`fleet_core`), 주문 DB, 서비스 브리지, `pode_fsm`의 계산, 주행 관제 실행 창의 판단이 맞는지. contract.yaml 형식 시험(`test_contract.py`)도 여기 | 5~6분. DB 시험은 CI가 만든 일회용 PostgreSQL을 씀. rclpy가 필요한 시험은 여기서 빼고 `ros`에서 돌림 |
| contract 준수 | `lint` | 정적 | 코드 · 인터페이스 파일이 `contract.yaml`과 맞는지. 코드가 찾는 키가 contract에 있는지(C1), contract 자체가 맞는지(C2, QoS 값 포함), 인터페이스를 바꾼 PR에 명세 · 버전이 같이 바뀌었는지(C3, IR-90. PR과 `dev` 푸시에서만, 수동 실행은 C1 · C2만. PR에서는 GitHub가 만든 **병합 결과**를 `dev` 끝과 비교) | 1~2초, ROS 필요 없음. 걸린 것을 심각(실패) · 주의(보여 주기만) · 참고(W2, 코드에서 찾지 못한 키)로 나누고, 걸린 것이 없으면 "준수". **심각만 실패**이고, 토픽 · 서비스 · 액션 이름을 키 없이 문자열로 직접 쓴 곳(W1)은 주의로 보여 주기만 함. `arm` · `pc` · `pode` · `sim` 아래 파이썬 코드만 보고, `pode/podeamr`(Nav2 · 하드웨어 표준 토픽)와 `test` · `tests` 폴더는 보지 않음 |
| 바뀐 파일 판단 | `changes` | — | 검사가 아니라 `ros`를 돌릴지 정하는 판단 | 수 초. 거의 실패하지 않음 |
| ROS 빌드 · 노드 시험 | `ros` | 실행 | 패키지가 빌드되는지, 노드끼리 실제로 주고받는지(토픽 · 서비스 · 액션), C++ 시험(gtest) | 가장 느림(25~35분). 노드를 실제로 띄우고 시간(초)을 재는 시험이 많아, **코드에 오류가 없어도 GitHub 서버에서는 실패할 수 있음**(7장) → 내 PC 결과와 견줘 판단. 같은 시험을 PR 전에 내 PC에서 먼저 돌림(4-3). CI에서는 `ci-ros` 라벨을 붙일 때만 |
| ROS 공식 린트 | 내 PC (`tools/lint_ros.sh`) | 정적 | `package.xml` 형식, `CMakeLists.txt`, C++ 코드 모양 | ROS가 깔린 PC에서만 돎. CI는 하지 않고 PR 전에 각자 돌림(4-3) |
| 커밋 전 비밀 검사 | 내 PC (`tools/git-hooks/pre-commit`) | 정적 | gitleaks와 같음. 커밋하기 **전에** 막음 | 선택(4-4). 켜 둔 사람에게만 동작 |

⚠ `ros`는 **코드에 오류가 없어도 GitHub 서버에서 실패할 수 있습니다**(시간을 재는 노드 시험. 판단 방법은 7장).

**`ros`를 돌리는 법:** ROS 코드를 고쳤다면 **먼저 내 PC에서** `bash tools/ci/run_ros_local.sh`로 돌립니다(4-3). CI에서도 확인하고 싶으면 PR 화면 오른쪽 **Labels** → `ci-ros`를 고릅니다. 라벨을 붙이는 순간 CI가 다시 돌고, 이번에는 `ros`까지 돕니다. 같은 PR에 다시 푸시해도 라벨이 붙어 있는 동안은 `ros`가 계속 돕니다. 필요 없으면 라벨을 뗍니다.
- `ci-ros` 라벨은 처음 한 번 만들어 둡니다. **Issues** 탭 → **Labels** → **New label** → 이름 `ci-ros`.
- Actions 탭의 **Run workflow** 버튼으로도 돌릴 수 있습니다. 다만 이 버튼은 `ci.yml`이 기본 브랜치(`main`)에 들어간 뒤에만 보입니다(6장).

### 지금 걸어 둔 예외 (오탐 · 알려진 실패)

검사가 문제없는 것을 잘못 잡는 것(오탐)이나, 고치기 전까지 알고 두는 실패를 모아 둔 표입니다. 2026-12-09 기준입니다. 예외는 **좁게**(한 줄 · 한 건) 걸고, 걸 때는 **까닭을 그 자리에 적고 이 표에도 한 줄 더합니다.** 리뷰어는 예외를 더한 PR에서 진짜 문제를 덮지 않는지 확인합니다. 고쳐서 필요 없어진 예외는 지우고 이 표에서도 뺍니다.

| 검사 | 예외 | 무엇을 | 어디에 적혀 있나 | 까닭 |
|---|---|---|---|---|
| gitleaks | 시험용 한 글자 비밀번호 | DSN 안의 비밀번호가 `x` 또는 `p` 한 글자이면 걸지 않음(예: CI DB `postgres:p@`) | `.gitleaks.toml`의 `[[rules.allowlists]]` | 시험 DB용 가짜 값. 두 글자 이상은 계속 잡음 |
| gitleaks | 이미 커밋된 비밀 아닌 값 1건 | `9d43604` `pc/service_bridge/test/test_stock.py:386`의 `KEY = "6f1c…"`(시험용 멱등 키, UUID)가 `generic-api-key`로 걸림 | `.gitleaksignore`(지문 한 줄) | 비밀값이 아님. 그 한 건만 예외, 같은 파일의 다른 줄 · 새 값은 계속 검사 |
| gitleaks | 지난 문서의 예시 접속 주소 | `docs/superpowers/` · `docs/설계/`의 옛 기록에 예시 DSN(`postgres:ifp_test@` 등)이 남아 있음 | 예외 없음 | CI는 새 커밋만 보므로 걸리지 않음. 이 파일을 다시 고쳐 커밋하면 걸리니, 그때 값을 한 글자로 바꿈 |
| ruff | 줄 길이 | `E501`(줄이 김)은 검사하지 않음 | `ruff.toml`의 `ignore` | 600건이 넘어 나중에 `ruff format`과 함께 정리(6장) |
| ruff | 검사하지 않는 폴더 | `design/`, `build/`, `install/`, `log/`, `.claude/` | `ruff.toml`의 `extend-exclude` | 화면 · 다이어그램 도구와 빌드 산출물 |
| ruff | 줄 하나만 예외 | 그 줄 끝 `# noqa: 규칙번호`(예: import 전에 경로를 바꿔야 하는 시험의 `E402`, `aruco` 표기의 `E741`) | 코드의 그 줄 | 이유를 주석으로 남김. 파일 · 폴더 전체를 끄지 않음(7장) |
| `ros` | 알려진 실패 1건 | `fake_robots`의 `test_ros_workcell.py::test_an_arm_error_shows_only_after_the_result_went_out` | 예외 없음(표시만) | 2026-12-09 기준 `dev`에서도 실패. 고칠 때까지 이 시험의 실패는 내 PR과 관계없음 |
| `ros` | 시간 민감 시험 | GitHub 서버에서 시간 · 속도를 재는 노드 시험이 코드와 상관없이 실패할 수 있음(2026-12-09 시험에서 17건) | 예외 없음(판단 절차) | 7장 "`ros`가 실패했어요"대로 내 PC 결과와 견줘 판단 |
| contract 준수 | 검사하지 않는 곳 | `pode/podeamr`(Nav2 · 센서 · 하드웨어 표준 토픽), `test` · `tests` 폴더 | `tools/ci/check_contract.py`의 `SKIP_PACKAGES` · `SKIP_PARTS` | contract 대상이 아님 / 시험은 일부러 틀린 키를 씀 |
| contract 준수 | ROS 표준 이름 | `/tf`, `/tf_static`, `/cmd_vel`, `/odom`, `/scan`, `/map`, `/clock`, `/parameter_events`, `/rosout`은 W1에서 뺌 | `check_contract.py`의 `STANDARD_NAMES` | contract 밖에서 정해진 이름 |
| contract 준수 | 남아 있는 주의(W1) 6건 | `pode_scan_filter`(`map_fine`, `scan_filtered`), `pode_peer_obstacles`(`peer_obstacles`, `peer_lane`, `peer_sweep`), `pode_avoidance`(`vision_obstacles`) | 예외 없음(주의로만 표시) | 로봇 안에서만 쓰는 토픽. 실패로 치지 않음 |
| ROS 공식 린트 | 인터넷이 안 될 때 `package.xml` | 스키마(XSD)를 못 받으면 XML 문법만 보고 통과 | `tools/lint_ros.sh` | 파일 잘못과 인터넷 문제를 구분 |
| ROS 공식 린트 | C++ 지적 | `ament_cpplint` 27건, `ament_uncrustify` 5파일은 개수만 보여 주고 실패로 치지 않음 | `tools/lint_ros.sh` | 이미 남아 있는 지적. 고친 파일부터 줄여 감 |

예외를 더하는 방법은 검사마다 다릅니다: gitleaks는 3장 "증상별 할 일", ruff는 7장, `ros`는 7장을 따릅니다.

## 6. 이렇게 정한 이유

아래 결정은 AI 에이전트(Claude) 5명이 역할을 나눠 초안을 검토한 의견을 모아, 팀이 확정한 것입니다.

| 에이전트(토의자) | 맡은 관점 | 주로 본 것 |
|---|---|---|
| 토의자 1 | ROS · Git 경험이 적은 개발 초보 팀원 | 문서가 이해되는지, 어디서 막히는지, 사전 준비 |
| 토의자 2 | ROS 2 Jazzy 빌드 · 시험 담당 | `ros` 작업, rosdep 범위, 노드 시험 간섭, 캐시 |
| 토의자 3 | 파이썬 코드 품질 · pytest · DB 시험 담당 | ruff 수정 방침, `pytest` 작업, 도구 버전 |
| 토의자 4 | 보안 · 저장소 운영 | gitleaks, 권한, Action 고정, 저장소 주인 요청 |
| 토의자 5 | 팀 운영 · 일정 | 스프린트 중 도입, 진행 중 브랜치 충돌, 도입 순서 |

이 문서는 검사자 2명(문장 표현, 용어 · 사실 확인)이 따로 검토했습니다.

### 구성

| 정한 것 | 다른 선택지 | 고른 까닭 |
|---|---|---|
| 빠른 검사(`lint` · `pytest`)와 느린 검사(`ros`)로 나눔 | 한 검사 작업에서 모두 | 빠른 검사(1~6분)는 모든 PR에 돌리고, 오래 걸리는 ROS 빌드 · 시험(25분 이상)은 필요할 때만 돌려 기다림을 줄입니다 |
| ROS 없는 시험을 따로 `pytest` 작업으로 | 모두 colcon test로 | `fleet_core` · 서비스 브리지 · 주문 DB 시험은 ROS 없이 돕니다. ROS 설치(수 분)를 기다리지 않고 바로 결과를 봅니다 |
| 시험 묶음을 따로따로 실행 | pytest 한 번에 모든 폴더 | 폴더마다 같은 이름의 시험 파일(`test_contract.py`)이 있어, 한 번에 넘기면 시험을 모으는 단계에서 깨집니다. 따로 돌리면 어느 묶음이 실패했는지도 바로 보입니다 |
| ROS 쪽이 바뀐 PR만 `ros` 실행 | 모든 PR에 실행 | 문서만 고친 PR이 30분을 기다릴 이유가 없습니다. 바뀐 파일은 따로 `changes` 작업에서 판단합니다. 그래서 `ros`는 건너뜀(회색, 통과로 침)으로 남고, 나중에 `ros`를 필수 검사로 정해도 문서 PR이 "대기 중"에 묶이지 않습니다 |
| `ros`는 처음에 `ci-ros` 라벨을 붙였을 때만 | 처음부터 PR마다 | 처음 쓰는 환경이라, 걸리는 시간과 자주 나는 실패를 먼저 살핍니다. 2026-12-09 시험에서는 GitHub 서버에서 시간을 재는 노드 시험 17건이 코드와 상관없이 실패했습니다(같은 코드가 내 PC에서는 통과). 이 시험들을 고치거나 따로 떼어 3번 연달아 통과하면 저장소 변수 `CI_ROS_ENABLED`를 켭니다. 변수는 파일을 고치지 않고 Settings에서 켜고 끌 수 있습니다 |
| ROS 빌드 · 시험은 PR 전에 내 PC에서 먼저(`tools/ci/run_ros_local.sh`) | CI에서만 | CI의 `ros`는 25~35분이 걸리고, 실패하면 고쳐 푸시한 뒤 또 기다려야 합니다. ROS 코드를 고친 사람의 PC에는 ROS가 이미 있고, 빌드 결과를 남겨 두어 두 번째부터 빠릅니다. 고친 패키지만 골라 돌릴 수도 있습니다. 다만 PC마다 설치 상태가 달라 결과가 다를 수 있어, 필요하면 `ci-ros` 라벨로 CI에서도 확인합니다 |
| 내 PC의 `service_bridge` 시험은 이 PC 안의 DB에서만 | `IFP_PG_DSN`이 가리키는 어디서든 | 시험 틀이 그 DB 서버에서 시험용 DB를 지우고 다시 만듭니다. 실수로 공유 · 운영 DB를 가리키면 남의 데이터를 지울 수 있어, 접속하기 전에 막습니다 |
| 팔(`arm/`) 패키지도 ROS 검사 범위에 넣음 | 빼 둠 | 지금은 빈 패키지라 시간이 거의 들지 않고, 코드가 들어오는 날부터 바로 빌드 · 시험 · 린트가 됩니다 |
| 내 PC 실행은 Docker 없이 설치된 ROS로 | CI와 같은 Docker 이미지 | 이미지 내려받기(약 1GB)와 Docker 준비 없이 바로 쓸 수 있습니다. 대신 CI와 같은 환경값(도메인 42 · `LOCALHOST`)을 스크립트가 맞춰 줍니다 |
| `ros` 시험을 차례로(sequential) | 패키지 동시 실행 | 여러 패키지의 시험이 같은 도메인 번호(예: 57)를 씁니다. 동시에 돌리면 서로 메시지가 섞입니다 |
| `ros`에 `ROS_DOMAIN_ID=42`, `LOCALHOST` 지정 | 지정하지 않음 | 노드 시험은 세 조건이 모두 맞을 때만 돕니다: 실물 망(도메인 6)이 아님, LOCALHOST로 묶임, 디스커버리 서버 없음. 조건이 맞지 않으면 실패 없이 조용히 건너뜁니다. 지정하지 않으면 초록인데 실제로는 시험을 안 한 상태가 됩니다 |
| 빌드 캐시는 ccache만 | colcon `build/` 폴더 통째 캐시 | `build/` 캐시는 지난 결과가 섞여 "CI에서만 되는" 일이 생기기 쉽습니다. ccache는 컴파일 결과만 다시 사용해서 안전합니다 |
| `dev` 푸시 실행은 취소하지 않음 | PR처럼 앞 실행 취소 | `dev`에 연달아 병합해도 병합마다 결과가 남아야, 어느 병합이 `dev`를 깨뜨렸는지 알 수 있습니다 |

### 린트(ruff)

| 정한 것 | 다른 선택지 | 고른 까닭 |
|---|---|---|
| 줄 길이(E501) 검사 끔 | 100자 유지 / 120자로 올림 | 100자로 두면 걸리는 줄이 600건 넘고, 120자로 올려도 126건이 남습니다. 줄 길이는 나중에 자동 서식 맞춤(`ruff format`)을 들일 때 한 번에 맞춥니다 |
| `ruff format --check`는 넣지 않음 | 지금 넣음 | 거의 모든 파일이 바뀌어 스프린트 중에는 충돌이 너무 큽니다. 스프린트가 끝난 뒤 한 번에 합니다 |
| `design/` 폴더 제외 | 포함 | 화면 · 다이어그램 도구라 제품 코드와 규칙이 다릅니다. 단 `design/db`의 **시험**은 `pytest` 작업에서 돌립니다 |
| ruff를 당분간 표시만(결과는 보여 주지만 ❌로 만들지 않음) | 처음부터 실패 처리 | 지금 90여 건이 남아 있어(2026-12-09 `dev` 기준 94건. `dev`가 바뀌면 달라짐), 처음부터 실패 처리하면 모든 PR이 ❌가 됩니다. 늘 ❌인 검사는 사람들이 무시하게 됩니다. 정리 PR에서 그때 남은 것을 모두 고치고, 같은 PR에서 실패 처리로 바꿉니다 |
| 정리 PR은 연동 시험 뒤 | CI와 같이 바로 | 정리가 파일 60개를 건드립니다. 병합이 몰리는 날(12-11)에 충돌이 크고, 시험 직전에 코드를 흔들게 됩니다 |
| CI 파일과 정리를 PR 두 개로 | 한 PR | CI 파일은 코드를 건드리지 않아 충돌 없이 바로 병합할 수 있습니다. 정리는 팀이 한꺼번에 `dev`를 합치는 날로 모읍니다 |
| 도구 버전을 `requirements-dev.txt`에 고정 | 고정하지 않음 / `pc/requirements.txt`에 넣음 | 버전이 다르면 "내 PC에선 되는데 CI만 실패"가 생깁니다. `pc/requirements.txt`는 관제 PC 실행용 목록이라 따로 둡니다 |

### 정적 검사 (contract 준수 · ROS 공식 린트)

| 정한 것 | 다른 선택지 | 고른 까닭 |
|---|---|---|
| CI는 통신 규칙(IR-nn) 전체 대신 **contract 준수**만 검사 | 통신 규칙 전체를 심각 · 주의로 나눠 판정 | 통신 규칙 중에는 설계 의도라 기계가 가리기 어려운 것이 많아 오탐이 납니다. contract 준수는 "원본 파일과 맞는가"라서 판정이 분명합니다. 코드가 이미 `contract.name("hello")`처럼 키로 이름을 찾는 구조라 기계로 확인하기 좋습니다 |
| C1 · C2 · C3(심각)은 처음부터 실패 처리 | ruff처럼 당분간 표시만 | 2026-12-09 기준 심각이 0건이라 바로 실패 처리해도 PR이 막히지 않습니다. 새로 틀린 것만 잡습니다 |
| PR의 C3는 GitHub가 만든 병합 결과로 판정 | PR 브랜치 끝과 비교 | `dev`와 PR이 따로 같은 버전 번호(예: 1.7 → 1.8)로 올리면, 브랜치 끝만 보면 둘 다 올린 것처럼 보이지만 합친 결과는 `dev`와 버전이 같습니다. 실제로 병합될 내용으로 판정해야 이 경우를 잡습니다 |
| 토픽 · 서비스 · 액션 이름을 키 없이 문자열로 직접 쓴 곳(W1)은 주의만 | 심각으로 실패 | 로봇 안에서만 쓰는 토픽(`scan_filtered` 등)처럼 contract 대상이 아닌 경우가 섞여 있습니다(2026-12-09 기준 6건) |
| `pode/podeamr`와 `test` · `tests` 폴더는 검사하지 않음. ROS 표준 이름(`/tf`, `/cmd_vel`, `/odom`, `/scan`, `/map`, `/clock` 등)은 W1에서 뺌 | 모두 검사 | `podeamr`는 Nav2 · 센서 · 하드웨어 표준 토픽을 쓰는 실물 패키지라 contract 대상이 아닙니다. 시험 코드는 일부러 틀린 키를 넣어 보기도 합니다. 표준 이름은 contract 밖에서 정해진 이름입니다 |
| 코드를 글자로 찾지 않고 `ast`(파이썬 문법 구조)로 읽음 | grep(글자 찾기) | `name = self.contract.name` 뒤 `name("zones")`처럼 별명으로 부르거나 `self._qos("zones")`처럼 감싼 함수로 불러도 키를 찾아냅니다. 주석 속 글자에는 속지 않습니다. 다만 키를 글자 그대로 넘길 때만 찾고, 변수나 f-string으로 만든 키는 못 찾아 W2(참고)로 보입니다 |
| ROS 공식 린트는 CI 대신 내 PC에서 PR 전에 | CI에서 실행 | ROS 설치가 필요해 CI에서는 `ros` 작업처럼 오래 걸립니다. 고친 사람이 PR 전에 돌리는 것이 빠릅니다 |
| 파이썬용 `ament_flake8` · `ament_pep257`은 쓰지 않음 | ruff와 같이 사용 | ruff와 하는 일이 겹치고 기본 규칙이 우리 설정과 달라 결과가 넘칩니다(2026-12-09 기준 `pc` · `pode` · `sim` 기준 flake8 3만 6천여 건, pep257 934건) |
| C++ 린트는 수만 보여 줌 | 걸리면 실패 | 지금 남은 지적(cpplint 27건, uncrustify 5파일)이 있어 실패로 하면 늘 실패합니다 |

### 보안 · 운영

| 정한 것 | 다른 선택지 | 고른 까닭 |
|---|---|---|
| 비밀값(Secrets) 0개, 시험 DB는 가짜 비밀번호 `p` | 저장소 Secrets 사용 | 시험 DB는 CI가 만들고 버리는 것이라 비밀이 필요 없습니다. 한 글자 비밀번호는 `.gitleaks.toml`에 예외로 등록돼 있어, CI 파일 자체가 비밀 검사에 걸리지 않습니다 |
| gitleaks는 이번 PR의 새 커밋만 | 전체 이력 | 지난 이력에 남은 예시 값을 어떻게 할지는 따로 정합니다([개발 규칙](개발_규칙.md)의 Q25-1). 전체를 검사하면 매번 같은 것이 걸려 새 문제를 가립니다 |
| gitleaks 실행 파일을 직접 받고 체크섬 확인 | `gitleaks-action` | 그 Action은 조직 저장소에서 유료 라이선스 키를 요구합니다. 체크섬으로 받은 파일이 바꿔치기되지 않았는지 확인합니다 |
| GitHub 공식 Action만, 커밋 SHA로 고정 | 외부 Action, 버전 이름(태그)으로 지정 | 조직이 외부 Action을 막았는지 우리 권한으로는 볼 수 없습니다. 태그는 나중에 다른 코드를 가리킬 수 있지만 SHA는 바뀌지 않습니다. 새 버전은 Dependabot이 한 달에 한 번 PR로 알려 줍니다(`main` 반영 뒤부터) |
| `pull_request`만 씀, 권한은 읽기만 | `pull_request_target` | `pull_request_target`은 외부(포크) 코드에 쓰기 권한이 넘어갈 수 있습니다. 우리 CI는 읽기만 하면 됩니다 |
| 병합 조건은 팀 약속과 PR 템플릿 확인 칸으로 지킴 | GitHub 필수 검사(ruleset) | 저장소 주인이 교육 기관 조직이라 팀원 권한으로는 ruleset을 설정할 수 없습니다. 몇 주 써 보고 거짓 경보가 거의 없으면 저장소 주인에게 설정을 요청합니다 |
| `ci.yml` · PR 템플릿 · Dependabot 설정은 `dev`에 먼저 넣음 | `main`에도 바로 넣음 | 팀 규칙상 `main`은 스프린트 끝에 `dev`에서만 병합합니다. PR 검사는 `dev`에 넣는 즉시 돕니다. 반면 **Run workflow** 버튼, PR 템플릿, Dependabot은 기본 브랜치(`main`)에 있는 파일만 읽어서, 스프린트 끝 `dev` → `main` 병합 뒤부터 동작합니다. 그 전까지 `ros`는 `ci-ros` 라벨로 돌립니다 |

## 7. 자주 묻는 질문

**Q. 회색(건너뜀)인데 괜찮나요?**
네. 이번 PR과 관계없어 돌리지 않은 검사 작업입니다. 예를 들어 지금은 `ci-ros` 라벨이 없으면 `ros`가 회색입니다.

**Q. 내 PC에서는 통과하는데 CI만 실패해요.**
흔한 원인은 세 가지입니다.
1. 도구 버전이 다름 → `requirements-dev.txt`로 다시 설치합니다.
2. 내 PC에만 있는 파일 · 패키지(커밋 안 한 파일, 따로 깐 패키지) → 빠진 파일은 커밋하고, 필요한 패키지는 `requirements-dev.txt`나 `pc/requirements.txt`에 넣습니다.
3. `dev`의 최신 변경과 합치면 깨짐(CI는 `dev`와 합친 상태로 검사) → 내 브랜치에 `dev`를 합쳐 다시 돌려 봅니다.

**Q. `ci-ros`를 붙였더니 `ros`가 실패했어요. 내 코드 문제인가요?**
꼭 그렇지는 않습니다. `ros`의 노드 시험은 노드를 실제로 띄우고 "몇 초 안에 도착하는지", "속도가 맞는지"처럼 **실제 시간을 잽니다.** GitHub 서버는 내 PC보다 느리고 다른 작업과 나눠 쓰므로, 코드에 오류가 없어도 시간 조건을 넘겨 실패할 수 있습니다. 실제로 2026-12-09 시험(PR #48)에서 2,849개 중 18개가 GitHub에서 실패했지만, 같은 코드를 내 PC에서 돌리면 1개만 실패했습니다(그 1개도 `dev`에서 이미 실패하던 시험).

이렇게 판단합니다.
1. 실패한 시험의 메시지를 봅니다(3장). 시간 · 속도 비교(`assert 9.63 == 8.25 ± 0.8`, `assert 2.94 <= 2.2`, `too late`, `no result`)이면 시간 때문일 가능성이 큽니다. 값이 틀렸다는 메시지(`KeyError`, 잘못된 상태 이름 등)이면 코드 문제일 가능성이 큽니다.
2. 같은 패키지를 내 PC에서 돌립니다: `bash tools/ci/run_ros_local.sh <실패한 패키지>`(4-3).
   - 내 PC에서도 실패 → 코드 문제입니다. 고칩니다.
   - 내 PC에서는 통과 → 시간 때문일 가능성이 큽니다. 3번으로.
3. 실행 화면의 **Re-run failed jobs**로 한 번 다시 돌립니다. 통과하면 끝입니다.
4. 그래도 시간 때문에 실패하면 PR에 "`ros` 실패는 시간 민감 시험, 내 PC 통과"와 실행 링크를 적고 CI 담당과 확인한 뒤 병합합니다. 확인 없이 ❌인 채로 병합하지 않습니다.

알려진 실패: `fake_robots`의 `test_ros_workcell.py::test_an_arm_error_shows_only_after_the_result_went_out`는 2026-12-09 기준 `dev`에서도 실패합니다. 내 PR과 관계없습니다.

**Q. 실패했는데 CI 자체 문제 같아요.**
**Re-run failed jobs**로 한 번 다시 돌립니다. 그래도 같으면 PR에 이유를 적고, CI 담당과 확인한 뒤 병합합니다. 확인 없이 ❌인 채로 병합하지 않습니다.

**Q. CI가 도는 동안 기다려야 하나요?**
`lint` · `pytest`는 5분 남짓입니다. 그동안 다른 일을 하다가 알림(4-5)을 받으면 됩니다. 노란색일 때는 병합하지 않습니다.

**Q. 시험용 비밀번호를 코드에 써야 해요.**
한 글자(`x` 또는 `p`)로 씁니다. 예: `postgresql://user:x@localhost/db`. 두 글자 이상이면 gitleaks에 걸립니다. 진짜 비밀번호에 `@`가 들어 있으면 규칙이 놓칠 수 있으니 더 조심합니다.

**Q. contract 준수 검사에서 `[주의] W0`이 나왔어요.**
파이썬 문법 오류라 그 파일을 읽지 못했다는 뜻입니다. 그 파일은 contract 검사를 건너뜁니다. 문법 오류는 ruff와 `pytest`에서도 걸리니 함께 고칩니다.

**Q. contract 준수 검사에서 `[주의] W1`이 나왔어요.**
실패가 아닙니다. 다른 노드와 주고받는 이름이라면 `contract.yaml`에 항목을 더하고, 코드에서 `contract.name("키")`로 이름을 찾게 바꿉니다. 로봇 안에서만 쓰는 이름이라면 그대로 둬도 됩니다.

**Q. ruff 규칙 하나가 이 줄에서는 맞지 않아요.**
그 줄 끝에 `# noqa: 규칙번호`(예: `# noqa: E402`)를 붙이고, 이유를 짧게 주석으로 남깁니다. 파일 전체나 폴더 전체를 끄지 않습니다.

## 8. 용어 풀이

| 용어 | 뜻 |
|---|---|
| CI | 올린 코드를 자동으로 검사하는 것. 여기서는 GitHub Actions |
| 워크플로(workflow) | CI의 설정 묶음. 우리는 `.github/workflows/ci.yml` 하나 |
| 실행(run) | 푸시나 PR 한 번에 워크플로가 한 번 도는 것. Actions 탭에 실행마다 한 줄씩 남음 |
| 오탐 | 문제가 없는데 검사에 잘못 걸리는 것 |
| IR-nn | 통신 규칙 문서(`docs/설계/통신_규칙.md`)의 규칙 번호. 예: IR-90 |
| 가상환경(venv) | 프로젝트용 파이썬 패키지를 시스템과 따로 모아 두는 폴더. 이름 · 위치는 사람마다 다를 수 있음(예: `~/venv/iponic`). `source <폴더>/bin/activate`로 켬 |
| 검사 작업(job) | 실행 안에서 따로 도는 검사 단위. `lint`, `pytest`, `changes`, `ros`. PR 화면에 한 줄씩 보임 |
| 단계(step) | 검사 작업 안에서 차례로 실행되는 명령 하나하나. 로그에서 펼쳐 볼 수 있음 |
| 린트(lint) | 코드를 실행하지 않고 흔한 실수(안 쓰는 변수, import 순서 등)를 찾는 것 |
| 건너뜀(Skipped) | 조건이 맞지 않아 돌리지 않은 검사 작업. 회색으로 보이고 통과로 칩니다. (시험 하나를 건너뛴 pytest skip과는 다름) |
| 라벨(label) | PR에 붙이는 꼬리표. `ci-ros`를 붙이면 `ros` 검사 작업이 돎 |
| 필수 검사(required check), ruleset | 지정한 검사가 통과해야만 병합 버튼이 눌리게 하는 GitHub 설정. 저장소 주인만 설정할 수 있음 |
| Squash and merge | PR의 커밋 여러 개를 하나로 합쳐 `dev`에 넣는 병합 방식(팀 기본) |
| 캐시(cache), ccache | 지난 실행에서 내려받은 파일이나 컴파일 결과를 저장해 두고 다시 쓰는 것. 두 번째부터 빨라짐 |
| SHA | 커밋마다 붙는 40자리 고유 값(숫자와 a~f). 바뀌지 않는 이름처럼 씀 |
| DSN | DB 접속 주소. `postgresql://`로 시작하고 뒤에 사용자 · 비밀번호 · 호스트 · 포트 · DB 이름이 붙음 |

## 변경 이력

| 날짜 | 버전 | 내용 |
|---|---|---|
| 2026-12-23 | v1.3 | 운영 화면 판단 시험(`tools/ops/test`)을 `pytest` 작업에 더함(9묶음) |
| 2026-12-18 | v1.2 | 주행 관제 실행 창 판단 시험(`tools/run/test`)을 `pytest` 작업에 더함(8묶음) |
| 2026-12-09 | v1.1 | contract 준수 검사(`tools/ci/check_contract.py`, `lint` 작업)와 그 시험(`tools/ci`, `pytest` 작업), ROS 공식 린트(`tools/lint_ros.sh`, 내 PC) 추가. 5장에 검사별 역할과 특징. 가상환경 경로를 고정하지 않고 각자 켜서 쓰게 함. ROS 빌드 · 시험을 PR 전에 내 PC에서 돌리는 `tools/ci/run_ros_local.sh`(4-3). 검토 반영: 로컬 ROS 시험의 통과 조건(정상 종료 · 결과 1개 이상 · 실패 0)과 사본별 빌드 폴더, 내 PC 밖 DB 차단 · 접속 정보 숨김, 물려받은 DDS 설정 지움, 팔(`arm/`) 패키지를 검사 범위에 넣음, C2 QoS 값 검사, PR의 C3를 병합 결과로 판정, 인터넷이 안 될 때 `package.xml` 스키마 처리. gitleaks 오탐(이미 커밋된 비밀 아닌 값) 처리: `.gitleaksignore`. `ros`는 코드에 오류가 없어도 GitHub 서버에서 실패할 수 있음과 판단 방법(3 · 5 · 6 · 7장). 3장에 성공 화면 그림. 5장에 지금 걸어 둔 예외(오탐 · 알려진 실패) 표 |
| 2026-12-09 | v1.0 | 처음 작성. 6장에 검토한 에이전트의 역할을 적음. 검사 작업 4개(`lint` · `pytest` · `changes` · `ros`), ruff는 표시만, `ros`는 `ci-ros` 라벨로 실행 |
