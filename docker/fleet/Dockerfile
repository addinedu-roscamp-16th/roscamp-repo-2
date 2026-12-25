# 주행 관제 · central 이미지 (설계 5-1). 복사는 경로를 하나씩만 한다(COPY . . 금지, .dockerignore가 한 번 더 막음).
# 한 이미지로 fleet(estop_it.launch.py)과 central을 모두 띄운다(entrypoint 첫 인자로 가름).
# 실물 Pode마다 PC 도킹 노드(pode_dock)와 영상 받기(pode_vision)를 띄우므로 둘과 config/robots.yaml(포트 표)을 넣는다.
FROM ros:jazzy-ros-base
SHELL ["/bin/bash", "-c"]
WORKDIR /opt/iponic

# 바탕 이미지에 없는 python3-venv, 영상 받기 GStreamer 파이프라인(udpsrc → rtph264depay → h264parse →
# avdec_h264 → videoconvert)의 플러그인. OpenCV(GStreamer 지원 apt 판)는 아래 rosdep이 python3-opencv로 설치
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-venv \
    gstreamer1.0-plugins-good gstreamer1.0-plugins-bad gstreamer1.0-libav \
 && rm -rf /var/lib/apt/lists/*

# 의존 설치: package.xml만 먼저 복사해 소스가 바뀌어도 이 층은 캐시를 씀
COPY interfaces/fleet_interfaces/package.xml interfaces/fleet_interfaces/package.xml
COPY pc/fleet_core/package.xml pc/fleet_core/package.xml
COPY pc/fleet_manager/package.xml pc/fleet_manager/package.xml
COPY pc/estop/package.xml pc/estop/package.xml
COPY pc/central/package.xml pc/central/package.xml
COPY pode/pode_fsm/package.xml pode/pode_fsm/package.xml
COPY pode/pode_nav_config/package.xml pode/pode_nav_config/package.xml
COPY sim/fake_robots/package.xml sim/fake_robots/package.xml
COPY bringup/iponic_bringup/package.xml bringup/iponic_bringup/package.xml
COPY pode/pode_dock/package.xml pode/pode_dock/package.xml
COPY pode/pode_vision/package.xml pode/pode_vision/package.xml
# pode_vision이 exec 의존으로 적은 저장소 안 패키지(기본 YOLO 모델 share/podeamr/models, PR #110)
COPY pode/podeamr/package.xml pode/podeamr/package.xml
# skip-keys: 화면 도구(rviz2 · nav2_rviz_plugins)와 이 이미지에 넣지 않는 저장소 안 pode 패키지
# (pode_nav_config가 exec 의존으로 적지만 가짜 Pode 실행에는 쓰지 않음)
RUN apt-get update \
 && rosdep update --rosdistro jazzy \
 && rosdep install -y --rosdistro jazzy --ignore-src \
    --from-paths interfaces/fleet_interfaces pc/fleet_core pc/fleet_manager pc/estop pc/central \
                 pode/pode_fsm pode/pode_nav_config sim/fake_robots bringup/iponic_bringup \
                 pode/pode_dock pode/pode_vision pode/podeamr \
    -t buildtool -t build -t exec \
    --skip-keys "rviz2 nav2_rviz_plugins pode_scan_filter pode_tray_filter pode_plan_keep pode_aisle_first pode_rpp_center pode_avoidance" \
 && rm -rf /var/lib/apt/lists/*

# 가상환경: 브리지와 같은 파일에서 시험 의존(pytest, httpx)을 뺌
COPY pc/requirements.txt pc/requirements.txt
RUN grep -vE '^(pytest|httpx)([^A-Za-z0-9_.-]|$)' pc/requirements.txt > /tmp/req-image.txt \
 && python3 -m venv --system-site-packages /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r /tmp/req-image.txt

# 빌드 (symlink 없이, 의존 순서대로). 소스가 바뀌면 이 아래 층만 다시 만듦
COPY interfaces/fleet_interfaces interfaces/fleet_interfaces
RUN source /opt/ros/jazzy/setup.bash \
 && colcon build --packages-select fleet_interfaces
COPY pc/fleet_core pc/fleet_core
RUN source /opt/ros/jazzy/setup.bash && source install/setup.bash \
 && colcon build --packages-select fleet_core
# fleet_manager가 시험 의존으로 fake_robots를 적어(fake_robots는 estop · pode_fsm에 기댐) 나머지는 한 번에 짓고
# colcon이 의존 순서를 정하게 둔다(fleet_manager만 먼저 지으면 fake_robots를 못 찾아 실패)
COPY pc/fleet_manager pc/fleet_manager
COPY pc/estop pc/estop
COPY pc/central pc/central
COPY pode/pode_fsm pode/pode_fsm
COPY pode/pode_nav_config pode/pode_nav_config
COPY sim/fake_robots sim/fake_robots
COPY bringup/iponic_bringup bringup/iponic_bringup
COPY pode/pode_dock pode/pode_dock
COPY pode/pode_vision pode/pode_vision
COPY pode/podeamr pode/podeamr
RUN source /opt/ros/jazzy/setup.bash && source install/setup.bash \
 && colcon build --packages-select fleet_manager estop central pode_fsm pode_nav_config fake_robots iponic_bringup pode_dock pode_vision podeamr

COPY tools/net/net_ds.sh tools/net/net_ds.sh
# 영상 받기가 $IPONIC_REPO/config/robots.yaml에서 로봇마다 UDP 포트 · 캘리브레이션 파일 이름을 읽음
COPY config/robots.yaml config/robots.yaml
COPY docker/fleet/entrypoint.sh docker/fleet/entrypoint.sh

ENV IPONIC_REPO=/opt/iponic PYTHONDONTWRITEBYTECODE=1

# 커밋 표시: 빌드 뒤에 둬서 캐시를 깨지 않음. USER는 두지 않음(compose가 호스트 uid로 돌림)
ARG IPONIC_GIT_REV=unknown
ENV IPONIC_GIT_REV=$IPONIC_GIT_REV
ENTRYPOINT ["/opt/iponic/docker/fleet/entrypoint.sh"]
