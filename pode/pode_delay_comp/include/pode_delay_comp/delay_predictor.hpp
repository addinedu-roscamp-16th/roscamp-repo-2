// DelayPredictor: 보낸 명령 기록으로 지연 d 뒤 1차 응답(τ)을 굴려 앞날 자세 · 속도를 낸다(ROS 없음)
#ifndef PODE_DELAY_COMP__DELAY_PREDICTOR_HPP_
#define PODE_DELAY_COMP__DELAY_PREDICTOR_HPP_

#include <cstddef>
#include <deque>

namespace pode_delay_comp
{

// 보낸 명령 하나(t: 받은 시각, 초)
struct Cmd
{
  double t{0.0};
  double v{0.0};
  double w{0.0};
};

// 평면 자세와 속도
struct State
{
  double x{0.0};
  double y{0.0};
  double yaw{0.0};
  double v{0.0};
  double w{0.0};
};

struct Prediction
{
  State state;
  double t0{0.0};
  double t1{0.0};
  bool unknown{false};  // 모르는 조각이 하나라도 있었다
  bool stamp_bad{false};  // 나이를 쓰는데 머리 시각이 0이거나 미래라 나이 0으로 뒀다
};

class DelayPredictor
{
public:
  struct Params
  {
    double delay_s{0.055};
    double tau_s{0.065};
    bool use_stamp_age{true};
    double age_max_s{0.1};
    double cmd_hold_s{0.2};
    double history_s{1.0};
  };

  // x · y 적분 토막의 최대 길이
  static constexpr double kStepS = 0.005;

  DelayPredictor() = default;
  explicit DelayPredictor(const Params & p)
  : p_(p) {}

  const Params & params() const {return p_;}

  // 기록 넣기(시각 순서로 끼운다)
  void add(double t, double v, double w);
  // now − history_s보다 오래된 기록을 지운다
  void prune(double now);
  void clear() {hist_.clear();}
  std::size_t size() const {return hist_.size();}

  // 조회: 시각 t에 먹히는 명령. 모르면 false
  bool commandAt(double t, Cmd & out) const;
  // 가장 늦게 받은 기록. 없으면 false
  bool last(Cmd & out) const
  {
    if (hist_.empty()) {
      return false;
    }
    out = hist_.back();
    return true;
  }

  // [t0, t1] 예측. t1 <= t0이면 입력 그대로
  Prediction predict(const State & s0, double t0, double t1) const;
  // 자세 머리 시각과 now로 t0 · t1을 정해 예측한다
  Prediction predictAt(const State & s0, double now, double pose_stamp) const;

private:
  Params p_;
  std::deque<Cmd> hist_;
};

}  // namespace pode_delay_comp

#endif  // PODE_DELAY_COMP__DELAY_PREDICTOR_HPP_
