# pode_rpp_center: 통로 가운데 맞추기

고정 경로를 달리는 RPP(`FollowPath`, `FollowPathThrough`)를 감싸는 controller 플러그인 `pode_rpp_center::CenterShim`이다. RPP는 AMCL 자리와 경로만 보므로, AMCL이 틀리면 경로를 잘 따라가고 있다고 여기면서 벽에 닿는다(2026-12-16 실물 급행에서 두 번). 이 플러그인은 좁은 통로에서 라이다로 양쪽 벽을 재고, 그 가운데 선에 맞게 경로를 옮겨 RPP에 넘긴다.

## 켜기

기본은 끔이다. 끄면 Nav2 params가 전과 같다.

| 곳 | 켜는 법 |
|---|---|
| 로봇 | `RPP_CENTER=1 start.sh ...`(운반 로봇만, 청소 로봇은 거절) |
| 여러 대 | `RPP_CENTER=1 robots.sh start TAG`(운반 로봇에만 붙음) |
| 시뮬 | `ros2 launch fleet_gz_sim one_pode.launch.py rpp_center:=true` |

## 하는 일

1. 라이다 점에서 나란한 두 벽을 찾는다. 벽 사이가 0.17 ~ 0.23 m이고, 벽마다 점이 12개, 길이가 0.15 m 이상이고 두 벽이 0.10 m 이상 마주 봐야 한다. 한쪽만 보이면 재지 않는다. 몸에 붙은 트레이 기둥 자리의 점은 뺀다.
2. 잇달아 세 번 잰 뒤부터, 로봇 앞 경로가 곧을 때만 경로를 가운데 선으로 옮긴다. 옮기는 값은 초당 4 cm, 0.4 rad로 천천히 바뀐다.
3. 재어 나온 어긋남이 8 cm나 15°를 넘으면 믿지 않고 쓰지 않는다.
4. 벽이 끝나면 0.25 m를 가는 동안 고침을 0으로 줄여 AMCL 경로로 돌아간다.
5. 도착은 AMCL 자리로 판정하므로(허용치 5 cm) 경로 끝에서는 고침을 3.5 cm까지만 남기고 끝 방향은 바꾸지 않는다.
6. 새 경로의 방향이 30° 가까이(0.5 rad) 넘게 다르면 고침을 0부터 다시 시작한다.

멈추는 기능은 없다. 벽에 너무 가까워도 서지 않고 가운데로 되돌리기만 한다.

## 값 (`<controller 이름>.center_*`)

| 이름 | 기본 | 뜻 |
|---|---|---|
| `center_inner_controller` | (있어야) | 감쌀 controller. 같은 이름의 값을 그대로 읽는다 |
| `center_scan_topic` | `scan` | 라이다 |
| `center_width_min_m` · `center_width_max_m` | 0.17 · 0.23 | 통로로 볼 벽 사이 거리 |
| `center_max_side_m` · `center_max_angle_rad` | 0.08 · 0.26 | 이보다 크게 어긋나면 안 쓴다 |
| `center_side_rate` · `center_angle_rate` | 0.04 · 0.4 | 고침이 바뀌는 빠르기(초당) |
| `center_fade_m` | 0.25 | 벽이 끝난 뒤 고침을 줄이는 거리 |

## 기록

- 토픽 `center_correction`(Vector3Stamped): x 옆 고침(m, 왼쪽 +), y 방향 고침(rad), z 잰 통로 폭(m, 안 쓴 때는 0).
- 통로를 나올 때 launch 기록에 `center: ... corridor done, used N, refused N, most 0.0xx m x.x deg` 한 줄이 남는다.

## 시험

`test_corridor`(선 찾기)와 `test_center_shim`(진짜 RPP를 넣고 급행을 달린다). 뒤의 것은 바퀴가 미끄러져 AMCL이 틀린 경우를 흉내 내, 끄면 진열대에 닿고 켜면 닿지 않는지 본다. `corridor_replay`는 실물 bag의 라이다를 같은 계산에 넣어 보는 도구다.
