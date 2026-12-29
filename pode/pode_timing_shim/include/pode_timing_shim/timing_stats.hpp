// 호출 시간 통계: 창(정확한 백분위)과 누적(0.1 ms 칸 히스토그램)
#ifndef PODE_TIMING_SHIM__TIMING_STATS_HPP_
#define PODE_TIMING_SHIM__TIMING_STATS_HPP_

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

namespace pode_timing_shim
{

// 요약 값. 백분위는 nearest-rank(정렬해 ceil(p*n)번째 값)
struct Summary
{
  std::size_t n{0};
  double p50{0.0};
  double p95{0.0};
  double max{0.0};
  std::size_t over_slow{0};  // slow_ms보다 오래 걸린 호출 수
};

// nearest-rank 순번(1부터): ceil(p*n), [1, n]으로 자른다
std::size_t nearestRank(double p, std::size_t n);

// 창 통계: 표본을 그대로 모은다. reserve한 만큼은 add에서 메모리를 잡지 않는다
class WindowStats
{
public:
  void reserve(std::size_t capacity);
  void add(double ms, double slow_ms);
  // 정렬용 사본을 쓰므로 표본은 그대로 남는다
  Summary summarize();
  void clear();
  std::size_t count() const {return samples_.size();}

private:
  std::vector<double> samples_;
  std::vector<double> scratch_;
  double max_{0.0};
  std::size_t over_slow_{0};
};

// 누적 통계: 고정 칸 히스토그램. 백분위는 그 순번이 든 칸의 위 끝값(최대값을 넘지 않게)
class HistogramStats
{
public:
  explicit HistogramStats(double bin_ms = 0.1, double range_ms = 2000.0);
  void add(double ms, double slow_ms);
  Summary summarize() const;
  void clear();
  std::size_t count() const {return n_;}

private:
  double percentile(double p) const;

  double bin_ms_;
  std::vector<std::uint32_t> bins_;  // 마지막 칸은 범위를 넘은 값 모두
  std::size_t n_{0};
  double max_{0.0};
  std::size_t over_slow_{0};
};

// 기계가 읽는 요약 줄
// 예: "timing FollowPathMPPI: n=200 p50=12.30 p95=20.10 max=31.00 over_slow=0 window_s=10.0 slow_ms=50.0"
// (창 줄에는 플러그인이 끝에 " total_n=<configure 이후 누적 호출 수>"를 더한다)
std::string formatSummary(
  const std::string & tag, const std::string & name, const Summary & s,
  const std::string & span_key, double span_s, double slow_ms);

}  // namespace pode_timing_shim

#endif  // PODE_TIMING_SHIM__TIMING_STATS_HPP_
