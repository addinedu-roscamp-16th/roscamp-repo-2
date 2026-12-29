// TimingShim: 다른 controller를 품고 computeVelocityCommands 한 번의 시간을 잰다
#ifndef PODE_TIMING_SHIM__TIMING_SHIM_HPP_
#define PODE_TIMING_SHIM__TIMING_SHIM_HPP_

#include <chrono>
#include <memory>
#include <mutex>
#include <string>

#include "nav2_core/controller.hpp"
#include "pluginlib/class_loader.hpp"
#include "pode_timing_shim/timing_stats.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_publisher.hpp"
#include "std_msgs/msg/float32.hpp"

namespace pode_timing_shim
{

class TimingShim : public nav2_core::Controller
{
public:
  using Clock = std::chrono::steady_clock;

  TimingShim();
  ~TimingShim() override = default;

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
  virtual nav2_core::Controller::Ptr createTimed(const std::string & type);
  // 한 호출을 기록하고, 창이 찼으면 요약 줄을 남긴다
  void record(Clock::time_point start, Clock::time_point end);
  // 요약 줄을 summary_level 수준으로 남긴다
  void logSummary(const std::string & line);

  std::string plugin_name_;
  rclcpp::Logger logger_{rclcpp::get_logger("TimingShim")};
  pluginlib::ClassLoader<nav2_core::Controller> loader_;
  nav2_core::Controller::Ptr timed_;
  rclcpp_lifecycle::LifecyclePublisher<std_msgs::msg::Float32>::SharedPtr compute_pub_;

  // 파라미터
  double summary_period_s_{10.0};
  double slow_ms_{50.0};
  bool summary_warn_{false};  // summary_level "warn": 실물 launch의 log_level warn에서도 남게

  // 통계(compute와 deactivate가 다른 스레드일 수 있어 잠근다)
  std::mutex stats_mutex_;
  WindowStats window_;
  HistogramStats total_;
  Clock::time_point window_start_;
  Clock::time_point first_call_;
  Clock::time_point last_call_;
  std::string last_window_line_;
  std::string last_total_line_;
};

}  // namespace pode_timing_shim

#endif  // PODE_TIMING_SHIM__TIMING_SHIM_HPP_
