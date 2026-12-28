// DelayCompShim: 안쪽 controller에 반응 지연만큼 앞당긴 자세 · 속도를 넘긴다
#ifndef PODE_DELAY_COMP__DELAY_COMP_SHIM_HPP_
#define PODE_DELAY_COMP__DELAY_COMP_SHIM_HPP_

#include <atomic>
#include <chrono>
#include <cstddef>
#include <memory>
#include <mutex>
#include <string>

#include "geometry_msgs/msg/pose_stamped.hpp"
#include "geometry_msgs/msg/twist.hpp"
#include "geometry_msgs/msg/twist_stamped.hpp"
#include "nav2_core/controller.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "nav_msgs/msg/odometry.hpp"
#include "pluginlib/class_loader.hpp"
#include "pode_delay_comp/delay_predictor.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_publisher.hpp"

namespace pode_delay_comp
{

class DelayCompShim : public nav2_core::Controller
{
public:
  using Clock = std::chrono::steady_clock;

  DelayCompShim();
  ~DelayCompShim() override = default;

  void configure(
    const rclcpp_lifecycle::LifecycleNode::WeakPtr & parent, std::string name,
    std::shared_ptr<tf2_ros::Buffer> tf,
    std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros) override;
  void cleanup() override;
  void activate() override;
  void deactivate() override;
  void setPlan(const nav_msgs::msg::Path & path) override;
  geometry_msgs::msg::TwistStamped computeVelocityCommands(
    const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
    nav2_core::GoalChecker * goal_checker) override;
  bool cancel() override;
  void setSpeedLimit(const double & speed_limit, const bool & percentage) override;
  void reset() override;

protected:
  // 감쌀 controller를 만든다(시험에서 가짜로 바꿔 끼운다)
  virtual nav2_core::Controller::Ptr createInner(const std::string & type);
  // 노드 시계, 초(시험에서 고정값으로 바꾼다)
  virtual double nowSec();
  // 보낸 명령 하나를 받은 시각으로 기록한다
  void onCmd(double v, double w);
  // 요약 줄을 summary_level 수준으로 남긴다
  void logSummary(const std::string & line);
  // 정착: 발자국 비용(costmap 틀). costmap이 없으면 LETHAL, 모름은 추적할 때만 그대로(시험에서 바꾼다)
  virtual double footprintCost(double x, double y, double yaw);
  // 정착: (x, y)에서 yaw_from부터 yaw_to까지 0.05 rad 이하 간격으로 돌려 보아 걸리지 않으면 참
  bool sweepFree(double x, double y, double yaw_from, double yaw_to);
  // 정착: 지연 동안의 예측 궤적(s0 → r.state)과 그 뒤 남은 회전을 발자국으로 보아 걸리지 않으면 참
  bool settleSweepFree(const State & s0, const Prediction & r, double w_cmd);
  // 정착 판단과 명령(정착을 켰을 때만 부른다). 정착 명령을 내면 참이고 out을 바꾼다
  bool settleStep(
    double now, const State & s_now, const Prediction & r,
    geometry_msgs::msg::TwistStamped & out);
  // 정착 판단 앞부분: 넘김이면 정착을 시작한다(안쪽을 부르기 전에)
  void settleBegin(double now, double w_pred);
  void settleFinish(double now, double w_pred, bool timeout, bool blocked);
  // 정착을 끝내고 이 시각까지 받은 명령으로는 시작하지 않는다(reset · cancel)
  void settleStop();
  // 정착: 이 shim이 돌려준 명령을 남긴다(다음 주기 넘김 판단용)
  void settleNoteOut(const geometry_msgs::msg::TwistStamped & out);
  // 도착: s에서 (v, w)로 t초 굴린 자리들(1 cm · 0.05 rad 이하 간격)이 걸리지 않으면 참
  bool rollFree(const State & s, double v, double w, double t);
  // 도착 단계 판단과 명령. 도착 명령을 내면 참이고 out을 바꾼다
  bool arriveStep(
    double now, const State & s, const std::string & frame,
    geometry_msgs::msg::TwistStamped & out);
  // 도착 단계 한 주기(켰을 때만 부른다): 정착 명령을 낸 주기는 건너뛰고, 돌려줄 w를 남긴다
  void arriveCycle(
    bool settled, double now, const State & s, const std::string & frame,
    geometry_msgs::msg::TwistStamped & out);

  std::string plugin_name_;
  rclcpp::Logger logger_{rclcpp::get_logger("DelayCompShim")};
  rclcpp::Clock::SharedPtr clock_;
  rclcpp::Clock steady_ros_clock_{RCL_STEADY_TIME};  // 경고 간격용
  pluginlib::ClassLoader<nav2_core::Controller> loader_;
  nav2_core::Controller::Ptr inner_;
  bool enabled_{false};
  bool summary_warn_{false};

  // 명령 기록(구독 콜백과 계산 스레드가 달라 잠근다)
  std::mutex hist_mutex_;
  DelayPredictor predictor_;
  std::size_t cmd_count_{0};  // 받은 명령 수(정착이 자기 출력 뒤 다른 명령이 끼었는지 본다)

  rclcpp::Subscription<geometry_msgs::msg::Twist>::SharedPtr twist_sub_;
  rclcpp::Subscription<geometry_msgs::msg::TwistStamped>::SharedPtr stamped_sub_;
  rclcpp_lifecycle::LifecyclePublisher<nav_msgs::msg::Odometry>::SharedPtr pred_pub_;

  // 요약 줄 통계
  std::mutex stats_mutex_;
  std::size_t calls_{0};
  std::size_t predicted_{0};
  std::size_t unknown_{0};
  std::size_t stamp_bad_{0};
  std::size_t predict_runs_{0};
  double horizon_s_sum_{0.0};
  double dyaw_abs_sum_{0.0};
  double predict_us_sum_{0.0};
  double predict_us_max_{0.0};
  std::size_t predict_over_500us_{0};
  std::string last_summary_line_;

  // 넘김 정착. 상태는 계산 스레드에서만 쓴다
  struct Settle
  {
    bool enabled{false};
    double w_thresh{0.3};
    double max_s{0.4};
    double decel{2.0};
    double gap_s{0.075};
    double dt{0.05};
  } settle_;
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  bool have_last_call_{false};
  double last_call_{0.0};
  double reset_time_{-1e300};
  bool settling_{false};
  bool settle_first_{false};  // 넘김으로 본 뒤 아직 정착 명령을 내지 않았다
  double settle_start_{0.0};
  double settle_w_prev_{0.0};
  // 이 shim이 직전에 돌려준 명령과 그때까지 받은 명령 수(정착을 켰을 때만 남긴다).
  // 그 뒤 받은 명령이 없거나, 하나뿐이고 그것이 자기 출력과 같으면 넘김이 아니다
  bool have_out_{false};
  double out_v_{0.0};
  double out_w_{0.0};
  std::size_t out_count_{0};
  std::size_t handoffs_{0};
  std::size_t settles_{0};
  std::size_t timeouts_{0};
  std::size_t blocked_{0};
  std::size_t settle_done_{0};
  double wait_sum_{0.0};
  double wait_max_{0.0};
  double w_start_sum_{0.0};
  double w_end_sum_{0.0};
  std::string last_settle_line_;

  // 도착 단계. 상태는 계산 스레드에서만 쓴다
  struct Arrive
  {
    bool enabled{false};
    double dist_m{0.15};
    double min_v{0.08};
    double scale_dist_m{0.10};
    double rotate_min_angle{0.7};
    double rotate_w{1.0};
    double max_angular_accel{3.2};
    double check_s{0.5};
    double vx_max{0.12};
    double wz_max{1.0};
    double transform_tolerance{0.1};
    double dt{0.05};
  } arrive_;
  bool have_goal_{false};
  geometry_msgs::msg::PoseStamped goal_;
  bool arrive_in_{false};  // 직전 주기가 도착 거리 안이었다
  bool have_w_prev_{false};
  double w_prev_{0.0};  // 직전 주기에 돌려준 w(가속 자르기용)
  double w_prev_t_{0.0};
  std::atomic<double> arrive_v_cap_{0.0};  // 속도 한계(0 = 없음)
  std::size_t arrive_entries_{0};
  std::size_t arrive_cycles_{0};
  std::size_t rotate_cycles_{0};
  std::size_t arrive_blocked_{0};
  std::string last_arrive_line_;
};

}  // namespace pode_delay_comp

#endif  // PODE_DELAY_COMP__DELAY_COMP_SHIM_HPP_
