// /tf와 odom의 마지막 값을 작은 메시지 하나(PoseRelay)로 모아 일정한 주기로 낸다
#ifndef PODE_POSE_RELAY__POSE_RELAY_NODE_HPP_
#define PODE_POSE_RELAY__POSE_RELAY_NODE_HPP_

#include <string>

#include "nav_msgs/msg/odometry.hpp"
#include "pode_pose_relay/msg/pose_relay.hpp"
#include "rclcpp/rclcpp.hpp"
#include "tf2_msgs/msg/tf_message.hpp"

namespace pode_pose_relay
{

class PoseRelayNode : public rclcpp::Node
{
public:
  explicit PoseRelayNode(const rclcpp::NodeOptions & options);

private:
  // 내는 토픽 하나: fresh는 지난번에 낸 뒤로 새로 받은 것이 있는지
  struct Output
  {
    rclcpp::Publisher<msg::PoseRelay>::SharedPtr pub;
    rclcpp::TimerBase::SharedPtr timer;
    bool fresh{false};
  };

  void addOutput(Output & out, const std::string & topic, const std::string & rate_param,
    double default_hz);
  void onTf(const tf2_msgs::msg::TFMessage & msg);
  void onOdom(const nav_msgs::msg::Odometry & msg);
  void publish(Output & out);

  std::string map_frame_, odom_frame_, base_frame_;
  msg::PoseRelay last_;
  bool have_map_to_odom_{false};
  bool have_odom_to_base_{false};
  Output fast_, slow_;
  rclcpp::Subscription<tf2_msgs::msg::TFMessage>::SharedPtr tf_sub_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_sub_;
};

}  // namespace pode_pose_relay

#endif  // PODE_POSE_RELAY__POSE_RELAY_NODE_HPP_
