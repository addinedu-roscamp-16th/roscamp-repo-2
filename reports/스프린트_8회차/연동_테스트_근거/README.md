# 연동 테스트 근거 (스프린트 8회차)

[연동 테스트 보고서](../연동_테스트_보고서.md)의 근거 파일입니다. 원본이 저장소 밖(개인 PC 로그 · 참고사항 초안 · 로봇)에 있어 여기로 복사했습니다.

| 파일 | 내용 | 원본 |
|---|---|---|
| `db/*.csv` | 운영 DB `ifp_test`의 12-26 · 12-28(KST) 주문 · 상태 이력 · 알림 · 관리자 조작 · 재고 원장. 시각은 KST | `ifp_test`에서 뽑음(12-28) |
| `1226/*.md` | 12-26 메모 3건(비상정지 컨테이너 미실행, 세우기 노드 실행 요청, 인식 오류 로그 요청) | `참고사항/스프린트_8회차/` |
| `1226/fleet_rl_1226.log` | 12-26 고래밥 판(B) 주행 관제 로그(`stand node ready`, `FILL_PAUSED`) | 이 PC(192.168.2.19) `~/.ros/log/python3_41_1798268185640.log` |
| `1228/fleet_real_1228_*.log` | 12-28 1차(C) · 2차(D) 주행 관제 로그 | 이 PC 홈 폴더 |
| `1228/avoid_pc_pode3_*_events.log` | 회피 노드 로그에서 판단 줄만 뽑음(`PLAN` · `AVOID COMPLETE` · `BLOCKED` · `MAP UNAVAILABLE` 등). 원본 6.2 MB | `roscamp-avoid/tools/real_pode/logs/` |
| `1228/person_pc_*.log` · `dock_pc_*.log` | 사람 인식 · 도킹 노드 로그 | 같은 곳 |
| `1228/현장확인_2026-12-28.md` | 디스커버리 서버 · 무선 · 카메라 수신 · 팔 상태 확인 기록 | 이 PC에서 확인 |

ROS 로그의 시각은 epoch 초입니다. `date -d @<초> +%T`로 바꿉니다. 로봇(pode3) 쪽 로그 `~/nav2fleet_real/logs/launch_100513.log` · `launch_103251.log`는 복사하지 않았습니다.
