# pode_scan_deskew: 도는 동안 번진 스캔 펴기

`SCAN_DESKEW=1 start.sh`에서만 뜬다(기본 끔). 라이다 한 바퀴는 0.1 s 동안 찍혀, 1 rad/s로 돌면 한 스캔 안에서 5.7도가 번진다. 이 노드는 `scan_raw`(라이다)를 받아 모든 빔을 스캔 시각(stamp)의 자세에서 본 것으로 옮겨 `scan`으로 낸다.

- 빔 `i`가 찍힌 시각은 stamp + (빔 수 - 1 - i) × `time_increment`다. 번호가 큰 빔이 먼저 찍힌다(pode1 · pode2 기록으로 확인, `results/2026-12-17/loc_ekf_amcl`).
- 그 시각의 자세는 `tf`의 `odom → base_footprint`를 이어 구한다. 마지막 빔보다 늦은 TF를 기다리느라 스캔이 보통 19 ms 늦게 나온다.
- 한 바퀴가 0.15 s보다 길게 적힌 스캔은 시각이 틀린 것이라 0.15 s까지만 편다(오프라인 계산과 같음).
- `EKF=1`과 함께 켜도 바퀴 TF(`tf_wheel`)로 편다.
- 다음 스캔이 올 때까지도 TF가 없으면 받은 스캔을 그대로 내고 경고를 남긴다. 편 스캔은 `time_increment`가 0이라 bag에서 구별된다.
- stamp · 프레임 · 빔 수 · 각도는 그대로다. 같은 칸에 여러 빔이 오면 가까운 것을, 빈 칸에는 inf를 넣는다.

파라미터는 `odom_frame`(`odom`)과 `base_frame`(`base_footprint`)뿐이다.
