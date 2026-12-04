# 12-05 통합 시험 실행 가이드 (관제 · Pode 쪽)

12-04 저녁 5차 판과 같은 세팅입니다. 운반 로봇은 pode1 · pode3, 청소 로봇은 pode2이고, central · 브리지 · Phody · Phony는 실물을 씁니다.

## 0. 이 브랜치에 든 것

- dev `59e063b2` + PR #36(contract 1.5) + PR #37(contract 1.6, MovePlan · H4) + 청소 첫 주문 기다림(`clean_wait_first_order`).
- `fleet_params.yaml`: 기본 파라미터에서 두 줄만 바꿨습니다.
  - `clean_max_laps: 1`: 청소 로봇은 한 바퀴를 돈 뒤 P-1에 섭니다.
  - `clean_wait_first_order: true`: 주문판에 첫 주문이 보일 때까지 청소 로봇이 P-1에서 기다립니다.
- 로봇은 지금 깔린 실행 묶음(`~/nav2fleet_real`)을 그대로 씁니다. 다시 배포하지 않습니다.

## 1. 시작 전에 확인

1. **central 주문판이 비어 있어야 합니다.** 열린 주문이 남아 있으면 관제가 뜨자마자 그 주문을 배차하고, 청소도 바로 시작합니다. 12-04에 HELD로 남은 `O-20261204-0002-1`이 그 예입니다.
2. **배터리:** pode3은 12-04 끝 무렵 0~4 %였습니다. 충전한 뒤 씁니다. 관제의 배터리 차단(`battery_low_pct`)은 꺼져 있어서 관제가 막아 주지 않습니다.
3. **자리(v7, 셋 다 북쪽을 봄):**

| 로봇 | 주소 | 자리 | 시작 좌표 |
|---|---|---|---|
| pode2(청소) | 192.168.0.201 | P-1(가장 안쪽) | 0.12 0.10 1.5708 |
| pode1 | 192.168.0.200 | P-2(가운데) | 0.38 0.10 1.5708 |
| pode3 | 192.168.0.202 | P-3(오른쪽) | 0.64 0.10 1.5708 |

## 2. 관제 PC 준비

아래 `<관제PC_IP>`는 디스커버리 서버를 띄우는 관제 PC의 주소입니다.
대체 서버를 쓰는 방법은 `docs/설계/디스커버리_서버_안내.md`의 대체 디스커버리 서버 부분과 같습니다. 한 장치라도 `.252`에 남으면 서로 못 찾습니다.

```bash
git fetch origin && git checkout test/it-1205
colcon build --symlink-install
# 터미널 1: 디스커버리 서버 (끌 때 Ctrl+C)
bash tools/real_pode/discovery_server.sh
```

다른 PC(central · Phody · Phony)는 노드를 띄울 때 이 서버를 보게 합니다.

```bash
FLEET_DS="<관제PC_IP>:11811" source tools/net/net_ds.sh
```

상태를 볼 터미널(관제 PC)은 작업 공간까지 불러오고, 서버를 바꾼 뒤이므로 ROS 데몬을 한 번 내립니다.

```bash
SUPER=1 FLEET_DS="<관제PC_IP>:11811" source tools/net/net_ds.sh && source install/setup.bash && ros2 daemon stop
```

## 3. 로봇 띄우기

관제 PC에서 칩니다. ssh 키가 없으면 pinky 비밀번호를 묻습니다.

```bash
DS=<관제PC_IP>:11811
ssh pinky@192.168.0.201 "cd ~/nav2fleet_real && DISCOVERY_SERVER=$DS ./bag_record.sh start pode2 it_1205 && DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode2 0.12 0.10 1.5708"
ssh pinky@192.168.0.200 "cd ~/nav2fleet_real && DISCOVERY_SERVER=$DS ./bag_record.sh start pode1 it_1205 && DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode1 0.38 0.10 1.5708"
ssh pinky@192.168.0.202 "cd ~/nav2fleet_real && DISCOVERY_SERVER=$DS ./bag_record.sh start pode3 it_1205 && DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode3 0.64 0.10 1.5708"
```

- `CLEANER=0`이 맞습니다. 청소 로봇인지는 관제의 `cleaners` 인자로만 정합니다.
- 약 1분 뒤 상태 터미널에서 세 대가 모두 IDLE인지 봅니다.

```bash
for r in pode1 pode2 pode3; do echo -n "$r: "; timeout 8 ros2 topic echo --once --field state /$r/state | head -1; done
```

**90초가 넘도록 LOCALIZING이면** bt_navigator가 못 뜬 것입니다(12-04에 pode1 · pode3에서 한 번씩 있었습니다). 로봇의 `logs/launch_*.log`에 `Failed to bring up all requested nodes`가 있습니다. **그 로봇의 줄만** 쳐서 다시 띄웁니다(bag은 그대로 둡니다).

```bash
# pode2
ssh pinky@192.168.0.201 "cd ~/nav2fleet_real && ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode2 0.12 0.10 1.5708"
# pode1
ssh pinky@192.168.0.200 "cd ~/nav2fleet_real && ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode1 0.38 0.10 1.5708"
# pode3
ssh pinky@192.168.0.202 "cd ~/nav2fleet_real && ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; DISCOVERY_SERVER=$DS CLEANER=0 MPPI=0 DOCK_STUB=1 PEER_ROBOTS=pode1,pode2,pode3 ./start.sh pode3 0.64 0.10 1.5708"
```

- 패턴의 첫 글자를 `[j]`처럼 대괄호로 감싼 것은 ssh 셸 자기 자신이 걸리지 않게 하려는 것입니다. 그대로 칩니다.

## 4. 관제 켜기

세 대가 모두 IDLE이 된 뒤에 켭니다.

```bash
FLEET_DS="<관제PC_IP>:11811" source tools/net/net_ds.sh && source install/setup.bash
mkdir -p ~/it_1205
ros2 launch iponic_bringup pc.launch.py use_fake:=true use_sim_clock:=false fake_robots:=none fake_arms:=none fake_central:=false monitor:=false scenario:=real_two_orders map_file:=v7 robots:="pode1 pode2 pode3" cleaners:="pode2" dock_wait_robots:="pode1 pode2 pode3" params_file:=$PWD/tools/real_pode/integration_1205/fleet_params.yaml record:=$HOME/it_1205/fms_1.jsonl 2>&1 | tee ~/it_1205/fleet_1.log
```

- 관제를 다시 켤 때는 `fms_1.jsonl`과 `fleet_1.log`의 숫자를 **둘 다** 바꿉니다(그대로 두면 앞 판 기록이 덮어써집니다).
- 정상이면 첫 주문 전에 관제 로그에 `CLEAN_WAIT_ORDER`가 한 번 찍히고, 청소 로봇은 P-1에서 기다립니다. 첫 주문이 들어오면 운반 배차와 청소 바퀴가 함께 시작됩니다.

## 5. 끄기

1. 관제 터미널에서 Ctrl+C를 누릅니다.
2. 로봇마다 그 로봇의 줄을 칩니다.

```bash
ssh pinky@192.168.0.201 "cd ~/nav2fleet_real && ./bag_record.sh stop; ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; sleep 2; pgrep -af '[p]ode_fsm|[c]ontroller_server|[j]oint_state_publisher|[p]lan_keep' || echo 다내려감"
ssh pinky@192.168.0.200 "cd ~/nav2fleet_real && ./bag_record.sh stop; ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; sleep 2; pgrep -af '[p]ode_fsm|[c]ontroller_server|[j]oint_state_publisher|[p]lan_keep' || echo 다내려감"
ssh pinky@192.168.0.202 "cd ~/nav2fleet_real && ./bag_record.sh stop; ./stop.sh; sleep 25; pkill -f '[j]oint_state_publisher|[p]lan_keep'; sleep 2; pgrep -af '[p]ode_fsm|[c]ontroller_server|[j]oint_state_publisher|[p]lan_keep' || echo 다내려감"
```

- `stop.sh` 뒤에 `joint_state_publisher`가 20초 넘게 남는 일이 매번 있었고, pode3에서는 `plan_keep`이 남은 적이 있습니다. 위 명령이 둘 다 끕니다.
- "다내려감"이 나온 뒤에 전원을 끕니다. 그래야 bag이 깔끔하게 닫힙니다. 프로세스가 보이면 그 PID만 끈 뒤 다시 확인합니다.

## 6. 남겨 줄 기록

- 관제 PC: `~/it_1205/` 폴더 전체(`fms_*.jsonl` 관제 입출력, `fleet_*.log`)
- 로봇: `~/nav2fleet_real/bags/it_1205`, `~/nav2fleet_real/logs/launch_*.log`
