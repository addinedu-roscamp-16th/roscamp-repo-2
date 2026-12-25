// 라이다에 찍힌 트레이 기둥을 지우는 계산(ROS 없음)
#pragma once

#include <cmath>
#include <cstddef>
#include <limits>
#include <vector>

namespace pode_tray_filter
{

// 기둥이 있는 곳: 라이다에서 본 로봇 앞 기준 각도(좌우 같음)와 거리
struct Tray
{
  double from_rad;
  double to_rad;
  double reach_m;
};

// 기둥 자리의 빔을 NaN으로 바꾸고 바꾼 수를 돌려준다. mount_yaw는 로봇 앞에서 라이다 0도까지의 각
inline size_t dropTray(
  std::vector<float> & ranges, double angle_min, double angle_increment, double mount_yaw,
  const Tray & tray)
{
  size_t dropped = 0;
  for (size_t i = 0; i < ranges.size(); ++i) {
    if (!(ranges[i] <= tray.reach_m)) {continue;}  // NaN도 그대로 둔다
    const double a = std::abs(std::remainder(
        mount_yaw + angle_min + static_cast<double>(i) * angle_increment, 2 * M_PI));
    if (a >= tray.from_rad && a <= tray.to_rad) {
      ranges[i] = std::numeric_limits<float>::quiet_NaN();
      ++dropped;
    }
  }
  return dropped;
}

}  // namespace pode_tray_filter
