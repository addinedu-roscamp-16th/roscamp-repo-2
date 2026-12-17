#include "pode_pose_relay/pose_relay_node.hpp"

#include <chrono>
#include <cmath>
#include <stdexcept>
#include <string_view>

#include "rclcpp_components/register_node_macro.hpp"

namespace pode_pose_relay
{

namespace
{
// tf2처럼 프레임 이름 앞의 '/'는 무시한다
bool sameFrame(std::string_view a, std::string_view b)
{
  if (!a.empty() && a.front() == '/') {a.remove_prefix(1);}
  if (!b.empty() && b.front() == '/') {b.remove_prefix(1);}
  return a == b;
}
}  // namespace

PoseRelayNode::PoseRelayNode(const rclcpp::NodeOptions & options)
: Node("pose_relay", options)
{
  map_frame_ = declare_parameter("map_frame", "map");
  odom_frame_ = declare_parameter("odom_frame", "odom");
  base_frame_ = declare_parameter("base_frame", "base_footprint");
  const auto odom_topic = declare_parameter("odom_topic", "odom");
  addOutput(fast_, "pose_relay", "rate_hz", 20.0);
  addOutput(slow_, "pose_relay_slow", "slow_rate_hz", 10.0);
  // tf2_ros의 TransformListener와 같은 QoS
  tf_sub_ = create_subscription<tf2_msgs::msg::TFMessage>(
    "/tf", rclcpp::QoS(100), [this](const tf2_msgs::msg::TFMessage & msg) {onTf(msg);});
  odom_sub_ = create_subscription<nav_msgs::msg::Odometry>(
    odom_topic, rclcpp::SensorDataQoS(),
    [this](const nav_msgs::msg::Odometry & msg) {onOdom(msg);});
}

void PoseRelayNode::addOutput(
  Output & out, const std::string & topic, const std::string & rate_param, double default_hz)
{
  const double hz = declare_parameter(rate_param, default_hz);
  if (!std::isfinite(hz) || hz <= 0.0) {
    throw std::invalid_argument(
            rate_param + " must be finite and > 0, got " + std::to_string(hz));
  }
  out.pub = create_publisher<msg::PoseRelay>(topic, rclcpp::QoS(1));
  out.timer = create_wall_timer(
    std::chrono::duration<double>(1.0 / hz), [this, &out] {publish(out);});
}

void PoseRelayNode::onTf(const tf2_msgs::msg::TFMessage & msg)
{
  for (const auto & t : msg.transforms) {
    if (sameFrame(t.header.frame_id, map_frame_) && sameFrame(t.child_frame_id, odom_frame_)) {
      last_.map_to_odom = t;
      have_map_to_odom_ = true;
    } else if (
      sameFrame(t.header.frame_id, odom_frame_) && sameFrame(t.child_frame_id, base_frame_))
    {
      last_.odom_to_base = t;
      have_odom_to_base_ = true;
    } else {
      continue;
    }
    fast_.fresh = slow_.fresh = true;
  }
}

void PoseRelayNode::onOdom(const nav_msgs::msg::Odometry & msg)
{
  last_.twist = msg.twist.twist;
  fast_.fresh = slow_.fresh = true;
}

void PoseRelayNode::publish(Output & out)
{
  // 새 입력이 없으면 내지 않는다: 입력이 끊기면 받는 쪽의 자세도 낡아야 한다
  if (!out.fresh || !have_map_to_odom_ || !have_odom_to_base_) {
    return;
  }
  out.fresh = false;
  out.pub->publish(last_);
}

}  // namespace pode_pose_relay

RCLCPP_COMPONENTS_REGISTER_NODE(pode_pose_relay::PoseRelayNode)
