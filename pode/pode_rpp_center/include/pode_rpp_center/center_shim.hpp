// CenterShim: 좁은 통로에서 라이다로 잰 가운데 선에 맞춰 안쪽 controller(RPP)의 경로를 옮긴다.
// AMCL이 틀려도 벽 사이 가운데로 간다. 양쪽 벽이 안 보이면 경로를 그대로 넘긴다.
#ifndef PODE_RPP_CENTER__CENTER_SHIM_HPP_
#define PODE_RPP_CENTER__CENTER_SHIM_HPP_

#include <cstddef>
#include <memory>
#include <mutex>
#include <string>

#include "geometry_msgs/msg/pose_stamped.hpp"
#include "geometry_msgs/msg/twist.hpp"
#include "geometry_msgs/msg/twist_stamped.hpp"
#include "geometry_msgs/msg/vector3_stamped.hpp"
#include "nav2_core/controller.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "nav_msgs/msg/path.hpp"
#include "pluginlib/class_loader.hpp"
#include "pode_rpp_center/corridor.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_publisher.hpp"
#include "sensor_msgs/msg/laser_scan.hpp"
#include "tf2/LinearMath/Transform.h"

namespace pode_rpp_center
{

class CenterShim : public nav2_core::Controller
{
public:
  CenterShim();
  ~CenterShim() override = default;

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

  // 라이다 한 장(구독 콜백과 시험이 부른다)
  void onScan(sensor_msgs::msg::LaserScan::ConstSharedPtr scan);

  double usedSide() const {return side_;}
  double usedAngle() const {return angle_;}

protected:
  virtual nav2_core::Controller::Ptr createInner(const std::string & type);

  // frame 틀에서 본 child의 자리. 못 구하면 거짓
  bool lookup(
    const std::string & frame, const std::string & child, const rclcpp::Time & t,
    tf2::Transform & out) const;
  // 새 라이다가 있으면 odom 틀의 가운데 선을 고친다
  void measure(const rclcpp::Time & now);
  // 옮긴 경로를 안쪽에 넘긴다
  void steer(const geometry_msgs::msg::PoseStamped & pose);
  void restore();
  void endCorridor();

  std::string plugin_name_;
  rclcpp::Logger logger_{rclcpp::get_logger("CenterShim")};
  rclcpp::Clock::SharedPtr clock_;
  pluginlib::ClassLoader<nav2_core::Controller> loader_;
  nav2_core::Controller::Ptr inner_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::string odom_frame_, base_frame_;

  // ---- 설정 ----
  CorridorParams corridor_;
  double max_side_{0.08};  // 이보다 큰 어긋남은 믿지 않는다 (m)
  double max_angle_{0.26};  // (rad)
  double side_rate_{0.04};  // 고침 값이 바뀌는 빠르기 (m/s)
  double angle_rate_{0.4};  // (rad/s)
  double fade_m_{0.25};  // 벽이 안 보인 뒤 고침을 0으로 줄이는 거리 (m)
  double keep_s_{0.35};  // 이만큼 새 선이 없으면 벽을 잃은 것으로 본다 (s)
  int confirm_{3};  // 잇달아 이만큼 잰 뒤부터 쓴다

  // ---- 라이다와 가운데 선(odom 틀) ----
  std::mutex scan_mutex_;
  sensor_msgs::msg::LaserScan::ConstSharedPtr scan_;
  rclcpp::Subscription<sensor_msgs::msg::LaserScan>::SharedPtr sub_;
  rclcpp_lifecycle::LifecyclePublisher<geometry_msgs::msg::Vector3Stamped>::SharedPtr pub_;
  bool line_ok_{false};
  int seen_{0};
  double line_x_{0.0}, line_y_{0.0}, line_yaw_{0.0}, line_width_{0.0};
  rclcpp::Time line_time_{0, 0, RCL_ROS_TIME};

  // ---- 경로와 지금 쓰는 고침 ----
  nav_msgs::msg::Path plan_;
  std::size_t at_{0};  // 경로에서 로봇에 가장 가까운 점
  bool fresh_plan_{false};  // 새 경로를 받고 아직 방향을 견주지 않음
  double path_yaw_{0.0};  // 마지막으로 본 로봇 옆 경로 방향 (odom 틀)
  bool moved_{false};  // 안쪽이 옮긴 경로를 들고 있는가
  double side_{0.0}, angle_{0.0};
  double fade_side_{0.0}, fade_angle_{0.0}, gone_m_{0.0};
  bool fading_{false};
  bool have_last_{false};
  double last_x_{0.0}, last_y_{0.0};
  rclcpp::Time last_time_{0, 0, RCL_ROS_TIME};

  // ---- 통로 한 번의 기록 ----
  bool in_corridor_{false};
  int used_{0}, refused_{0};
  double top_side_{0.0}, top_angle_{0.0};
};

}  // namespace pode_rpp_center

#endif  // PODE_RPP_CENTER__CENTER_SHIM_HPP_
