// TurnBandShim: 길과 어긋난 각이 29 ~ 75°일 때 서서 돌지 않고 감속하며 돈다
#ifndef PODE_TURN_BAND__TURN_BAND_SHIM_HPP_
#define PODE_TURN_BAND__TURN_BAND_SHIM_HPP_

#include <atomic>
#include <cstddef>
#include <limits>
#include <memory>
#include <mutex>
#include <string>
#include <vector>

#include "geometry_msgs/msg/point.hpp"
#include "geometry_msgs/msg/pose_stamped.hpp"
#include "geometry_msgs/msg/twist.hpp"
#include "geometry_msgs/msg/twist_stamped.hpp"
#include "nav2_core/controller.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "nav_msgs/msg/path.hpp"
#include "pluginlib/class_loader.hpp"
#include "rclcpp/rclcpp.hpp"

namespace pode_turn_band
{

class TurnBandShim : public nav2_core::Controller
{
public:
  struct Params
  {
    double min_rad{0.0};
    double max_rad{0.0};
    double v_max{0.12};
    double v_min{0.03};
    double shape{1.0};  // 곡선 지수 p: v = v_min + (v_max - v_min)(1 - t)^p, 1이면 직선
    double knee_rad{0.0};  // 꺾인 직선: 0이면 끔. 켜면 min → knee에서 v_max → knee_v, knee → max에서 knee_v → v_min
    double knee_v{std::numeric_limits<double>::quiet_NaN()};
    double w{1.0};
    double check_s{1.0};
    double goal_dist_m{0.2};
    double sampling_m{0.15};
    double max_angular_accel{3.2};
    double dt{0.05};
  };

  TurnBandShim();
  ~TurnBandShim() override = default;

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

  // 구간 속도: |a|(rad)가 [min, max] 안이면 v, 밖이면 음수. t = (|a| - min) / (max - min)일 때
  // v = v_min + (v_max - v_min)(1 - t)^shape. shape 1이면 지금까지의 직선식을 그대로 쓴다(출력이 비트까지 같음)
  // knee_rad > 0이면 꺾인 직선(shape는 1만): min → knee에서 v_max → knee_v, knee → max에서 knee_v → v_min
  static double bandSpeed(const Params & p, double abs_angle);

protected:
  // 감쌀 controller를 만든다(시험에서 가짜로 바꿔 끼운다)
  virtual nav2_core::Controller::Ptr createInner(const std::string & type);
  // 몸 직사각형의 테두리 비용(local costmap 틀). costmap이 없으면 LETHAL(시험에서 바꾼다)
  virtual double footprintCost(double x, double y, double yaw);
  // 경로 점을 frame으로 옮긴다(같은 틀이면 그대로)
  bool toFrame(
    const geometry_msgs::msg::PoseStamped & in, const std::string & frame,
    geometry_msgs::msg::PoseStamped & out);
  // (v, w)로 굴린 원호가 닿지 않는가: check_s 또는 길 쪽으로 돈 각이 turn(부호 있는 각)에 닿을 때까지
  bool arcFree(double x, double y, double yaw, double v, double w, double turn);
  // 구간 명령을 정했으면 참과 (v, w)
  bool bandCommand(
    const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
    double & v, double & w);
  void logSummary(const std::string & line);

  std::string plugin_name_;
  rclcpp::Logger logger_{rclcpp::get_logger("TurnBandShim")};
  pluginlib::ClassLoader<nav2_core::Controller> loader_;
  nav2_core::Controller::Ptr inner_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros_;
  std::vector<geometry_msgs::msg::Point> body_;

  bool enabled_{false};
  bool summary_warn_{false};
  Params p_;
  double transform_tolerance_{0.1};
  std::atomic<double> v_cap_{0.0};  // setSpeedLimit 한계, 0 = 없음(속도 한계 콜백은 다른 스레드)
  nav_msgs::msg::Path plan_;

  // 통계(compute와 deactivate가 다른 스레드일 수 있어 잠근다)
  std::mutex stats_mutex_;
  std::size_t calls_{0}, band_{0}, slowed_{0}, rotate_{0}, blocked_{0}, goal_skip_{0};
  std::string last_summary_line_;
};

}  // namespace pode_turn_band

#endif  // PODE_TURN_BAND__TURN_BAND_SHIM_HPP_
