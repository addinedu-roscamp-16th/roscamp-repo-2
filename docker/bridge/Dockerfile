# 서비스 브리지 이미지 (설계 4.3). 복사는 경로를 하나씩만 한다(COPY . . 금지, .dockerignore가 한 번 더 막음).
FROM ros:jazzy-ros-base
SHELL ["/bin/bash", "-c"]
WORKDIR /opt/iponic

# 바탕 이미지에 없는 python3-venv
RUN apt-get update \
 && apt-get install -y --no-install-recommends python3-venv \
 && rm -rf /var/lib/apt/lists/*

# 의존 설치: package.xml만 먼저 복사해 소스가 바뀌어도 이 층은 캐시를 씀
COPY interfaces/fleet_interfaces/package.xml interfaces/fleet_interfaces/package.xml
COPY pc/fleet_core/package.xml pc/fleet_core/package.xml
COPY pc/service_bridge/package.xml pc/service_bridge/package.xml
COPY pc/estop/package.xml pc/estop/package.xml
RUN apt-get update \
 && rosdep update --rosdistro jazzy \
 && rosdep install -y --rosdistro jazzy --ignore-src \
    --from-paths interfaces/fleet_interfaces pc/fleet_core pc/service_bridge pc/estop \
    -t buildtool -t build -t exec \
    --skip-keys "rviz2 nav2_rviz_plugins python3-fastapi python3-uvicorn python3-websockets python3-httpx" \
 && rm -rf /var/lib/apt/lists/*

# 가상환경: 시험 의존(pytest, httpx)은 뺌
COPY pc/requirements.txt pc/requirements.txt
RUN grep -vE '^(pytest|httpx)([^A-Za-z0-9_.-]|$)' pc/requirements.txt > /tmp/req-image.txt \
 && python3 -m venv --system-site-packages /opt/venv \
 && /opt/venv/bin/pip install --no-cache-dir -r /tmp/req-image.txt

# 빌드 (symlink 없이). 소스가 바뀌면 이 아래 층만 다시 만듦
COPY interfaces/fleet_interfaces interfaces/fleet_interfaces
RUN source /opt/ros/jazzy/setup.bash \
 && colcon build --packages-select fleet_interfaces
COPY pc/fleet_core pc/fleet_core
RUN source /opt/ros/jazzy/setup.bash && source install/setup.bash \
 && colcon build --packages-select fleet_core
COPY pc/service_bridge pc/service_bridge
RUN source /opt/ros/jazzy/setup.bash && source install/setup.bash \
 && colcon build --packages-select service_bridge
# 비상정지 노드: 브리지와 함께 띄움(TT-185, entrypoint.sh ep_run_bridge)
COPY pc/estop pc/estop
RUN source /opt/ros/jazzy/setup.bash && source install/setup.bash \
 && colcon build --packages-select estop

COPY tools/net/net_ds.sh tools/net/net_ds.sh
COPY design/db/order_db.sql design/db/order_db.sql
COPY design/db/order_db_extra.sql design/db/order_db_extra.sql
COPY docker/bridge/entrypoint.sh docker/bridge/entrypoint.sh

ENV IPONIC_REPO=/opt/iponic PYTHONDONTWRITEBYTECODE=1

# 커밋 표시: 빌드 뒤에 둬서 캐시를 깨지 않음. USER는 두지 않음(compose가 호스트 uid로 돌림)
ARG IPONIC_GIT_REV=unknown
ENV IPONIC_GIT_REV=$IPONIC_GIT_REV
ENTRYPOINT ["/opt/iponic/docker/bridge/entrypoint.sh"]
