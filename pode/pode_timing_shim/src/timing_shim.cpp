#include "pode_timing_shim/timing_shim.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

#include "nav2_util/node_utils.hpp"
#include "pluginlib/class_list_macros.hpp"

namespace pode_timing_shim
{

using nav2_util::declare_parameter_if_not_declared;
using rclcpp::ParameterValue;

namespace
{
// 창 표본을 미리 잡아 둘 크기: 1 kHz로 한 창, [1024, 65536]
std::size_t windowCapacity(double period_s)
{
  const double n = std::ceil(std::max(period_s, 0.0) * 1000.0);
  return static_cast<std::size_t>(std::clamp(n, 1024.0, 65536.0));
}

double seconds(TimingShim::Clock::duration d)
{
  return std::chrono::duration<double>(d).count();
}
}  // namespace

TimingShim::TimingShim()
: loader_("nav2_core", "nav2_core::Controller")
{
}

nav2_core::Controller::Ptr TimingShim::createTimed(const std::string & type)
{
  return loader_.createSharedInstance(type);
}

// ---- 수명 주기 ----

void TimingShim::configure(
  const rclcpp_lifecycle::LifecycleNode::WeakPtr & parent, std::string name,
  std::shared_ptr<tf2_ros::Buffer> tf,
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros)
{
  auto node = parent.lock();
  if (!node) {
    throw std::runtime_error("TimingShim: unable to lock node");
  }
  plugin_name_ = name;
  logger_ = node->get_logger();

  // primary_controller가 아닌 이름: RotationShim 안에서 같은 이름으로 configure되기 때문
  declare_parameter_if_not_declared(node, name + ".timed_controller", ParameterValue(std::string("")));
  declare_parameter_if_not_declared(node, name + ".summary_period_s", ParameterValue(10.0));
  declare_parameter_if_not_declared(node, name + ".slow_ms", ParameterValue(50.0));
  declare_parameter_if_not_declared(node, name + ".summary_level", ParameterValue(std::string("info")));
  const std::string timed_type = node->get_parameter(name + ".timed_controller").as_string();
  summary_period_s_ = node->get_parameter(name + ".summary_period_s").as_double();
  slow_ms_ = node->get_parameter(name + ".slow_ms").as_double();
  const std::string level = node->get_parameter(name + ".summary_level").as_string();
  if (level != "info" && level != "warn") {
    throw std::runtime_error("TimingShim " + name + ": summary_level must be info or warn, got " +
            level);
  }
  summary_warn_ = level == "warn";
  if (timed_type.empty()) {
    throw std::runtime_error("TimingShim " + name + ": parameter timed_controller is required");
  }
  if (timed_type == "pode_timing_shim::TimingShim") {
    throw std::runtime_error("TimingShim " + name + ": timed_controller must not be TimingShim");
  }

  // 품은 controller는 같은 이름으로: 그 파라미터를 그대로 읽는다
  timed_ = createTimed(timed_type);
  timed_->configure(parent, name, tf, costmap_ros);

  {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    window_.reserve(windowCapacity(summary_period_s_));
    window_.clear();
    total_.clear();
  }
  compute_pub_ = node->create_publisher<std_msgs::msg::Float32>(name + "/compute_ms", 10);

  RCLCPP_INFO(logger_, "%s: timing %s (summary every %.1f s at %s, slow %.1f ms)",
    name.c_str(), timed_type.c_str(), summary_period_s_, level.c_str(), slow_ms_);
}

void TimingShim::cleanup()
{
  if (timed_) {
    timed_->cleanup();
  }
  timed_.reset();
  compute_pub_.reset();
}

void TimingShim::activate()
{
  timed_->activate();
  compute_pub_->on_activate();
  std::lock_guard<std::mutex> lock(stats_mutex_);
  window_.clear();
  window_start_ = Clock::now();
}

void TimingShim::deactivate()
{
  timed_->deactivate();
  compute_pub_->on_deactivate();
  std::lock_guard<std::mutex> lock(stats_mutex_);
  const double span = total_.count() > 0 ? seconds(last_call_ - first_call_) : 0.0;
  last_total_line_ = formatSummary("timing_total", plugin_name_, total_.summarize(), "span_s",
      span, slow_ms_);
  logSummary(last_total_line_);
}

// ---- 넘기기 ----

void TimingShim::setPlan(const nav_msgs::msg::Path & path)
{
  timed_->setPlan(path);
}

geometry_msgs::msg::TwistStamped TimingShim::computeVelocityCommands(
  const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
  nav2_core::GoalChecker * goal_checker)
{
  const auto start = Clock::now();
  geometry_msgs::msg::TwistStamped cmd;
  try {
    cmd = timed_->computeVelocityCommands(pose, velocity, goal_checker);
  } catch (...) {
    // 실패한 호출도 시간은 남기고, 예외는 그대로 위로
    record(start, Clock::now());
    throw;
  }
  record(start, Clock::now());
  return cmd;
}

bool TimingShim::cancel()
{
  return timed_->cancel();
}

void TimingShim::setSpeedLimit(const double & speed_limit, const bool & percentage)
{
  timed_->setSpeedLimit(speed_limit, percentage);
}

void TimingShim::reset()
{
  timed_->reset();
}

// ---- 기록 ----

void TimingShim::record(Clock::time_point start, Clock::time_point end)
{
  const double ms = std::chrono::duration<double, std::milli>(end - start).count();
  if (compute_pub_ && compute_pub_->is_activated()) {
    std_msgs::msg::Float32 msg;
    msg.data = static_cast<float>(ms);
    compute_pub_->publish(msg);
  }

  std::lock_guard<std::mutex> lock(stats_mutex_);
  if (total_.count() == 0) {
    first_call_ = start;
  }
  last_call_ = end;
  window_.add(ms, slow_ms_);
  total_.add(ms, slow_ms_);

  // 타이머 없이 호출 때 창이 찼는지 본다
  const double window_s = seconds(end - window_start_);
  if (window_s >= summary_period_s_) {
    // total_n(configure 이후 누적 호출 수)으로 분석이 실행 경계를 잡는다
    last_window_line_ = formatSummary("timing", plugin_name_, window_.summarize(), "window_s",
        window_s, slow_ms_) + " total_n=" + std::to_string(total_.count());
    logSummary(last_window_line_);
    window_.clear();
    window_start_ = end;
  }
}

void TimingShim::logSummary(const std::string & line)
{
  if (summary_warn_) {
    RCLCPP_WARN(logger_, "%s", line.c_str());
  } else {
    RCLCPP_INFO(logger_, "%s", line.c_str());
  }
}

}  // namespace pode_timing_shim

PLUGINLIB_EXPORT_CLASS(pode_timing_shim::TimingShim, nav2_core::Controller)
