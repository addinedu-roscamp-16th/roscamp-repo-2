#include "pode_delay_comp/delay_predictor.hpp"

#include <algorithm>
#include <cmath>
#include <vector>

namespace pode_delay_comp
{

namespace
{
// 이보다 짧은 조각은 반올림 찌꺼기로 보고 건너뛴다
constexpr double kMinSegS = 1e-9;

// exp(−s/τ), τ = 0이면 0
double decay(double s, double tau)
{
  return tau > 0.0 ? std::exp(-s / tau) : 0.0;
}
}  // namespace

void DelayPredictor::add(double t, double v, double w)
{
  const auto it = std::upper_bound(
    hist_.begin(), hist_.end(), t, [](double a, const Cmd & c) {return a < c.t;});
  hist_.insert(it, Cmd{t, v, w});
}

void DelayPredictor::prune(double now)
{
  const double oldest = now - p_.history_s;
  while (!hist_.empty() && hist_.front().t < oldest) {
    hist_.pop_front();
  }
}

bool DelayPredictor::commandAt(double t, Cmd & out) const
{
  const double sent = t - p_.delay_s;
  // sent 이하인 기록 가운데 가장 늦은 것
  const auto it = std::upper_bound(
    hist_.begin(), hist_.end(), sent, [](double a, const Cmd & c) {return a < c.t;});
  if (it == hist_.begin()) {
    return false;
  }
  const Cmd & c = *std::prev(it);
  if (sent - c.t > p_.cmd_hold_s) {
    return false;
  }
  out = c;
  return true;
}

Prediction DelayPredictor::predict(const State & s0, double t0, double t1) const
{
  Prediction r;
  r.state = s0;
  r.t0 = t0;
  r.t1 = t1;
  if (!(t1 > t0)) {
    return r;
  }

  // 조각 경계: 먹히기 시작(기록 + d)과 낡음(기록 + d + hold)
  std::vector<double> cuts;
  cuts.reserve(2 * hist_.size() + 2);
  cuts.push_back(t0);
  for (const Cmd & c : hist_) {
    for (const double b : {c.t + p_.delay_s, c.t + p_.delay_s + p_.cmd_hold_s}) {
      if (b > t0 && b < t1) {
        cuts.push_back(b);
      }
    }
  }
  cuts.push_back(t1);
  std::sort(cuts.begin(), cuts.end());

  const double tau = p_.tau_s;
  State & s = r.state;
  for (std::size_t i = 0; i + 1 < cuts.size(); ++i) {
    const double h = cuts[i + 1] - cuts[i];
    if (h < kMinSegS) {
      continue;
    }
    // 조각 안에서 명령은 일정: 가운데 시각으로 조회
    Cmd c;
    if (!commandAt(0.5 * (cuts[i] + cuts[i + 1]), c)) {
      // 모름: 조각 시작의 모형 속도를 명령으로
      r.unknown = true;
      c.v = s.v;
      c.w = s.w;
    }
    const double v0 = s.v;
    const double w0 = s.w;
    const double th0 = s.yaw;
    // x · y: 5 ms 이하 토막의 가운데 시각 값으로 더한다
    const int n = std::max(1, static_cast<int>(std::ceil(h / kStepS - 1e-9)));
    const double dt = h / n;
    for (int k = 0; k < n; ++k) {
      const double m = (k + 0.5) * dt;
      const double a = decay(m, tau);
      const double v = c.v + (v0 - c.v) * a;
      const double th = th0 + c.w * m + (w0 - c.w) * tau * (1.0 - a);
      s.x += v * std::cos(th) * dt;
      s.y += v * std::sin(th) * dt;
    }
    const double a = decay(h, tau);
    s.v = c.v + (v0 - c.v) * a;
    s.w = c.w + (w0 - c.w) * a;
    s.yaw = th0 + c.w * h + (w0 - c.w) * tau * (1.0 - a);
  }
  return r;
}

Prediction DelayPredictor::predictAt(const State & s0, double now, double pose_stamp) const
{
  double t0 = now;
  bool stamp_bad = false;
  if (p_.use_stamp_age) {
    if (pose_stamp <= 0.0 || pose_stamp > now) {
      // 믿을 수 없는 시각: 나이 0
      stamp_bad = true;
    } else {
      t0 = now - std::min(now - pose_stamp, p_.age_max_s);
    }
  }
  Prediction r = predict(s0, t0, now + p_.delay_s);
  r.stamp_bad = stamp_bad;
  return r;
}

}  // namespace pode_delay_comp
