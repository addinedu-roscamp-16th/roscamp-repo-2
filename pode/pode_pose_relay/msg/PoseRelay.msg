# 로봇 자세 · 속도 묶음: /tf와 odom의 마지막 값을 그대로 옮긴다(시각 · 프레임 이름도 원본 그대로)
# 받는 쪽은 두 변환을 tf2 Buffer에 넣어 예전과 같은 방법으로 찾는다
geometry_msgs/TransformStamped map_to_odom   # AMCL이 낸 마지막 map -> odom
geometry_msgs/TransformStamped odom_to_base  # bringup이 낸 마지막 odom -> base_footprint
geometry_msgs/Twist twist                    # odom의 마지막 속도
