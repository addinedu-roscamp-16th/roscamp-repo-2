# ---- nav_goal 구간에서 Pode가 따라가는 길 (구간 시작 · 길이 바뀔 때만) ----
string robot_id
string order_id                    # MoveTo goal의 order_id
uint32 seq_id                      # 달리는 nav_goal 구간의 seq_id
geometry_msgs/Point32[] points     # map 좌표, 로봇 쪽에서 목표 쪽으로. 비면 구간이 끝남
builtin_interfaces/Time stamp
