# 카메라 캘리브레이션 파일

`camera_rx`가 `camera_info`(K · D)를 만들 때 읽는 파일입니다. 도킹(`pode_dock`)은 이 값으로 마커 거리와 방향을 계산합니다.

## 지금 파일

| 파일 | 로봇 | 내용 |
|---|---|---|
| `pode1.npz` | pode1 | 아래 원본의 복사본 |
| `pode2.npz` | pode2 | 아래 원본의 복사본 |
| `pode3.npz` | pode3 | 아래 원본의 복사본 |

- 세 파일은 **같은 값**입니다. 원본은 `pode/podeamr/calibration/camera_params.npz`(#38)입니다.
- 2026-12-09 도킹 담당 확인으로 3대가 같은 값을 씁니다(비전 문제정의 4.3).
- 실물 확인: pode3로 도킹 S3 ~ S6 · 비전 S2를 했고, `camera_info` `k`가 이 파일과 같았습니다.

## 형식

numpy `.npz`, 키 두 개입니다.

| 키 | 모양 | 뜻 |
|---|---|---|
| `camera_matrix` | 3×3 | K (fx, 0, cx / 0, fy, cy / 0, 0, 1) |
| `dist_coeffs` | 5개 (1×5 또는 5) | D (`plumb_bob`: k1, k2, p1, p2, k3) |

- 640×480 영상으로 잰 값이어야 합니다(`camera_rx` 기본 해상도).
- 확인:
  ```bash
  python3 -c "import numpy as np; z=np.load('pode1.npz'); print(z['camera_matrix']); print(z['dist_coeffs'])"
  ```

## 넣는 법

1. 이 폴더에 파일을 둡니다(예: `pode2.npz`).
2. 저장소 루트 `config/robots.yaml`의 그 로봇 항목 `calibration`에 파일 이름만 적습니다. 경로는 적지 않습니다(예: `pode2: {type: pode, udp_port: 4001, calibration: pode2.npz}`).
3. 다시 빌드합니다(`colcon build --packages-up-to pode_vision`). 설치 위치 `share/pode_vision/calib/`로 복사됩니다.
4. `ros2 topic echo /pode2/camera/camera_info --once`의 `k`가 새 값과 같은지 봅니다(README 7절).

## 언제 다시 재나

- **로봇마다 도킹 위치가 다르게 나오면 그 로봇만 다시 잽니다.**
  - 예: 같은 배치에서 특정 로봇만 마커 거리 · 옆 오차가 늘 어긋날 때
  - 그 로봇 파일만 바꾸고, 다른 로봇 파일은 그대로 둡니다.
- 카메라를 바꾸거나 렌즈 초점을 건드렸을 때도 다시 잽니다.
- 카메라의 **장착 각도**(기울기)는 캘리브레이션으로 고쳐지지 않습니다. 도킹 S6에서 카메라가 아래로 약 10° 기울어 가까운 거리에서 마커가 화면 밖으로 나간 적이 있습니다. 카메라는 수평으로 답니다.
