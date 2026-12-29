// 도는 동안 번진 라이다 한 바퀴를 한 시각에 찍은 것처럼 편다(ROS 없음)
#pragma once

#include <algorithm>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <deque>
#include <iterator>
#include <limits>
#include <vector>

namespace pode_scan_deskew
{

struct Pose2 {double x{0}, y{0}, yaw{0};};

inline double wrap(double a) {return std::remainder(a, 2.0 * M_PI);}

inline Pose2 compose(const Pose2 & a, const Pose2 & b)
{
  const double c = std::cos(a.yaw), s = std::sin(a.yaw);
  return {a.x + c * b.x - s * b.y, a.y + s * b.x + c * b.y, wrap(a.yaw + b.yaw)};
}

inline Pose2 inverse(const Pose2 & a)
{
  const double c = std::cos(a.yaw), s = std::sin(a.yaw);
  return {-c * a.x - s * a.y, s * a.x - c * a.y, -a.yaw};
}

// 시각 순서로 쌓은 바퀴 자세. 시각은 ns
class PoseHistory
{
public:
  void add(int64_t t, const Pose2 & p)
  {
    if (!buf_.empty() && t <= buf_.back().t) {
      if (buf_.back().t - t < kKeepNs) {return;}
      buf_.clear();  // 시계가 뒤로 갔다
    }
    buf_.push_back({t, p});
    while (buf_.back().t - buf_.front().t > kKeepNs) {buf_.pop_front();}
  }

  bool covers(int64_t from, int64_t to) const
  {
    return !buf_.empty() && buf_.front().t <= from && buf_.back().t >= to;
  }

  bool reaches(int64_t to) const {return !buf_.empty() && buf_.back().t >= to;}

  // covers()가 참인 시각만 물어야 한다
  Pose2 at(int64_t t) const
  {
    const auto b = std::lower_bound(
      buf_.begin(), buf_.end(), t, [](const Item & i, int64_t v) {return i.t < v;});
    if (b->t == t || b == buf_.begin()) {return b->p;}
    const auto a = std::prev(b);
    const double f = static_cast<double>(t - a->t) / static_cast<double>(b->t - a->t);
    return {a->p.x + f * (b->p.x - a->p.x), a->p.y + f * (b->p.y - a->p.y),
      a->p.yaw + f * wrap(b->p.yaw - a->p.yaw)};
  }

private:
  struct Item {int64_t t; Pose2 p;};
  static constexpr int64_t kKeepNs = 2'000'000'000;
  std::deque<Item> buf_;
};

// 한 바퀴가 이보다 길게 찍혔다고 적힌 스캔은 시각이 틀린 것이라 여기까지만 편다
constexpr double kMaxSpanS = 0.15;

// 빔 i가 찍힌 시각(스캔 시각부터, ns). 번호가 큰 빔이 먼저 찍힌다.
// 찍는 동안 시계가 뒤로 가면 time_increment가 음수로 온다: 그때는 펴지 않는다
inline int64_t beamOffset(size_t i, size_t n, double time_increment)
{
  if (!(time_increment > 0.0)) {return 0;}
  const double step = std::min(time_increment, kMaxSpanS / static_cast<double>(std::max<size_t>(n, 2) - 1));
  return static_cast<int64_t>(std::llround(1e9 * step * static_cast<double>(n - 1 - i)));
}

struct Scan
{
  double angle_min, angle_increment, range_min;
  std::vector<float> ranges, intensities;
};

// 모든 빔을 stamp 때의 라이다 자세에서 본 것으로 옮긴다. 같은 칸에 여럿이면 가까운 것, 빈 칸은 inf.
// mount는 base → 라이다. history는 stamp부터 마지막 빔까지 덮어야 한다
inline Scan deskew(
  const Scan & in, int64_t stamp, double time_increment, const Pose2 & mount, const PoseHistory & history)
{
  const size_t n = in.ranges.size();
  const bool with_intensity = in.intensities.size() == n;
  Scan out = in;
  std::fill(out.ranges.begin(), out.ranges.end(), std::numeric_limits<float>::infinity());
  if (with_intensity) {std::fill(out.intensities.begin(), out.intensities.end(), 0.0f);}
  const Pose2 back = inverse(compose(history.at(stamp), mount));
  for (size_t i = 0; i < n; ++i) {
    const double r = in.ranges[i];
    if (!std::isfinite(r) || r <= in.range_min) {continue;}
    const Pose2 rel = compose(
      back, compose(history.at(stamp + beamOffset(i, n, time_increment)), mount));
    const double a = rel.yaw + in.angle_min + in.angle_increment * static_cast<double>(i);
    const double x = rel.x + r * std::cos(a), y = rel.y + r * std::sin(a);
    const auto cells = static_cast<long>(n);
    const long k = std::lround((wrap(std::atan2(y, x)) - in.angle_min) / in.angle_increment);
    const auto j = static_cast<size_t>(((k % cells) + cells) % cells);
    const auto d = static_cast<float>(std::hypot(x, y));
    if (d < out.ranges[j]) {
      out.ranges[j] = d;
      if (with_intensity) {out.intensities[j] = in.intensities[i];}
    }
  }
  return out;
}

}  // namespace pode_scan_deskew
