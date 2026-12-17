// PoseRelayNode 시험: 변환 고르기 · 시각 보존 · 새 입력이 없으면 안 냄 · 횟수 · 잘못된 파라미터 거절
#include <gtest/gtest.h>
#include <unistd.h>

#include <chrono>
#include <cmath>
#include <functional>
#include <limits>
#include <memory>
#include <string>
#include <thread>
#include <vector>

#include "nav_msgs/msg/odometry.hpp"
#include "pode_pose_relay/msg/pose_relay.hpp"
#include "pode_pose_relay/pose_relay_node.hpp"
#include "rclcpp/rclcpp.hpp"
#include "tf2_msgs/msg/tf_message.hpp"

using namespace std::chrono_literals;
using geometry_msgs::msg::TransformStamped;
using pode_pose_relay::PoseRelayNode;
using pode_pose_relay::msg::PoseRelay;

namespace
{

TransformStamped tf(
  const std::string & parent, const std::string & child, int sec, double x)
{
  TransformStamped t;
  t.header.frame_id = parent;
  t.child_frame_id = child;
  t.header.stamp.sec = sec;
  t.header.stamp.nanosec = 123456789;
  t.transform.translation.x = x;
  t.transform.rotation.z = 0.6;
  t.transform.rotation.w = 0.8;
  return t;
}

class PoseRelayTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() {rclcpp::init(0, nullptr);}
  static void TearDownTestSuite() {rclcpp::shutdown();}

  static rclcpp::NodeOptions options(const std::vector<rclcpp::Parameter> & params = {})
  {
    return rclcpp::NodeOptions().parameter_overrides(params).arguments(
      {"--ros-args", "-r", "__ns:=" + ns(), "-r", "/tf:=tf"});
  }

  static std::string ns() {return "/pose_relay_test_" + std::to_string(getpid());}

  void start(const std::vector<rclcpp::Parameter> & params = {})
  {
    relay_ = std::make_shared<PoseRelayNode>(options(params));
    peer_ = std::make_shared<rclcpp::Node>("peer", ns());
    tf_pub_ = peer_->create_publisher<tf2_msgs::msg::TFMessage>("tf", rclcpp::QoS(100));
    odom_pub_ = peer_->create_publisher<nav_msgs::msg::Odometry>("odom", rclcpp::SensorDataQoS());
    fast_sub_ = peer_->create_subscription<PoseRelay>(
      "pose_relay", rclcpp::QoS(100), [this](const PoseRelay & m) {fast_.push_back(m);});
    slow_sub_ = peer_->create_subscription<PoseRelay>(
      "pose_relay_slow", rclcpp::QoS(100), [this](const PoseRelay & m) {slow_.push_back(m);});
    executor_.add_node(relay_);
    executor_.add_node(peer_);
    ASSERT_TRUE(
      spinUntil(
        [this] {
          return tf_pub_->get_subscription_count() == 1 &&
          odom_pub_->get_subscription_count() == 1 &&
          fast_sub_->get_publisher_count() == 1 && slow_sub_->get_publisher_count() == 1;
        }));
  }

  bool spinUntil(const std::function<bool()> & done, std::chrono::milliseconds limit = 5s)
  {
    const auto end = std::chrono::steady_clock::now() + limit;
    while (!done() && std::chrono::steady_clock::now() < end) {
      executor_.spin_some();
      std::this_thread::sleep_for(1ms);
    }
    return done();
  }

  void spinFor(std::chrono::milliseconds time) {spinUntil([] {return false;}, time);}

  void sendTf(const std::vector<TransformStamped> & transforms)
  {
    tf2_msgs::msg::TFMessage msg;
    msg.transforms = transforms;
    tf_pub_->publish(msg);
  }

  rclcpp::executors::SingleThreadedExecutor executor_;
  std::shared_ptr<PoseRelayNode> relay_;
  rclcpp::Node::SharedPtr peer_;
  rclcpp::Publisher<tf2_msgs::msg::TFMessage>::SharedPtr tf_pub_;
  rclcpp::Publisher<nav_msgs::msg::Odometry>::SharedPtr odom_pub_;
  rclcpp::Subscription<PoseRelay>::SharedPtr fast_sub_, slow_sub_;
  std::vector<PoseRelay> fast_, slow_;
};

TEST_F(PoseRelayTest, PicksTheTwoTransformsAndKeepsThemAsTheyCame)
{
  start();
  const auto map_to_odom = tf("/map", "odom", 12, 1.5);
  const auto odom_to_base = tf("odom", "/base_footprint", 11, 0.25);
  sendTf(
    {tf("map", "odom", 10, 9.0), tf("base_footprint", "base_link", 13, 7.0), map_to_odom,
      odom_to_base, tf("map", "base_footprint", 14, 8.0), tf("odom", "map", 15, 6.0)});
  ASSERT_TRUE(spinUntil([this] {return !fast_.empty() && !slow_.empty();}));
  for (const auto & got : {fast_.front(), slow_.front()}) {
    EXPECT_EQ(got.map_to_odom, map_to_odom);
    EXPECT_EQ(got.odom_to_base, odom_to_base);
    EXPECT_EQ(got.twist, geometry_msgs::msg::Twist());  // odom을 아직 못 받았다
  }
}

TEST_F(PoseRelayTest, SendsNothingUntilBothTransformsCame)
{
  start();
  sendTf({tf("map", "odom", 1, 1.0)});
  odom_pub_->publish(nav_msgs::msg::Odometry());
  spinFor(400ms);
  EXPECT_TRUE(fast_.empty());
  EXPECT_TRUE(slow_.empty());
  sendTf({tf("odom", "base_footprint", 1, 1.0)});
  EXPECT_TRUE(spinUntil([this] {return !fast_.empty() && !slow_.empty();}));
}

TEST_F(PoseRelayTest, SendsNothingWithoutNewInput)
{
  start();
  sendTf({tf("map", "odom", 1, 1.0), tf("odom", "base_footprint", 1, 1.0)});
  ASSERT_TRUE(spinUntil([this] {return !fast_.empty() && !slow_.empty();}));
  // 관계없는 변환과 빈 메시지는 새 입력이 아니다
  sendTf({tf("base_footprint", "base_link", 2, 1.0)});
  sendTf({});
  spinFor(500ms);
  EXPECT_EQ(fast_.size(), 1u);
  EXPECT_EQ(slow_.size(), 1u);

  nav_msgs::msg::Odometry odom;
  odom.twist.twist.linear.x = 0.2;
  odom.twist.twist.angular.z = -0.5;
  odom_pub_->publish(odom);
  spinFor(500ms);
  ASSERT_EQ(fast_.size(), 2u);
  ASSERT_EQ(slow_.size(), 2u);
  EXPECT_EQ(fast_.back().twist, odom.twist.twist);
  EXPECT_EQ(fast_.back().map_to_odom.header.stamp.sec, 1);  // 시각을 새로 찍지 않는다
}

TEST_F(PoseRelayTest, SendsAtTheTwoRates)
{
  start();
  const auto end = std::chrono::steady_clock::now() + 2s;
  int i = 0;
  while (std::chrono::steady_clock::now() < end) {
    ++i;
    sendTf({tf("map", "odom", i, 1.0), tf("odom", "base_footprint", i, 1.0)});
    spinFor(10ms);
  }
  EXPECT_GE(fast_.size(), 34u);
  EXPECT_LE(fast_.size(), 41u);
  EXPECT_GE(slow_.size(), 17u);
  EXPECT_LE(slow_.size(), 21u);
}

TEST_F(PoseRelayTest, RefusesRatesThatAreNotPositiveAndFinite)
{
  for (const char * name : {"rate_hz", "slow_rate_hz"}) {
    for (const double value : {0.0, -1.0, std::nan(""), std::numeric_limits<double>::infinity()}) {
      EXPECT_THROW(
        PoseRelayNode(options({rclcpp::Parameter(name, value)})), std::invalid_argument)
        << name << "=" << value;
    }
  }
}

}  // namespace
