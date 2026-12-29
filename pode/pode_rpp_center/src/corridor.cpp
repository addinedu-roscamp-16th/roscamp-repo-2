#include "pode_rpp_center/corridor.hpp"

#include <algorithm>
#include <cmath>

namespace pode_rpp_center
{

namespace
{
constexpr double kAngleStep = M_PI / 180.0;

struct Wall
{
  double at{0.0};  // 선까지의 옆 거리(부호 있음)
  double from{0.0}, to{0.0};  // 통로 방향으로 점이 있는 구간
  std::vector<Point> in;
};

// 각 a로 놓은 벽 하나: 옆 거리가 가장 많이 모인 곳. 몰린 수를 준다
int densest(std::vector<double> & d, double inlier, double & at)
{
  std::sort(d.begin(), d.end());
  int best = 0;
  std::size_t j = 0;
  for (std::size_t i = 0; i < d.size(); ++i) {
    while (d[i] - d[j] > 2.0 * inlier) {
      ++j;
    }
    const int n = static_cast<int>(i - j) + 1;
    if (n > best) {
      best = n;
      at = 0.5 * (d[i] + d[j]);
    }
  }
  return best;
}

// 두 벽에 같은 기울기를 맞춘다(벽마다 절편만 다름)
double commonAngle(const Wall & l, const Wall & r)
{
  double sxx = 0.0, sxy = 0.0;
  for (const Wall * w : {&l, &r}) {
    double mx = 0.0, my = 0.0;
    for (const auto & p : w->in) {
      mx += p.x;
      my += p.y;
    }
    const double n = static_cast<double>(w->in.size());
    mx /= n;
    my /= n;
    for (const auto & p : w->in) {
      sxx += (p.x - mx) * (p.x - mx);
      sxy += (p.x - mx) * (p.y - my);
    }
  }
  return std::atan2(sxy, sxx);
}

double side(const Point & p, double a)
{
  return -std::sin(a) * p.x + std::cos(a) * p.y;
}

bool gather(
  const std::vector<Point> & pts, double a, double at, const CorridorParams & q, Wall & w)
{
  w.in.clear();
  double lo = 1e9, hi = -1e9, sum = 0.0;
  for (const auto & p : pts) {
    const double d = side(p, a);
    if (std::abs(d - at) <= q.inlier) {
      const double s = std::cos(a) * p.x + std::sin(a) * p.y;
      lo = std::min(lo, s);
      hi = std::max(hi, s);
      sum += d;
      w.in.push_back(p);
    }
  }
  if (static_cast<int>(w.in.size()) < q.min_points || hi - lo < q.min_span) {
    return false;
  }
  w.from = lo;
  w.to = hi;
  w.at = sum / static_cast<double>(w.in.size());
  return true;
}
}  // namespace

std::optional<CenterLine> findCenter(const std::vector<Point> & points, const CorridorParams & q)
{
  std::vector<Point> pts;
  pts.reserve(points.size());
  for (const auto & p : points) {
    const bool body = p.x < q.body_front && p.x > -q.body_back && std::abs(p.y) < q.body_side;
    if (!body && std::hypot(p.x, p.y) < std::hypot(q.reach, q.side_max)) {
      pts.push_back(p);
    }
  }

  // ---- 각을 훑어 폭이 맞는 두 벽에 점이 가장 많이 모이는 각을 고른다 ----
  int best = 0;
  double a0 = 0.0, l0 = 0.0, r0 = 0.0;
  std::vector<double> dl, dr;
  const int steps = static_cast<int>(std::floor(q.max_angle / kAngleStep));
  for (int k = -steps; k <= steps; ++k) {
    const double a = k * kAngleStep;
    dl.clear();
    dr.clear();
    for (const auto & p : pts) {
      const double d = side(p, a);
      const double s = std::cos(a) * p.x + std::sin(a) * p.y;
      if (std::abs(s) > q.reach || std::abs(d) < q.side_min || std::abs(d) > q.side_max) {
        continue;
      }
      (d > 0.0 ? dl : dr).push_back(d);
    }
    double l = 0.0, r = 0.0;
    const int nl = densest(dl, q.inlier, l);
    const int nr = densest(dr, q.inlier, r);
    if (nl < q.min_points || nr < q.min_points) {
      continue;
    }
    if (l - r < q.width_min || l - r > q.width_max) {
      continue;
    }
    if (nl + nr > best) {
      best = nl + nr;
      a0 = a;
      l0 = l;
      r0 = r;
    }
  }
  if (best == 0) {
    return std::nullopt;
  }

  // ---- 고른 점으로 각과 자리를 다시 맞춘다 ----
  std::vector<Point> near;
  for (const auto & p : pts) {
    if (std::abs(std::cos(a0) * p.x + std::sin(a0) * p.y) <= q.reach) {
      near.push_back(p);
    }
  }
  Wall l, r;
  for (int i = 0; i < 3; ++i) {
    if (!gather(near, a0, l0, q, l) || !gather(near, a0, r0, q, r)) {
      return std::nullopt;
    }
    a0 = commonAngle(l, r);
    double sl = 0.0, sr = 0.0;
    for (const auto & p : l.in) {
      sl += side(p, a0);
    }
    for (const auto & p : r.in) {
      sr += side(p, a0);
    }
    l0 = sl / static_cast<double>(l.in.size());
    r0 = sr / static_cast<double>(r.in.size());
  }
  if (std::min(l.to, r.to) - std::max(l.from, r.from) < q.min_overlap) {
    return std::nullopt;
  }
  const double width = l0 - r0;
  if (std::abs(a0) > q.max_angle || width < q.width_min || width > q.width_max) {
    return std::nullopt;
  }
  CenterLine c;
  c.angle = a0;
  c.offset = 0.5 * (l0 + r0);
  c.width = width;
  c.left = static_cast<int>(l.in.size());
  c.right = static_cast<int>(r.in.size());
  return c;
}

}  // namespace pode_rpp_center
