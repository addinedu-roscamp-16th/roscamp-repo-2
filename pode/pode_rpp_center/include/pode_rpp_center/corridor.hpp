// 라이다 점에서 좁은 통로의 가운데 선을 구한다(ROS 없음)
#ifndef PODE_RPP_CENTER__CORRIDOR_HPP_
#define PODE_RPP_CENTER__CORRIDOR_HPP_

#include <optional>
#include <vector>

namespace pode_rpp_center
{

struct Point
{
  double x{0.0};
  double y{0.0};
};

struct CorridorParams
{
  double width_min{0.17};  // 통로로 볼 벽 사이 거리 (m)
  double width_max{0.23};
  double reach{0.25};  // 로봇 앞뒤로 보는 거리 (m)
  double side_min{0.045};  // 로봇 중심에서 벽까지 이 범위만 본다 (m)
  double side_max{0.20};
  double max_angle{0.44};  // 로봇 방향과 통로 방향의 차 한계 (rad)
  double inlier{0.008};  // 벽 선에서 이만큼 안의 점만 센다 (m)
  int min_points{12};  // 벽 하나에 있어야 할 점
  double min_span{0.15};  // 벽 하나에서 점이 퍼진 길이 (m)
  double min_overlap{0.10};  // 두 벽이 나란히 마주 보는 길이 (m)
  // 몸에 붙은 것(트레이 기둥)이 찍히는 네모. 이 안의 점은 뺀다 (m)
  double body_front{0.045};
  double body_back{0.095};
  double body_side{0.045};
};

// 로봇 틀(앞 x, 왼쪽 y)에서 본 가운데 선
struct CenterLine
{
  double angle{0.0};  // 로봇 방향에서 선 방향까지 (rad, 왼쪽이 +)
  double offset{0.0};  // 로봇 중심에서 선까지 (m, 선이 왼쪽이면 +)
  double width{0.0};
  int left{0};
  int right{0};
};

// 양쪽 벽이 나란하고 폭이 맞을 때만 값을 준다. 한쪽이라도 모자라면 비운다
std::optional<CenterLine> findCenter(
  const std::vector<Point> & points, const CorridorParams & params);

}  // namespace pode_rpp_center

#endif  // PODE_RPP_CENTER__CORRIDOR_HPP_
