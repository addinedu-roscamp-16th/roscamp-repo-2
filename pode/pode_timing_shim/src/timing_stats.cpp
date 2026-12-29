#include "pode_timing_shim/timing_stats.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>

namespace pode_timing_shim
{

std::size_t nearestRank(double p, std::size_t n)
{
  if (n == 0) {
    return 0;
  }
  // 0.95 * 20이 19를 살짝 넘는 부동소수 오차를 깎는다
  const double k = std::ceil(p * static_cast<double>(n) - 1e-9);
  return std::clamp<std::size_t>(static_cast<std::size_t>(std::max(k, 1.0)), 1, n);
}

// ---- 창 ----

void WindowStats::reserve(std::size_t capacity)
{
  samples_.reserve(capacity);
  scratch_.reserve(capacity);
}

void WindowStats::add(double ms, double slow_ms)
{
  samples_.push_back(ms);
  max_ = std::max(max_, ms);
  if (ms > slow_ms) {
    ++over_slow_;
  }
}

Summary WindowStats::summarize()
{
  Summary s;
  s.n = samples_.size();
  s.max = max_;
  s.over_slow = over_slow_;
  if (s.n == 0) {
    return s;
  }
  scratch_.assign(samples_.begin(), samples_.end());
  auto at = [&](double p) {
      const auto k = nearestRank(p, s.n) - 1;
      std::nth_element(scratch_.begin(), scratch_.begin() + k, scratch_.end());
      return scratch_[k];
    };
  s.p50 = at(0.50);
  s.p95 = at(0.95);
  return s;
}

void WindowStats::clear()
{
  samples_.clear();
  max_ = 0.0;
  over_slow_ = 0;
}

// ---- 누적 ----

HistogramStats::HistogramStats(double bin_ms, double range_ms)
: bin_ms_(bin_ms),
  bins_(static_cast<std::size_t>(std::ceil(range_ms / bin_ms)) + 1, 0)
{
}

void HistogramStats::add(double ms, double slow_ms)
{
  const double v = std::max(ms, 0.0);
  const auto i = std::min(static_cast<std::size_t>(v / bin_ms_), bins_.size() - 1);
  ++bins_[i];
  ++n_;
  max_ = std::max(max_, ms);
  if (ms > slow_ms) {
    ++over_slow_;
  }
}

double HistogramStats::percentile(double p) const
{
  const std::size_t k = nearestRank(p, n_);
  std::size_t seen = 0;
  for (std::size_t i = 0; i < bins_.size(); ++i) {
    seen += bins_[i];
    if (seen >= k) {
      // 마지막 칸(범위 넘김)은 위 끝이 없으므로 최대값
      if (i + 1 == bins_.size()) {
        return max_;
      }
      return std::min(static_cast<double>(i + 1) * bin_ms_, max_);
    }
  }
  return max_;
}

Summary HistogramStats::summarize() const
{
  Summary s;
  s.n = n_;
  s.max = max_;
  s.over_slow = over_slow_;
  if (n_ > 0) {
    s.p50 = percentile(0.50);
    s.p95 = percentile(0.95);
  }
  return s;
}

void HistogramStats::clear()
{
  std::fill(bins_.begin(), bins_.end(), 0);
  n_ = 0;
  max_ = 0.0;
  over_slow_ = 0;
}

// ---- 줄 ----

std::string formatSummary(
  const std::string & tag, const std::string & name, const Summary & s,
  const std::string & span_key, double span_s, double slow_ms)
{
  char buf[256];
  std::snprintf(buf, sizeof(buf),
    "%s %s: n=%zu p50=%.2f p95=%.2f max=%.2f over_slow=%zu %s=%.1f slow_ms=%.1f",
    tag.c_str(), name.c_str(), s.n, s.p50, s.p95, s.max, s.over_slow, span_key.c_str(), span_s,
    slow_ms);
  return std::string(buf);
}

}  // namespace pode_timing_shim
