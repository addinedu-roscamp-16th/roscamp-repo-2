# pode_gyro_fix: EKF에 넣을 자이로 고치기

`EKF=1 start.sh`에서만 뜬다(기본 끔). `imu_raw`의 yaw 속도를 `gyro_scale`로 나눠 `imu_ekf`로 내고, `robot_localization`의 `ekf_node`가 그것과 바퀴 속도를 합친다.

| 파라미터 | 기본 | 뜻 |
|---|---|---|
| `gyro_scale` | 1.035 | 자이로가 실제보다 크게 재는 배율. 12-16 `fix1` 한 판에서 쟀다(pode1 1.037, pode2 1.033). 0.9 ~ 1.1만 받는다 |
| `gyro_timeout_s` | 0.2 | 자이로가 이만큼 끊기면 바퀴 회전 속도를 대신 낸다. 안 그러면 EKF가 마지막 회전 속도로 계속 도는 것으로 안다 |
| `frame_id` | `base_footprint` | `imu_ekf`의 프레임 |

오던 바퀴 odom(`odom_wheel`)이 1 s 넘게 끊기면 이 노드가 끝나고, 실물 launch가 모두 내려간다. 그대로 두면 EKF가 마지막 속도로 계속 나아가기 때문이다.

2000도/s로 튀는 값은 여기서 거르지 않고 EKF의 `imu0_twist_rejection_threshold`(`tools/real_pode/ekf.yaml`)가 버린다. 재는 법과 결과는 `results/2026-12-17/loc_ekf_amcl/README.md`에 있다.
