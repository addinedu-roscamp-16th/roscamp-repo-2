# Phony 설치 — 다른 PC에서 처음 깔기

Phody PC가 아닌 PC(포니 담당 노트북 등)에 Phony 노드를 깔고 실행하는 순서.
`phony_fleet` 브랜치에는 이 패키지(`arm/phony`)만 있으므로, `fleet_interfaces`와 망 설정 스크립트(`tools/net/net_ds.sh`)는 팀 `dev`에서 같이 받는다.

전제: Ubuntu 24.04 + ROS 2 Jazzy 설치됨.

## 1. 필요한 것 설치

```
sudo apt update && sudo apt install -y git python3-colcon-common-extensions python3-yaml python3-numpy python3-opencv python3-gi gir1.2-gstreamer-1.0 gir1.2-gst-plugins-base-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good
```
GStreamer 플러그인은 입고 단계의 카메라 수신(`udpsrc` · `rtpjpegdepay` · `jpegdec`)에 쓴다.

## 2. 저장소 받기

```
mkdir -p ~/phony_ws/src && cd ~/phony_ws/src && git clone -b dev https://github.com/addinedu-roscamp-16th/roscamp-repo-2.git && git clone -b phony_fleet --single-branch https://github.com/addinedu-roscamp-16th/roscamp-repo-2.git phony_fleet
```
- 비공개 저장소라 GitHub 아이디 · 토큰을 물을 수 있다.
- 팀 저장소(`dev`)가 이미 `src/` 아래에 있으면 첫 번째 clone은 빼고 `phony_fleet`만 같은 `src/` 아래에 받는다.

## 3. 빌드

```
cd ~/phony_ws && source /opt/ros/jazzy/setup.bash && colcon build --symlink-install --packages-select fleet_interfaces phony
```
`dev`에는 다른 패키지도 많으므로 두 개만 빌드한다.

코드를 받아 갱신할 때:
```
cd ~/phony_ws/src/phony_fleet && git pull && cd ~/phony_ws/src/roscamp-repo-2 && git pull && cd ~/phony_ws && source /opt/ros/jazzy/setup.bash && colcon build --symlink-install --packages-select fleet_interfaces phony
```

## 4. Pi ssh 등록 (한 번만)

노드가 `ssh -o BatchMode=yes`로 Pi에 붙으므로 비밀번호 없이 되어야 한다.
```
ls ~/.ssh/id_ed25519 || ssh-keygen -t ed25519 -N "" -f ~/.ssh/id_ed25519
ssh-copy-id jetcobot@192.168.0.80
ssh -o BatchMode=yes jetcobot@192.168.0.80 'echo SSH_OK'
```

## 5. 실행

이 PC에는 Phody PC의 `~/iponic_net`이 없다. 망 설정은 저장소의 `tools/net/net_ds.sh`를 쓴다. [실행_혼자.md](실행_혼자.md) · [실행_관제연동.md](실행_관제연동.md)의 `~/iponic_net/...` 줄을 아래처럼 바꿔 읽는다.

| 문서의 줄 | 이 PC에서 |
|---|---|
| `FLEET_DOMAIN_ID=84 FLEET_LOCAL=1 source ~/iponic_net/net_ds.sh` | `FLEET_DOMAIN_ID=84 FLEET_LOCAL=1 source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh` |
| `source ~/iponic_net/phody_net.sh real` | `source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh` |
| `SUPER=1 source ~/iponic_net/phody_net.sh real` | `SUPER=1 source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh` |
| `FLEET_DS=... source ~/iponic_net/net_ds.sh` | `FLEET_DS=... source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh` |
| `source ~/phody_fleet_ws/install/setup.bash && source ~/phony_ws/install/setup.bash` | `source ~/phony_ws/install/setup.bash` (`fleet_interfaces`도 같은 작업 공간) |

### 혼자 시험

노드:
```
FLEET_DOMAIN_ID=84 FLEET_LOCAL=1 source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh && source ~/phony_ws/install/setup.bash && ros2 launch phony phony.launch.py
```
명령 터미널:
```
FLEET_DOMAIN_ID=84 FLEET_LOCAL=1 source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh && source ~/phony_ws/install/setup.bash && ros2 daemon stop; ros2 daemon start
```
그다음 [실행_혼자.md](실행_혼자.md) 4절(`set_mode`)부터.

### 관제와 함께 (팀 서버 `.252`)

노드:
```
source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh && source ~/phony_ws/install/setup.bash && ros2 launch phony phony.launch.py
```
확인 터미널:
```
SUPER=1 source ~/phony_ws/src/roscamp-repo-2/tools/net/net_ds.sh && source ~/phony_ws/install/setup.bash && ros2 daemon stop; ros2 daemon start
```
임시 서버를 쓰는 날은 두 줄 모두 앞에 `FLEET_DS=192.168.0.148:11811 `(그날 서버 주소)를 붙인다. 그다음 [실행_관제연동.md](실행_관제연동.md) 3절부터.

## 6. 꼭 확인할 것

- **PC는 팀 와이파이(192.168.0.x).** Pi 핫스팟(`ap0`, 192.168.6.x)에 붙으면 관제에서 안 보인다(12-04 포니 노트북 원인 추정). `ip -4 -br addr`로 확인.
- **카메라 받는 PC가 바뀐다.** Pi의 카메라 송출 대상을 이 PC IP:5003으로 바꿔야 입고(`put_empty`)가 된다. 안 바꾸면 입고는 늘 `RECOGNITION_ERROR`.
- **Phony 노드는 한 PC에서만.** 다른 PC(Phody PC · 포니 노트북)에 떠 있으면 `/arm_ship`이 두 개가 된다.
- **같은 이미지로 복제한 PC**면 `cat /etc/machine-id`를 비교한다. 같으면 두 PC끼리 통신이 안 될 수 있다 → 한쪽에서 `sudo rm /etc/machine-id && sudo systemd-machine-id-setup` 후 재부팅.
- Pi의 두 python에 pymycobot이 있는지는 [실행_혼자.md](실행_혼자.md) 1절 명령으로 확인.
