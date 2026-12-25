// scan에서 트레이 기둥을 지워 scan_no_tray로 낸다. 두 costmap의 장애물 층이 읽는다.
#include <cmath>
#include <optional>
#include <stdexcept>
#include <string>
#include <utility>

#include "pode_tray_filter/tray.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_components/register_node_macro.hpp"
#include "sensor_msgs/msg/laser_scan.hpp"
#include "tf2/buffer_core.h"
#include "tf2/exceptions.h"
#include "tf2_msgs/msg/tf_message.hpp"

namespace pode_tray_filter
{

using sensor_msgs::msg::LaserScan;
using tf2_msgs::msg::TFMessage;

class TrayFilterNode : public rclcpp::Node
{
public:
  explicit TrayFilterNode(const rclcpp::NodeOptions & options)
  : Node("tray_filter", options), base_(declare_parameter("base_frame", "base_footprint"))
  {
    const double from = declare_parameter("tray_from_deg", 130.0);
    const double to = declare_parameter("tray_to_deg", 170.0);
    const double reach = declare_parameter("tray_reach_m", 0.09);
    if (!(from >= 0.0 && from < to && to <= 180.0) || !(reach > 0.0 && reach <= 0.12)) {
      throw std::invalid_argument(
              "tray_from_deg < tray_to_deg within 0..180 and tray_reach_m within 0..0.12");
    }
    tray_ = {from * M_PI / 180.0, to * M_PI / 180.0, reach};
    pub_ = create_publisher<LaserScan>("scan_no_tray", rclcpp::SensorDataQoS().reliable());
    static_sub_ = create_subscription<TFMessage>(
      "tf_static", rclcpp::QoS(100).transient_local(), [this](TFMessage::ConstSharedPtr m) {
        for (const auto & t : m->transforms) {static_.setTransform(t, "tf_static", true);}
        mount_yaw_.reset();
      });
    scan_sub_ = create_subscription<LaserScan>(
      "scan", rclcpp::SensorDataQoS(), [this](LaserScan::UniquePtr m) {onScan(std::move(m));});
  }

private:
  void onScan(LaserScan::UniquePtr m)
  {
    // 라이다가 달린 방향을 모르면 받은 대로 낸다(장애물을 못 보는 것보다 낫다)
    if (findMount(m->header.frame_id)) {
      dropTray(m->ranges, m->angle_min, m->angle_increment, *mount_yaw_, tray_);
    }
    pub_->publish(std::move(m));
  }

  bool findMount(const std::string & frame)
  {
    if (mount_yaw_ && mount_frame_ == frame) {return true;}
    try {
      const auto q = static_.lookupTransform(base_, frame, tf2::TimePointZero).transform.rotation;
      mount_yaw_ = std::atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z));
      mount_frame_ = frame;
      return true;
    } catch (const tf2::TransformException & e) {
      RCLCPP_WARN_THROTTLE(
        get_logger(), *get_clock(), 5000, "scan passed on with the tray posts: %s", e.what());
      return false;
    }
  }

  std::string base_, mount_frame_;
  Tray tray_{};
  std::optional<double> mount_yaw_;
  tf2::BufferCore static_;
  rclcpp::Publisher<LaserScan>::SharedPtr pub_;
  rclcpp::Subscription<TFMessage>::SharedPtr static_sub_;
  rclcpp::Subscription<LaserScan>::SharedPtr scan_sub_;
};

}  // namespace pode_tray_filter

RCLCPP_COMPONENTS_REGISTER_NODE(pode_tray_filter::TrayFilterNode)
