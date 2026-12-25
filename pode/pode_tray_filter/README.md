# pode_tray_filter: 라이다에 찍힌 트레이 기둥 지우기

`scan`에서 로봇 뒤쪽 두 모서리의 트레이 기둥을 지워 `scan_no_tray`로 냅니다. 두 costmap의 장애물 층만 이 스캔을 읽고, AMCL과 나머지는 원래 `scan`을 씁니다. 실물 기동(`tools/real_pode`)은 기본으로 켜고, `TRAY_FILTER=0 start.sh ...`로 끕니다. `nav2.launch.py`만 쓰는 쪽(시뮬)은 `tray_filter:=true`일 때만 켭니다.

## 왜 필요한가

12-24 실물에서 pode1의 기둥 점은 스캔마다 footprint보다 0.8~1.0 cm 바깥에 찍혔습니다(pode3은 안쪽이나 0.2 cm 바깥). costmap은 footprint 안의 칸만 비우므로 이 점이 몸 옆 장애물로 남습니다. 그날 스캔으로 costmap을 다시 만들어 보면, pode1이 막힌 두 구간에서 움직인 시간의 46 % · 41 %가 "6~11도만 돌아도 닿음"이었고, 기둥 점을 빼면 6 % · 0 %였습니다.

## 동작

- 로봇 앞을 0도로 볼 때 좌우 130~170도, 라이다에서 9 cm 안의 빔을 NaN으로 바꿉니다. 범위는 `podeamr/lidar_filtered_pub.py`와 같습니다. costmap은 NaN 빔으로 칸을 찍지도 지우지도 않습니다.
- 라이다가 달린 방향은 `tf_static`에서 읽습니다. 아직 모르면 받은 스캔을 그대로 내고 경고를 남깁니다.
- 뒤쪽 모서리에서 몸에 2~3 cm보다 가까이 붙은 물체는 새로 찍히지 않습니다. 멀리서 이미 찍힌 칸은 지우지 않습니다.

| 파라미터 | 기본값 | 뜻 |
|---|---|---|
| `tray_from_deg`, `tray_to_deg` | `130`, `170` | 기둥이 있는 각도(좌우 같음) |
| `tray_reach_m` | `0.09` | 이 거리 안의 빔만 지웁니다(0.12까지) |
| `base_frame` | `base_footprint` | 라이다 방향을 재는 기준 |
