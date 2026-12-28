// DelayCompShim 시험: 지연 보상 · 요약 줄 · 예측 토픽 · 정착 · 도착 단계
#include <gtest/gtest.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <cstdarg>
#include <cstdio>
#include <functional>
#include <memory>
#include <regex>
#include <stdexcept>
#include <string>
#include <utility>
#include <vector>

#include "geometry_msgs/msg/twist.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "nav_msgs/msg/odometry.hpp"
#include "pode_delay_comp/delay_comp_shim.hpp"
#include "pode_delay_comp/delay_predictor.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_node.hpp"
#include "rcutils/logging.h"
#include "tf2_ros/buffer.h"

using pode_delay_comp::DelayPredictor;
using pode_delay_comp::Prediction;
using pode_delay_comp::State;

namespace
{

constexpr char kName[] = "FollowPathMPPI";

double yawOf(const geometry_msgs::msg::Quaternion & q)
{
  return std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
}

builtin_interfaces::msg::Time stampAt(double s)
{
  return rclcpp::Time(static_cast<int64_t>(std::llround(s * 1e9)), RCL_ROS_TIME);
}

// 받은 자세 · 속도의 주소와 값을 남기는 가짜
class FakeController : public nav2_core::Controller
{
public:
  void configure(
    const rclcpp_lifecycle::LifecycleNode::WeakPtr &, std::string n,
    std::shared_ptr<tf2_ros::Buffer>, std::shared_ptr<nav2_costmap_2d::Costmap2DROS>) override
  {
    ++configures;
    name = n;
  }
  void cleanup() override {++cleanups;}
  void activate() override {++activates;}
  void deactivate() override {++deactivates;}
  void setPlan(const nav_msgs::msg::Path &) override {++set_plans;}
  geometry_msgs::msg::TwistStamped computeVelocityCommands(
    const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & vel,
    nav2_core::GoalChecker * gc) override
  {
    ++computes;
    pose_ptr = &pose;
    vel_ptr = &vel;
    last_pose = pose;
    last_vel = vel;
    last_checker = gc;
    geometry_msgs::msg::TwistStamped out;
    out.twist.linear.x = out_v;
    out.twist.angular.z = out_w;
    out.header.frame_id = "fake_frame";  // 정착 명령이 머리를 그대로 쓰는지 보려고
    return out;
  }
  double out_v{0.123};
  double out_w{-0.456};
  bool cancel() override
  {
    ++cancels;
    return false;  // 기본값 true와 달라야 넘긴 것이 보인다
  }
  void setSpeedLimit(const double &, const bool &) override {++speed_limits;}
  void reset() override {++resets;}

  int configures{0}, cleanups{0}, activates{0}, deactivates{0}, set_plans{0}, computes{0};
  int cancels{0}, speed_limits{0}, resets{0};
  std::string name;
  const geometry_msgs::msg::PoseStamped * pose_ptr{nullptr};
  const geometry_msgs::msg::Twist * vel_ptr{nullptr};
  geometry_msgs::msg::PoseStamped last_pose;
  geometry_msgs::msg::Twist last_vel;
  nav2_core::GoalChecker * last_checker{nullptr};
};

// 안쪽을 가짜로, 시계를 고정값으로 바꾼다
class Probe : public pode_delay_comp::DelayCompShim
{
public:
  std::shared_ptr<FakeController> fake = std::make_shared<FakeController>();
  std::string requested_type;
  double fake_now{100.0};

  bool hasSubscription() const {return twist_sub_ || stamped_sub_;}
  bool hasPredPublisher() const {return pred_pub_ != nullptr;}
  std::size_t historySize()
  {
    std::lock_guard<std::mutex> lock(hist_mutex_);
    return predictor_.size();
  }
  const std::string & summaryLine() const {return last_summary_line_;}
  const std::string & settleLine() const {return last_settle_line_;}
  const std::string & arriveLine() const {return last_arrive_line_;}
  // 시각 t에 명령 토픽으로 받은 것처럼 기록한다
  void inject(double t, double v, double w)
  {
    const double keep = fake_now;
    fake_now = t;
    onCmd(v, w);
    fake_now = keep;
  }

protected:
  nav2_core::Controller::Ptr createInner(const std::string & type) override
  {
    requested_type = type;
    return fake;
  }
  double nowSec() override {return fake_now;}
  // 정착 충돌 검사: yaw가 cost_yaw_max를 넘으면 LETHAL(254), 본 yaw를 남긴다
  double footprintCost(double x, double y, double yaw) override
  {
    cost_yaws.push_back(yaw);
    cost_xs.push_back(x);
    if (cost_fn) {
      return cost_fn(x, y, yaw);
    }
    return yaw > cost_yaw_max ? 254.0 : 0.0;
  }

public:
  double cost_yaw_max{1e9};
  std::vector<double> cost_yaws;
  std::vector<double> cost_xs;
  std::function<double(double, double, double)> cost_fn;
};

// 받을 때까지 call()을 거듭 부르며 돌린다
template<typename Msg>
class Listener
{
public:
  explicit Listener(const std::string & topic)
  {
    node_ = std::make_shared<rclcpp::Node>("dc_listener");
    sub_ = node_->create_subscription<Msg>(
      topic, 10, [this](typename Msg::ConstSharedPtr m) {
        ++count;
        last = *m;
      });
    exec_.add_node(node_);
  }
  template<typename F>
  bool waitFor(F call, double timeout_s = 5.0)
  {
    const auto end = std::chrono::steady_clock::now() + std::chrono::duration<double>(timeout_s);
    while (count == 0 && std::chrono::steady_clock::now() < end) {
      call();
      exec_.spin_some(std::chrono::milliseconds(20));
    }
    return count > 0;
  }
  int count{0};
  Msg last;

private:
  rclcpp::Node::SharedPtr node_;
  typename rclcpp::Subscription<Msg>::SharedPtr sub_;
  rclcpp::executors::SingleThreadedExecutor exec_;
};

class ShimTest : public ::testing::Test
{
protected:
  void make(const std::vector<rclcpp::Parameter> & extra)
  {
    const std::string n = kName;
    std::vector<rclcpp::Parameter> params{{n + ".inner_controller", std::string("fake::Ctl")}};
    params.insert(params.end(), extra.begin(), extra.end());
    rclcpp::NodeOptions opts;
    opts.parameter_overrides(params);
    node_ = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_test", opts);
    tf_ = std::make_shared<tf2_ros::Buffer>(node_->get_clock());
    shim_ = std::make_shared<Probe>();
    shim_->configure(node_, kName, tf_, nullptr);
    shim_->activate();
  }

  void makeEnabled()
  {
    const std::string n = kName;
    make({{n + ".delay_comp_enabled", true}, {n + ".delay_comp_delay_s", 0.055},
        {n + ".delay_comp_tau_s", 0.065}, {n + ".delay_comp_use_stamp_age", true}});
  }

  // cmd_vel을 내고 기록에 들어올 때까지 시험 노드를 돌린다
  bool sendCmd(double v, double w)
  {
    auto pub_node = std::make_shared<rclcpp::Node>("dc_cmd_pub");
    auto pub = pub_node->create_publisher<geometry_msgs::msg::Twist>("/cmd_vel", 10);
    rclcpp::executors::SingleThreadedExecutor exec;
    exec.add_node(node_->get_node_base_interface());
    geometry_msgs::msg::Twist m;
    m.linear.x = v;
    m.angular.z = w;
    const auto end = std::chrono::steady_clock::now() + std::chrono::seconds(5);
    while (shim_->historySize() == 0 && std::chrono::steady_clock::now() < end) {
      pub->publish(m);
      exec.spin_some(std::chrono::milliseconds(20));
    }
    exec.remove_node(node_->get_node_base_interface());
    return shim_->historySize() > 0;
  }

  geometry_msgs::msg::PoseStamped pose(double stamp)
  {
    geometry_msgs::msg::PoseStamped p;
    p.header.frame_id = "odom";
    p.header.stamp = stampAt(stamp);
    p.pose.position.x = 1.0;
    p.pose.position.y = 2.0;
    p.pose.position.z = 0.3;
    p.pose.orientation.z = std::sin(0.15);
    p.pose.orientation.w = std::cos(0.15);  // yaw 0.3
    return p;
  }

  geometry_msgs::msg::Twist vel()
  {
    geometry_msgs::msg::Twist v;
    v.linear.x = 0.05;
    v.linear.y = 0.01;
    v.angular.z = 0.2;
    return v;
  }

  rclcpp_lifecycle::LifecycleNode::SharedPtr node_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<Probe> shim_;
};

}  // namespace

// 2: 끄면 구독 없이 같은 객체를 넘긴다
TEST_F(ShimTest, DisabledPassesInputObjects)
{
  make({});
  auto & f = *shim_->fake;
  EXPECT_EQ(shim_->requested_type, "fake::Ctl");
  EXPECT_EQ(f.name, kName);  // 같은 이름으로: 안쪽 파라미터를 그대로 읽는다
  EXPECT_FALSE(shim_->hasSubscription());
  EXPECT_FALSE(shim_->hasPredPublisher());
  const auto p = pose(99.97);
  const auto v = vel();
  const auto cmd = shim_->computeVelocityCommands(p, v, nullptr);
  EXPECT_EQ(f.pose_ptr, &p);
  EXPECT_EQ(f.vel_ptr, &v);
  EXPECT_DOUBLE_EQ(cmd.twist.linear.x, 0.123);
  shim_->deactivate();
  EXPECT_NE(
    shim_->summaryLine().find("calls=1 predicted=0 unknown_cmd=0 stamp_bad=0 "),
    std::string::npos) << shim_->summaryLine();
}

// 켰어도 d = 0이고 나이를 안 쓰면 예측 구간이 0: 같은 객체
TEST_F(ShimTest, ZeroHorizonPassesInputObjects)
{
  const std::string n = kName;
  make({{n + ".delay_comp_enabled", true}, {n + ".delay_comp_delay_s", 0.0},
      {n + ".delay_comp_use_stamp_age", false}});
  EXPECT_TRUE(shim_->hasSubscription());
  const auto p = pose(99.97);
  const auto v = vel();
  shim_->computeVelocityCommands(p, v, nullptr);
  EXPECT_EQ(shim_->fake->pose_ptr, &p);
  EXPECT_EQ(shim_->fake->vel_ptr, &v);
  shim_->deactivate();
  EXPECT_NE(shim_->summaryLine().find("calls=1 predicted=0 "), std::string::npos)
    << shim_->summaryLine();
}

// 12: 켜면 예측기 결과를 넘기고 머리 · z · 다른 성분은 그대로, 명령은 그대로
TEST_F(ShimTest, EnabledHandsPrediction)
{
  makeEnabled();
  auto & f = *shim_->fake;
  ASSERT_TRUE(shim_->hasSubscription());
  ASSERT_TRUE(sendCmd(0.1, 0.5));  // 시각 100.0으로 기록
  shim_->fake_now = 100.1;
  const auto p = pose(100.07);
  const auto v = vel();

  DelayPredictor ref{DelayPredictor::Params()};
  ref.add(100.0, 0.1, 0.5);
  State s0;
  s0.x = 1.0;
  s0.y = 2.0;
  s0.yaw = yawOf(p.pose.orientation);
  s0.v = 0.05;
  s0.w = 0.2;
  const Prediction want = ref.predictAt(s0, 100.1, rclcpp::Time(p.header.stamp).seconds());
  ASSERT_NEAR(want.t1 - want.t0, 0.085, 1e-6);
  ASSERT_FALSE(want.unknown);

  Listener<nav_msgs::msg::Odometry> pred(std::string("/") + kName + "/delay_comp_pred");
  geometry_msgs::msg::TwistStamped cmd;
  ASSERT_TRUE(pred.waitFor([&]() {cmd = shim_->computeVelocityCommands(p, v, nullptr);}));

  EXPECT_NE(f.pose_ptr, &p);
  EXPECT_DOUBLE_EQ(f.last_pose.pose.position.x, want.state.x);
  EXPECT_DOUBLE_EQ(f.last_pose.pose.position.y, want.state.y);
  EXPECT_NEAR(yawOf(f.last_pose.pose.orientation), want.state.yaw, 1e-12);
  EXPECT_DOUBLE_EQ(f.last_pose.pose.position.z, 0.3);
  EXPECT_EQ(f.last_pose.header.frame_id, "odom");
  EXPECT_EQ(f.last_pose.header.stamp, p.header.stamp);
  EXPECT_DOUBLE_EQ(f.last_vel.linear.x, want.state.v);
  EXPECT_DOUBLE_EQ(f.last_vel.angular.z, want.state.w);
  EXPECT_DOUBLE_EQ(f.last_vel.linear.y, 0.01);
  EXPECT_DOUBLE_EQ(cmd.twist.linear.x, 0.123);
  EXPECT_DOUBLE_EQ(cmd.twist.angular.z, -0.456);

  // 예측 토픽: 머리 시각 t1, 자세 · 속도 = 예측값
  EXPECT_EQ(pred.last.header.stamp, stampAt(want.t1));
  EXPECT_EQ(pred.last.header.frame_id, "odom");
  EXPECT_DOUBLE_EQ(pred.last.pose.pose.position.x, want.state.x);
  EXPECT_NEAR(yawOf(pred.last.pose.pose.orientation), want.state.yaw, 1e-12);
  EXPECT_DOUBLE_EQ(pred.last.twist.twist.angular.z, want.state.w);

  shim_->deactivate();
  const std::regex line(
    R"(^delay_comp FollowPathMPPI: calls=(\d+) predicted=\1 unknown_cmd=0 stamp_bad=0 )"
    R"(horizon_ms_mean=85\.0 dyaw_abs_mean=\d+\.\d{4} predict_us_mean=\d+\.\d )"
    R"(predict_us_max=\d+\.\d predict_over_500us=\d+$)");
  EXPECT_TRUE(std::regex_match(shim_->summaryLine(), line)) << shim_->summaryLine();
}

// 8(플러그인): 기록이 없으면 모름으로 센다. reset은 기록을 지우지 않는다
TEST_F(ShimTest, UnknownCountedAndResetKeepsHistory)
{
  makeEnabled();
  shim_->computeVelocityCommands(pose(99.98), vel(), nullptr);
  ASSERT_TRUE(sendCmd(0.1, 0.0));
  shim_->reset();
  EXPECT_EQ(shim_->fake->resets, 1);
  EXPECT_EQ(shim_->historySize(), 1u);
  shim_->deactivate();
  EXPECT_NE(
    shim_->summaryLine().find("calls=1 predicted=1 unknown_cmd=1 stamp_bad=0 "),
    std::string::npos) << shim_->summaryLine();
}

// 명령이 끊겨도 보관 길이를 넘긴 기록은 예측 전에 지운다
TEST_F(ShimTest, OldHistoryPrunedBeforePredict)
{
  const std::string n = kName;
  make({{n + ".delay_comp_enabled", true}, {n + ".delay_comp_cmd_hold_s", 2.0},
      {n + ".delay_comp_history_s", 1.0}});
  ASSERT_TRUE(sendCmd(0.1, 0.0));
  shim_->fake_now += 1.5;
  shim_->computeVelocityCommands(pose(shim_->fake_now - 0.02), vel(), nullptr);
  EXPECT_EQ(shim_->historySize(), 0u);
  shim_->deactivate();
  EXPECT_NE(shim_->summaryLine().find("calls=1 predicted=1 unknown_cmd=1 "), std::string::npos)
    << shim_->summaryLine();
}

// 10(플러그인): 머리 시각 0 · 미래는 stamp_bad로 센다
TEST_F(ShimTest, BadStampsCounted)
{
  makeEnabled();
  shim_->computeVelocityCommands(pose(0.0), vel(), nullptr);
  shim_->computeVelocityCommands(pose(100.02), vel(), nullptr);
  shim_->computeVelocityCommands(pose(99.98), vel(), nullptr);
  shim_->deactivate();
  EXPECT_NE(shim_->summaryLine().find("calls=3 predicted=3 unknown_cmd=3 stamp_bad=2 "),
    std::string::npos) << shim_->summaryLine();
}

TEST_F(ShimTest, ForwardsLifecycleAndCalls)
{
  make({});
  auto & f = *shim_->fake;
  EXPECT_EQ(f.configures, 1);
  EXPECT_EQ(f.activates, 1);
  shim_->setPlan(nav_msgs::msg::Path());
  EXPECT_FALSE(shim_->cancel());
  shim_->setSpeedLimit(0.5, true);
  shim_->reset();
  shim_->deactivate();
  shim_->cleanup();
  EXPECT_EQ(f.set_plans, 1);
  EXPECT_EQ(f.cancels, 1);
  EXPECT_EQ(f.speed_limits, 1);
  EXPECT_EQ(f.resets, 1);
  EXPECT_EQ(f.deactivates, 1);
  EXPECT_EQ(f.cleanups, 1);
}

// 13: inner_controller 없음 · 자기 자신 · 범위 밖 d, τ는 거절(안쪽을 만들기 전에)
TEST(Configure, RejectsBadParameters)
{
  const std::string ok = "fake::Ctl";
  const std::vector<std::vector<rclcpp::Parameter>> bad{
    {},
    {{"X.inner_controller", std::string("pode_delay_comp::DelayCompShim")}},
    {{"X.inner_controller", ok}, {"X.delay_comp_delay_s", -0.01}},
    {{"X.inner_controller", ok}, {"X.delay_comp_delay_s", 0.51}},
    {{"X.inner_controller", ok}, {"X.delay_comp_tau_s", -0.01}},
    {{"X.inner_controller", ok}, {"X.delay_comp_tau_s", 1.01}},
  };
  int i = 0;
  for (const auto & params : bad) {
    rclcpp::NodeOptions opts;
    opts.parameter_overrides(params);
    auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>(
      "dc_bad_" + std::to_string(i), opts);
    auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
    Probe shim;
    EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error) << i;
    EXPECT_TRUE(shim.requested_type.empty()) << i;
    ++i;
  }
  // 범위 끝은 받는다
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({{"X.inner_controller", ok},
      {"X.delay_comp_delay_s", 0.5}, {"X.delay_comp_tau_s", 0.0}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_edge", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  Probe shim;
  EXPECT_NO_THROW(shim.configure(node, "X", tf, nullptr));
  EXPECT_EQ(shim.requested_type, ok);
}

// 요약 줄 수준: summary_level warn이면 WARN, 아니면 INFO
namespace
{
std::vector<std::pair<int, std::string>> g_logged;
rcutils_logging_output_handler_t g_prev_handler = nullptr;

void captureHandler(
  const rcutils_log_location_t * location, int severity, const char * name,
  rcutils_time_point_value_t timestamp, const char * format, va_list * args)
{
  va_list copy;
  va_copy(copy, *args);
  char buf[512];
  std::vsnprintf(buf, sizeof(buf), format, copy);
  va_end(copy);
  if (std::string(buf).rfind("delay_comp ", 0) == 0) {
    g_logged.emplace_back(severity, buf);
  }
  if (g_prev_handler) {
    g_prev_handler(location, severity, name, timestamp, format, args);
  }
}
}  // namespace

class SummaryLevelTest : public ShimTest, public ::testing::WithParamInterface<std::string>
{
protected:
  void SetUp() override
  {
    g_logged.clear();
    g_prev_handler = rcutils_logging_get_output_handler();
    rcutils_logging_set_output_handler(captureHandler);
  }
  void TearDown() override {rcutils_logging_set_output_handler(g_prev_handler);}
};

TEST_P(SummaryLevelTest, SummaryAtLevel)
{
  const std::string level = GetParam();
  if (level.empty()) {
    make({});
  } else {
    make({{std::string(kName) + ".summary_level", level}});
  }
  shim_->deactivate();
  ASSERT_EQ(g_logged.size(), 1u);
  EXPECT_EQ(
    g_logged[0].first, level == "warn" ? RCUTILS_LOG_SEVERITY_WARN : RCUTILS_LOG_SEVERITY_INFO);
}

// ""는 파라미터를 주지 않은 경우(기본 info)
INSTANTIATE_TEST_SUITE_P(Levels, SummaryLevelTest, ::testing::Values("", "info", "warn"));

// ---- 넘김 정착 ----

namespace
{
constexpr double kStep = 0.0625;  // 호출 간격(이진수로 딱 떨어지게, 빈틈 문턱 0.075보다 작다)
constexpr double kDecelStep = 2.0 * 0.05;  // 감속 2.0 rad/s² × 주기 0.05 s

bool isInner(const geometry_msgs::msg::TwistStamped & c)
{
  return c.twist.linear.x == 0.123 && c.twist.angular.z == -0.456;
}

// 안쪽 출력과 머리 · 모든 성분까지 같은지
bool sameAsInner(const geometry_msgs::msg::TwistStamped & c)
{
  return c.header.frame_id == "fake_frame" && c.header.stamp.sec == 0 &&
         c.header.stamp.nanosec == 0 && c.twist.linear.x == 0.123 && c.twist.linear.y == 0.0 &&
         c.twist.linear.z == 0.0 && c.twist.angular.x == 0.0 && c.twist.angular.y == 0.0 &&
         c.twist.angular.z == -0.456;
}

// 정착 명령(v3): 앞 명령에서 감속 한 걸음, 방향은 앞 명령. 예측은 보지 않는다. 0이면 0
double settleCmd(double w_prev)
{
  return std::copysign(std::max(0.0, std::abs(w_prev) - kDecelStep), w_prev);
}
}  // namespace

class SettleTest : public ShimTest
{
protected:
  void makeSettle(bool settle = true, std::vector<rclcpp::Parameter> extra = {})
  {
    const std::string n = kName;
    std::vector<rclcpp::Parameter> p{{"controller_frequency", 20.0},
      {n + ".delay_comp_enabled", true}, {n + ".delay_comp_settle_enabled", settle}};
    p.insert(p.end(), extra.begin(), extra.end());
    make(p);
  }

  // 지연 0 · 나이 끔: 예측 구간 0이라 예측 w = 넘겨받은 w
  void makeSettleNoHorizon()
  {
    const std::string n = kName;
    makeSettle(true, {{n + ".delay_comp_delay_s", 0.0}, {n + ".delay_comp_use_stamp_age", false}});
  }

  // RotationShim이 낸 것 같은 회전 명령(v 0, w)을 t_end까지 0.05 s마다 기록한다
  void rotation(double t_end, double w, double v = 0.0)
  {
    for (int k = 6; k >= 0; --k) {
      shim_->inject(t_end - 0.05 * k, v, w);
    }
  }

  geometry_msgs::msg::TwistStamped call(double t, double w_meas)
  {
    shim_->fake_now = t;
    auto v = vel();
    v.linear.x = 0.0;
    v.angular.z = w_meas;
    return shim_->computeVelocityCommands(pose(t - 0.02), v, nullptr);
  }
};

// S1: 끄면(기본) 회전 꼴 기록 + 빈틈에도 안쪽 명령 그대로, 충돌 검사도 정착 줄도 없음
TEST_F(SettleTest, OffKeepsInnerCommand)
{
  makeSettle(false);
  rotation(63.95, 0.8);
  const auto c = call(64.0, 0.8);
  EXPECT_TRUE(isInner(c));
  EXPECT_TRUE(shim_->cost_yaws.empty());
  shim_->deactivate();
  EXPECT_TRUE(shim_->settleLine().empty()) << shim_->settleLine();
  EXPECT_NE(shim_->summaryLine().find("calls=1 predicted=1 "), std::string::npos);
}

// S2: 넘김 첫 호출은 v 0, w를 감속 한 걸음 줄인 값. 머리는 안쪽 명령 그대로, 안쪽은 불렸다. 음수도 대칭
TEST_F(SettleTest, FirstSettleCommand)
{
  for (const double w : {0.8, -0.8}) {
    makeSettle();
    rotation(63.95, w);
    const auto c = call(64.0, w);
    EXPECT_EQ(shim_->fake->computes, 1);
    EXPECT_EQ(c.header.frame_id, "fake_frame");
    EXPECT_EQ(c.twist.linear.x, 0.0);
    EXPECT_NEAR(c.twist.angular.z, w - std::copysign(kDecelStep, w), 1e-12) << w;
    EXPECT_EQ(c.twist.linear.y, 0.0);
    EXPECT_EQ(c.twist.angular.x, 0.0);
  }
}

// v3: 정착 명령 = 앞 명령(첫 주기는 RotationShim의 마지막 회전 명령)에서 감속 한 걸음, 방향은 앞 명령.
// 예측은 끝 판정에만 쓰고 명령의 크기 · 방향에는 쓰지 않는다
TEST_F(SettleTest, CommandFromPreviousCommand)
{
  struct Case {double last, meas, want;};
  // 예측이 작아도(0.4) · 커도(0.9) · 반대여도(−0.5) 앞 명령에서 0.1만 준다
  for (const Case k : {Case{1.0, 0.4, 0.9}, Case{0.8, 0.9, 0.7}, Case{0.8, -0.5, 0.7},
      Case{-1.0, -0.4, -0.9}})
  {
    makeSettleNoHorizon();
    rotation(63.95, k.last);
    const auto c = call(64.0, k.meas);
    ASSERT_FALSE(isInner(c)) << k.last << " " << k.meas;
    EXPECT_NEAR(c.twist.angular.z, k.want, 1e-12) << k.last << " " << k.meas;
  }
}

// S3: 정착 명령을 기록에 넣으며 부르면, 예측 |w| < 0.3이 된 그 호출에서 안쪽 명령을 내고 그 뒤로는 그대로
TEST_F(SettleTest, EndsWhenPredictedSpinIsLow)
{
  makeSettle();
  rotation(63.95, 0.8);
  DelayPredictor ref{DelayPredictor::Params()};
  for (int k = 6; k >= 0; --k) {
    ref.add(63.95 - 0.05 * k, 0.0, 0.8);
  }
  double w_prev = 0.8;
  double w_meas = 0.8;
  int settle_calls = 0;
  bool ended = false;
  double t = 64.0;
  for (int i = 0; i < 12 && !ended; ++i, t += kStep) {
    State s0;
    s0.x = 1.0;
    s0.y = 2.0;
    s0.yaw = 0.3;
    s0.w = w_meas;
    ref.prune(t);
    const Prediction want = ref.predictAt(s0, t, t - 0.02);
    const auto c = call(t, w_meas);
    if (std::abs(want.state.w) < 0.3) {
      EXPECT_TRUE(isInner(c)) << "t " << t << " pred " << want.state.w;
      ended = true;
      break;
    }
    ASSERT_FALSE(isInner(c)) << "t " << t << " pred " << want.state.w;
    EXPECT_EQ(c.twist.linear.x, 0.0);
    w_prev = settleCmd(w_prev);
    EXPECT_NEAR(c.twist.angular.z, w_prev, 1e-12);
    ++settle_calls;
    // 토픽으로 돌아온 정착 명령, 로봇은 명령을 바로 따른다고 둔다
    shim_->inject(t + 0.001, 0.0, c.twist.angular.z);
    ref.add(t + 0.001, 0.0, c.twist.angular.z);
    w_meas = c.twist.angular.z;
  }
  ASSERT_TRUE(ended);
  EXPECT_GE(settle_calls, 1);
  EXPECT_LT(settle_calls * kStep, 0.4);
  // 넘긴 뒤(빈틈 없음)는 그대로
  EXPECT_TRUE(isInner(call(t + kStep, 0.8)));
  shim_->deactivate();
  const std::regex line(
    R"(^delay_comp_settle FollowPathMPPI: handoffs=1 settles=1 timeouts=0 blocked=0 )"
    R"(wait_s_mean=\d+\.\d{3} wait_s_max=\d+\.\d{3} w_start_abs_mean=\d+\.\d{3} )"
    R"(w_end_abs_mean=\d+\.\d{3}$)");
  EXPECT_TRUE(std::regex_match(shim_->settleLine(), line)) << shim_->settleLine();
  char want_wait[32];
  std::snprintf(want_wait, sizeof(want_wait), "wait_s_mean=%.3f ", settle_calls * kStep);
  EXPECT_NE(shim_->settleLine().find(want_wait), std::string::npos) << shim_->settleLine();
}

// S4: 예측 |w|가 내려오지 않으면 0.4 s가 된 호출에서 안쪽 명령.
// 그동안 명령은 예측(0.8 그대로)과 관계없이 주기마다 감속 한 걸음씩 준다(v3)
TEST_F(SettleTest, TimesOut)
{
  makeSettle();
  rotation(63.95, 0.8);
  for (int i = 0; i < 7; ++i) {  // 64.0 ~ 64.375: 0.4 s 전
    const auto c = call(64.0 + i * kStep, 0.8);
    ASSERT_FALSE(isInner(c)) << i;
    EXPECT_NEAR(c.twist.angular.z, 0.8 - (i + 1) * kDecelStep, 1e-12) << i;
  }
  EXPECT_TRUE(isInner(call(64.0 + 7 * kStep, 0.8)));  // 64.4375: 0.4 s 넘음
  EXPECT_EQ(shim_->fake->computes, 8);  // 정착 중에도 안쪽을 부른다
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 timeouts=1 blocked=0 wait_s_mean=0.438 "),
    std::string::npos) << shim_->settleLine();
}

// 구현 검토 2: 정착 중 주기가 늦어(0.094 s) 빈틈이 나도, 마지막 명령이 자기 정착 명령이면 새 넘김이 아니다.
// 최대 길이는 처음 시작 시각부터 잰다
TEST_F(SettleTest, LateCyclesKeepSettleStart)
{
  makeSettle();
  rotation(63.95, 0.8);
  constexpr double kLate = 0.09375;
  for (int i = 0; i < 5; ++i) {  // 64.0 ~ 64.375
    const double t = 64.0 + i * kLate;
    const auto c = call(t, 0.8);
    ASSERT_FALSE(isInner(c)) << i;
    shim_->inject(t + 0.001, 0.0, c.twist.angular.z);
  }
  EXPECT_TRUE(isInner(call(64.0 + 5 * kLate, 0.8)));  // 64.46875: 시작에서 0.4 s 넘음
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 timeouts=1 "), std::string::npos)
    << shim_->settleLine();
}

// 구현 검토 2: MPPI가 v 0, w ≠ 0을 낸 뒤 주기를 놓쳐도(자기 출력) 넘김이 아니다
TEST_F(SettleTest, OwnPureSpinThenMissedCycleIsNotHandoff)
{
  makeSettle();
  shim_->fake->out_v = 0.0;
  shim_->fake->out_w = 0.5;
  shim_->inject(63.95, 0.1, 0.5);
  auto c = call(64.0, 0.5);
  ASSERT_EQ(c.twist.angular.z, 0.5);
  shim_->inject(64.001, 0.0, 0.5);
  c = call(64.1, 0.5);  // 빈틈 0.1 s
  EXPECT_EQ(c.twist.linear.x, 0.0);
  EXPECT_EQ(c.twist.angular.z, 0.5);
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=0 settles=0 "), std::string::npos)
    << shim_->settleLine();
}

// 재검토 1(v3): 정착 명령이 0이 되면 예측이 어느 방향이든 0을 유지한다(한 번 0을 낸 뒤 다시 키우지 않는다)
TEST_F(SettleTest, ZeroCommandStaysZero)
{
  for (const double w : {-0.5, 0.5}) {
    makeSettleNoHorizon();
    rotation(63.95, 0.15);
    auto c = call(64.0, 0.5);  // 0.15 → 0.05
    ASSERT_FALSE(isInner(c));
    ASSERT_NEAR(c.twist.angular.z, 0.05, 1e-12);
    shim_->inject(64.001, 0.0, c.twist.angular.z);
    c = call(64.0625, 0.5);  // 0.05 → 0
    ASSERT_FALSE(isInner(c));
    ASSERT_EQ(c.twist.angular.z, 0.0);
    shim_->inject(64.0635, 0.0, 0.0);
    c = call(64.125, w);
    ASSERT_FALSE(isInner(c)) << w;
    EXPECT_EQ(c.twist.angular.z, 0.0) << w;
  }
}

// 재검토 2: RotationShim이 이 shim의 직전 출력과 똑같은 값을 내고 넘겨도 넘김이다(값이 아니라 받은 명령 수로 가른다)
TEST_F(SettleTest, RotationShimSameValueAsOwnIsHandoff)
{
  makeSettle();
  rotation(63.95, 0.8);
  auto c = call(64.0, 0.8);
  ASSERT_FALSE(isInner(c));
  const double own = c.twist.angular.z;
  shim_->inject(64.001, 0.0, own);  // 자기 출력
  shim_->inject(64.05, 0.0, own);  // RotationShim이 같은 값으로 두 주기
  shim_->inject(64.10, 0.0, own);
  c = call(64.125, 0.8);  // 빈틈 0.125 s
  ASSERT_FALSE(isInner(c));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=2 settles=2 "), std::string::npos)
    << shim_->settleLine();
}

// 재검토 2: 자기 출력이 아직 구독 콜백에 닿지 않았고 그 사이 받은 명령도 없으면 넘김이 아니다
TEST_F(SettleTest, OwnOutputNotYetReceivedIsNotHandoff)
{
  makeSettle();
  rotation(63.95, 0.8);
  auto c = call(64.0, 0.8);
  ASSERT_FALSE(isInner(c));
  c = call(64.09375, 0.8);  // 빈틈, 기록의 마지막은 아직 RotationShim의 0.8
  ASSERT_FALSE(isInner(c));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 "), std::string::npos)
    << shim_->settleLine();
}

// 구현 검토 3: 충돌 검사는 지연 동안의 예측 궤적(지금 위치 → 예측 위치)도 덮는다
TEST_F(SettleTest, CollisionCoversDelayTranslation)
{
  makeSettle();
  rotation(63.95, 0.8);
  DelayPredictor ref{DelayPredictor::Params()};
  for (int k = 6; k >= 0; --k) {
    ref.add(63.95 - 0.05 * k, 0.0, 0.8);
  }
  State s0;
  s0.x = 1.0;
  s0.y = 2.0;
  s0.yaw = 0.3;
  s0.v = 0.1;
  s0.w = 0.8;
  const Prediction want = ref.predictAt(s0, 64.0, 63.98);
  ASSERT_GT(want.state.x - 1.0, 1e-3);
  const double hi = want.state.x - 1e-4;
  shim_->cost_fn = [hi](double x, double, double) {return x > 1.0 + 1e-4 && x < hi ? 254.0 : 0.0;};
  shim_->fake_now = 64.0;
  auto v = vel();
  v.linear.x = 0.1;
  v.angular.z = 0.8;
  EXPECT_TRUE(isInner(shim_->computeVelocityCommands(pose(63.98), v, nullptr)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

// 구현 검토 3: 지금 각속도(−)와 예측 각속도(+)의 부호가 달라 한쪽으로 돌았다 돌아오는 자세도 덮는다
TEST_F(SettleTest, CollisionCoversTurnBack)
{
  makeSettle();
  rotation(63.95, 0.8);
  shim_->cost_fn = [](double, double, double yaw) {return yaw < 0.3 - 1e-4 ? 254.0 : 0.0;};
  EXPECT_TRUE(isInner(call(64.0, -0.5)));
  ASSERT_FALSE(shim_->cost_yaws.empty());
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

// 구현 검토 4: cancel도 정착을 끝낸다
// v3 검토: 명령이 예측과 반대 방향이면(앞 명령 0.8, 예측 −0.5 → 명령 +0.7) 명령 방향의 회전도 검사한다
TEST_F(SettleTest, CollisionCoversCommandDirection)
{
  makeSettleNoHorizon();
  rotation(63.95, 0.8);
  // 지금 yaw 0.3, 명령 쪽(+)으로 0.1 넘어가면 걸림. 예측 쪽(−) 검사만으로는 닿지 않는다
  shim_->cost_fn = [](double, double, double yaw) {return yaw > 0.4 ? 254.0 : 0.0;};
  EXPECT_TRUE(isInner(call(64.0, -0.5)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

// v3 재검토: 예측과 명령이 반대 방향이어도 지금 yaw를 정확히 검사한다(지연 구간 0이면 지연 궤적 검사가 없다)
TEST_F(SettleTest, CollisionIncludesCurrentYawWhenDirectionsDiffer)
{
  makeSettleNoHorizon();
  rotation(63.95, 0.8);
  shim_->cost_fn = [](double, double, double yaw) {return std::abs(yaw - 0.3) < 1e-9 ? 254.0 : 0.0;};
  EXPECT_TRUE(isInner(call(64.0, -0.5)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

// v3 검토: 명령이 예측보다 크면(앞 명령 0.9, 예측 0.35 → 명령 0.8) 명령으로 서기까지 도는 각까지 검사한다
TEST_F(SettleTest, CollisionCoversLargerCommand)
{
  makeSettleNoHorizon();
  rotation(63.95, 0.9);
  // 예측 0.35의 남은 각은 약 0.05 rad, 명령 0.8은 0.8²/(2·2.0) + 0.8·0.065 = 0.212 rad
  shim_->cost_fn = [](double, double, double yaw) {return yaw > 0.4 ? 254.0 : 0.0;};
  EXPECT_TRUE(isInner(call(64.0, 0.35)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
  // 걸림이 그보다 멀면 정착한다
  makeSettleNoHorizon();
  rotation(63.95, 0.9);
  shim_->cost_fn = [](double, double, double yaw) {return yaw > 0.3 + 0.22 ? 254.0 : 0.0;};
  const auto c = call(64.0, 0.35);
  ASSERT_FALSE(isInner(c));
  EXPECT_NEAR(c.twist.angular.z, 0.8, 1e-12);
}

TEST_F(SettleTest, CancelEndsSettle)
{
  makeSettle();
  rotation(63.95, 0.8);
  EXPECT_FALSE(isInner(call(64.0, 0.8)));
  shim_->fake_now = 64.01;
  EXPECT_FALSE(shim_->cancel());  // 안쪽 반환값 그대로
  EXPECT_TRUE(isInner(call(64.0 + kStep, 0.8)));
}

// 구현 검토 7: 정착을 끄면 정착 수치 파라미터의 타입이 틀려도 지금과 같이 configure된다
TEST(Configure, SettleOffIgnoresSettleNumbers)
{
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({{"X.inner_controller", std::string("fake::Ctl")},
      {"X.delay_comp_enabled", true}, {"X.delay_comp_settle_w_thresh", std::string("abc")},
      {"X.delay_comp_settle_max_s", true}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_settle_off_types", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  Probe shim;
  EXPECT_NO_THROW(shim.configure(node, "X", tf, nullptr));
  EXPECT_EQ(shim.requested_type, "fake::Ctl");
}

// S5: 빈틈 뒤지만 마지막 명령이 v ≠ 0(주기 놓침)이면 정착하지 않는다
TEST_F(SettleTest, NotAfterDrivingCommand)
{
  makeSettle();
  rotation(63.95, 0.8, 0.1);
  EXPECT_TRUE(isInner(call(64.0, 0.8)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=0 settles=0 "), std::string::npos)
    << shim_->settleLine();
}

// S6: 빈틈 없으면 정착하지 않는다. 검토 2: 회전 명령 한 번(빈틈 0.1 s)이어도 예측 |w| ≥ 0.3이면 정착한다
TEST_F(SettleTest, GapDecidesHandoffNotCycleCount)
{
  makeSettle();
  shim_->inject(63.95, 0.1, 0.5);
  EXPECT_TRUE(isInner(call(64.0, 0.8)));
  shim_->inject(64.03, 0.0, 0.8);
  EXPECT_TRUE(isInner(call(64.05, 0.8)));  // 빈틈 0.05 s
  shim_->inject(64.10, 0.0, 0.8);
  EXPECT_FALSE(isInner(call(64.15, 0.8)));  // 빈틈 0.1 s > 0.075: 한 주기 회전 뒤
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 "), std::string::npos)
    << shim_->settleLine();
}

// S7: 빈틈 + 회전 꼴이지만 예측 |w| < 0.3이면 넘김으로만 센다
TEST_F(SettleTest, NotWhenSpinIsLow)
{
  makeSettle();
  rotation(63.95, 0.2);
  EXPECT_TRUE(isInner(call(64.0, 0.2)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 "), std::string::npos)
    << shim_->settleLine();
}

// 검토 1: 남은 정착 회전을 발자국으로 검사한다. 시작에서 걸리면 정착하지 않고, 도중에 걸리면 끝낸다
TEST_F(SettleTest, CollisionCheckedSweep)
{
  makeSettle();
  rotation(63.95, 0.8);
  // 검사 범위: 지금 yaw부터 예측 yaw + (W²/(2a) + W·τ)까지
  DelayPredictor ref{DelayPredictor::Params()};
  for (int k = 6; k >= 0; --k) {
    ref.add(63.95 - 0.05 * k, 0.0, 0.8);
  }
  State s0;
  s0.x = 1.0;
  s0.y = 2.0;
  s0.yaw = 0.3;
  s0.w = 0.8;
  const Prediction want = ref.predictAt(s0, 64.0, 63.98);
  const double w = want.state.w;
  const double end = want.state.yaw + w * w / (2.0 * 2.0) + w * 0.065;
  EXPECT_FALSE(isInner(call(64.0, 0.8)));
  ASSERT_GE(shim_->cost_yaws.size(), 3u);
  EXPECT_NEAR(shim_->cost_yaws.front(), 0.3, 1e-9);
  EXPECT_NEAR(*std::max_element(shim_->cost_yaws.begin(), shim_->cost_yaws.end()), end, 1e-9);
  for (std::size_t i = 1; i < shim_->cost_yaws.size(); ++i) {
    EXPECT_LE(shim_->cost_yaws[i] - shim_->cost_yaws[i - 1], 0.05 + 1e-12);
  }
  // 도중에 걸림: 안쪽 명령, 정착 끝
  shim_->inject(64.001, 0.0, 0.7);
  shim_->cost_yaw_max = 0.31;
  EXPECT_TRUE(isInner(call(64.0 + kStep, 0.7)));
  shim_->cost_yaw_max = 1e9;
  EXPECT_TRUE(isInner(call(64.0 + 2 * kStep, 0.7)));  // 빈틈이 없으니 다시 시작하지 않는다
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

TEST_F(SettleTest, CollisionAtStartSkipsSettle)
{
  makeSettle();
  rotation(63.95, 0.8);
  shim_->cost_yaw_max = 0.35;
  EXPECT_TRUE(isInner(call(64.0, 0.8)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=0 timeouts=0 blocked=1 "),
    std::string::npos) << shim_->settleLine();
}

// 검토 3: 정착 중 한 주기 RotationShim 재개입(빈틈)이 보이면 앞 정착을 버리고 새 넘김으로 본다
TEST_F(SettleTest, ReengagementInvalidatesSettle)
{
  makeSettle();
  rotation(63.95, 0.8);
  auto c = call(64.0, 0.8);
  ASSERT_FALSE(isInner(c));
  shim_->inject(64.001, 0.0, c.twist.angular.z);
  c = call(64.0625, 0.7);
  ASSERT_FALSE(isInner(c));
  shim_->inject(64.0635, 0.0, c.twist.angular.z);
  shim_->inject(64.15, 0.0, -0.6);  // RotationShim이 반대로 한 주기
  c = call(64.1875, -0.9);  // 빈틈 0.125 s
  ASSERT_FALSE(isInner(c));
  EXPECT_LT(c.twist.angular.z, 0.0);  // 앞 w_prev(양수)로 이어 가지 않는다
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=2 settles=2 "), std::string::npos)
    << shim_->settleLine();
}

// 검토 5: reset 전의 명령으로는 정착을 시작하지 않는다. reset 뒤 새 회전 명령이면 시작한다
TEST_F(SettleTest, IgnoresCommandsBeforeReset)
{
  makeSettle();
  rotation(63.95, 0.8);
  shim_->fake_now = 64.0;
  shim_->reset();
  EXPECT_TRUE(isInner(call(64.05, 0.8)));
  shim_->inject(64.06, 0.0, 0.8);
  shim_->inject(64.11, 0.0, 0.8);
  EXPECT_FALSE(isInner(call(64.2, 0.8)));
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 "), std::string::npos)
    << shim_->settleLine();
}

// 마지막 명령이 오래됐으면(명령 hold 0.2 s 넘음) 넘김으로 보지 않는다
TEST_F(SettleTest, IgnoresStaleCommand)
{
  makeSettle();
  rotation(63.70, 0.8);
  EXPECT_TRUE(isInner(call(64.0, 0.8)));  // 마지막 명령이 0.3 s 전
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=0 "), std::string::npos) << shim_->settleLine();
}

// reset은 정착을 끝낸다
TEST_F(SettleTest, ResetEndsSettle)
{
  makeSettle();
  rotation(63.95, 0.8);
  EXPECT_FALSE(isInner(call(64.0, 0.8)));
  shim_->fake_now = 64.01;
  shim_->reset();
  shim_->inject(64.02, 0.1, 0.8);  // 그 사이 달리는 명령이 나갔다
  EXPECT_TRUE(isInner(call(64.0 + kStep, 0.8)));
}

// 실제 발자국 비용: costmap의 LETHAL 칸에 발자국이 걸리면 254 이상, costmap이 없으면 LETHAL
namespace
{
class RealCost : public pode_delay_comp::DelayCompShim
{
public:
  double cost(double x, double y, double yaw) {return footprintCost(x, y, yaw);}

protected:
  nav2_core::Controller::Ptr createInner(const std::string &) override
  {
    return std::make_shared<FakeController>();
  }
};
}  // namespace

TEST(Settle, RealFootprintCost)
{
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({{"X.inner_controller", std::string("fake::Ctl")},
      {"X.delay_comp_enabled", true}, {"X.delay_comp_settle_enabled", true}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_real_cost", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  {
    RealCost none;
    none.configure(node, "X", tf, nullptr);
    EXPECT_GE(none.cost(1.0, 1.0, 0.0), 254.0);
  }
  auto costmap = std::make_shared<nav2_costmap_2d::Costmap2DROS>("dc_real_cost_costmap");
  costmap->on_configure(rclcpp_lifecycle::State());
  auto * cm = costmap->getCostmap();
  ASSERT_GT(cm->getSizeInCellsY(), 0u);
  unsigned int mx, my;
  ASSERT_TRUE(cm->worldToMap(2.01, 0.5, mx, my));
  for (unsigned int j = 0; j < cm->getSizeInCellsY(); ++j) {
    cm->setCost(mx, j, nav2_costmap_2d::LETHAL_OBSTACLE);  // x 2.0~2.05의 벽
  }
  RealCost shim;
  shim.configure(node, "X", tf, costmap);
  EXPECT_LT(shim.cost(1.0, 1.0, 0.3), 254.0);
  EXPECT_GE(shim.cost(2.025, 1.0, 0.3), 254.0);
}

// S8: 정착 켬 + 지연 보상 끔, 범위 밖 값은 configure에서 거절(안쪽을 만들기 전에)
TEST(Configure, RejectsBadSettleParameters)
{
  const std::string ok = "fake::Ctl";
  const rclcpp::Parameter in{"X.inner_controller", ok};
  const rclcpp::Parameter dc{"X.delay_comp_enabled", true};
  const rclcpp::Parameter on{"X.delay_comp_settle_enabled", true};
  const std::vector<std::vector<rclcpp::Parameter>> bad{
    {in, on},
    {in, dc, on, {"X.delay_comp_settle_w_thresh", 0.0}},
    {in, dc, on, {"X.delay_comp_settle_w_thresh", 2.01}},
    {in, dc, on, {"X.delay_comp_settle_max_s", 0.0}},
    {in, dc, on, {"X.delay_comp_settle_max_s", 2.01}},
    {in, dc, on, {"X.delay_comp_settle_decel", 0.0}},
    {in, dc, on, {"X.delay_comp_settle_decel", 50.1}},
    {in, dc, on, {"X.delay_comp_settle_gap_s", 0.0}},
    {in, dc, on, {"X.delay_comp_settle_gap_s", 1.01}},
  };
  int i = 0;
  for (const auto & params : bad) {
    rclcpp::NodeOptions opts;
    opts.parameter_overrides(params);
    auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>(
      "dc_bad_settle_" + std::to_string(i), opts);
    auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
    Probe shim;
    EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error) << i;
    EXPECT_TRUE(shim.requested_type.empty()) << i;
    ++i;
  }
  // 범위 끝은 받는다
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({in, dc, on, {"X.delay_comp_settle_w_thresh", 2.0},
      {"X.delay_comp_settle_max_s", 2.0}, {"X.delay_comp_settle_decel", 50.0},
      {"X.delay_comp_settle_gap_s", 1.0}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_settle_edge", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  Probe shim;
  EXPECT_NO_THROW(shim.configure(node, "X", tf, nullptr));
}

// ---- 도착 단계 ----

namespace
{
constexpr double kAccelStep = 3.2 * 0.05;  // 회전 가속 3.2 rad/s² × 주기 0.05 s
}  // namespace

class ArriveTest : public SettleTest
{
protected:
  // 지연 0 · 나이 끔: 예측 구간 0이라 앞당긴 자세 = 받은 자세(1, 2, yaw 0.3)
  void makeArrive(bool arrive = true, bool settle = false, std::vector<rclcpp::Parameter> extra = {})
  {
    const std::string n = kName;
    std::vector<rclcpp::Parameter> p{{n + ".delay_comp_delay_s", 0.0},
      {n + ".delay_comp_use_stamp_age", false}, {n + ".delay_comp_arrive_enabled", arrive}};
    p.insert(p.end(), extra.begin(), extra.end());
    makeSettle(settle, p);
  }

  // 받은 자세에서 거리 d, 방향 차이 alpha인 끝점을 가진 경로를 넘긴다
  void goalAt(double d, double alpha, const std::string & frame = "odom")
  {
    nav_msgs::msg::Path path;
    path.header.frame_id = frame;
    path.poses.resize(2);
    path.poses[0].pose.position.x = 1.0;
    path.poses[0].pose.position.y = 2.0;
    path.poses[1].pose.position.x = 1.0 + d * std::cos(0.3 + alpha);
    path.poses[1].pose.position.y = 2.0 + d * std::sin(0.3 + alpha);
    shim_->setPlan(path);
  }
};

// R1: 끄면(기본) goal 안쪽에서도 안쪽 명령 그대로, 충돌 검사도 도착 줄도 없음
TEST_F(ArriveTest, OffKeepsInnerCommand)
{
  makeArrive(false);
  goalAt(0.05, 0.0);
  EXPECT_TRUE(sameAsInner(call(64.0, 0.0)));
  EXPECT_TRUE(shim_->cost_yaws.empty());
  shim_->deactivate();
  EXPECT_TRUE(shim_->arriveLine().empty()) << shim_->arriveLine();
  EXPECT_TRUE(shim_->settleLine().empty()) << shim_->settleLine();
  // 정착을 켜고 도착을 끈 경우도 goal 안쪽에서 안쪽 출력 그대로
  makeArrive(false, true);
  goalAt(0.05, 0.0);
  EXPECT_TRUE(sameAsInner(call(64.0, 0.0)));
  EXPECT_TRUE(sameAsInner(call(64.05, 0.0)));
  shim_->deactivate();
  EXPECT_TRUE(shim_->arriveLine().empty()) << shim_->arriveLine();
}

// R2: 0.15 m 밖이면 안쪽 명령, 검사도 하지 않는다. 경로가 없어도 안쪽 명령
TEST_F(ArriveTest, OutsideUsesInner)
{
  makeArrive();
  EXPECT_TRUE(isInner(call(64.0, 0.0)));
  goalAt(0.151, 0.0);
  EXPECT_TRUE(isInner(call(64.05, 0.0)));
  EXPECT_TRUE(shim_->cost_yaws.empty());
  shim_->deactivate();
  EXPECT_EQ(shim_->arriveLine(),
    "delay_comp_arrive FollowPathMPPI: entries=0 arrive_cycles=0 rotate_cycles=0 "
    "blocked_cycles=0");
}

// R3: 안이면 도착 명령 v = clamp(vx_max · d / 0.10, 0.08, 0.12), w = v · 2 sin α / d. 안쪽도 부른다
TEST_F(ArriveTest, InsideArriveCommand)
{
  makeArrive();
  goalAt(0.149, 0.0);  // 경계 바로 안(0.15는 부동소수로 넘칠 수 있다)
  auto c = call(64.0, 0.0);
  EXPECT_EQ(shim_->fake->computes, 1);
  EXPECT_EQ(c.header.frame_id, "fake_frame");
  EXPECT_NEAR(c.twist.linear.x, 0.12, 1e-12);
  EXPECT_NEAR(c.twist.angular.z, 0.0, 1e-9);
  EXPECT_EQ(c.twist.linear.y, 0.0);
  // 가까우면 min_v, 비스듬하면 pure pursuit 회전(가속 범위 안이 되게 지금 w를 맞춘다)
  goalAt(0.06, 0.3);
  const double w = 0.08 * 2.0 * std::sin(0.3) / 0.06;
  c = call(65.0, w);
  EXPECT_NEAR(c.twist.linear.x, 0.08, 1e-12);
  EXPECT_NEAR(c.twist.angular.z, w, 1e-9);
  // 중간: 0.12 · 0.08 / 0.10 = 0.096, |w| ≤ wz_max 1.0
  goalAt(0.08, -0.6);
  c = call(66.0, -1.0);
  EXPECT_NEAR(c.twist.linear.x, 0.096, 1e-12);
  EXPECT_NEAR(c.twist.angular.z, -1.0, 1e-12);
  // 충돌 검사: 앞당긴 자세에서 시작, 0.05 rad 이하 간격으로 0.5 s 굴린 자리
  ASSERT_GE(shim_->cost_yaws.size(), 11u);
  EXPECT_NEAR(shim_->cost_yaws.back(), 0.3 - 0.5, 1e-9);
}

// R4: |α| > 0.7이면 제자리 회전 v 0, w = sign(α) · 1.0
TEST_F(ArriveTest, LargeAlphaRotatesInPlace)
{
  for (const double a : {1.5, -1.5, 3.0}) {
    makeArrive();
    goalAt(0.10, a);
    const double w = std::copysign(1.0, a);
    const auto c = call(64.0, w);
    EXPECT_EQ(c.twist.linear.x, 0.0) << a;
    EXPECT_NEAR(c.twist.angular.z, w, 1e-12) << a;
    shim_->deactivate();
    EXPECT_NE(shim_->arriveLine().find("entries=1 arrive_cycles=1 rotate_cycles=1 "),
      std::string::npos) << shim_->arriveLine();
  }
  // 경계 0.7 이하는 주행
  makeArrive();
  goalAt(0.10, 0.69);
  EXPECT_GT(call(64.0, 1.0).twist.linear.x, 0.0);
}

// R5: 굴린 자리가 걸리면 그 주기는 안쪽 명령
TEST_F(ArriveTest, BlockedUsesInner)
{
  makeArrive();
  goalAt(0.10, 0.0);
  // 앞으로 6 cm 안에 벽: 처음 자리는 비고 굴린 끝자리만 걸린다
  shim_->cost_fn = [](double x, double, double) {return x > 1.0 + 0.05 ? 254.0 : 0.0;};
  EXPECT_TRUE(isInner(call(64.0, 0.0)));
  EXPECT_GT(shim_->cost_xs.size(), 1u);
  shim_->cost_fn = nullptr;
  EXPECT_FALSE(isInner(call(64.05, 0.0)));
  shim_->deactivate();
  EXPECT_EQ(shim_->arriveLine(),
    "delay_comp_arrive FollowPathMPPI: entries=1 arrive_cycles=1 rotate_cycles=0 "
    "blocked_cycles=1");
}

// R6: 정착 중이면 정착 명령이 먼저, 도착 단계는 그 주기에 끼지 않는다
TEST_F(ArriveTest, SettleComesFirst)
{
  makeArrive(true, true);
  goalAt(0.10, 0.0);
  rotation(63.95, 0.8);
  const auto c = call(64.0, 0.8);
  EXPECT_EQ(c.twist.linear.x, 0.0);
  EXPECT_NEAR(c.twist.angular.z, 0.8 - kDecelStep, 1e-12);
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=1 settles=1 "), std::string::npos)
    << shim_->settleLine();
  EXPECT_NE(shim_->arriveLine().find("entries=0 arrive_cycles=0 "), std::string::npos)
    << shim_->arriveLine();
}

// R7: 도착 회전(v 0)이 명령 토픽으로 돌아와도 빈틈 뒤 넘김으로 보지 않는다
TEST_F(ArriveTest, OwnArriveSpinIsNotHandoff)
{
  makeArrive(true, true);
  goalAt(0.10, 1.5);
  auto c = call(64.0, 1.0);
  ASSERT_EQ(c.twist.linear.x, 0.0);
  shim_->inject(64.01, c.twist.linear.x, c.twist.angular.z);
  c = call(64.1, 1.0);  // 빈틈 0.1 s > 0.075 s
  EXPECT_EQ(c.twist.linear.x, 0.0);
  EXPECT_NEAR(c.twist.angular.z, 1.0, 1e-12);
  shim_->deactivate();
  EXPECT_NE(shim_->settleLine().find("handoffs=0 settles=0 "), std::string::npos)
    << shim_->settleLine();
}

// R8: w 변화는 주기마다 3.2 · 0.05로 자른다. 바로 앞 주기면 그 출력, 빈틈 뒤면 앞당긴 w 기준
TEST_F(ArriveTest, AngularAccelClipped)
{
  makeArrive();
  goalAt(0.10, 1.5);
  EXPECT_NEAR(call(64.0, 0.0).twist.angular.z, kAccelStep, 1e-12);
  EXPECT_NEAR(call(64.05, 0.0).twist.angular.z, 2.0 * kAccelStep, 1e-12);
  EXPECT_NEAR(call(64.10, 0.0).twist.angular.z, 3.0 * kAccelStep, 1e-12);
  EXPECT_NEAR(call(64.6, 0.0).twist.angular.z, kAccelStep, 1e-12);  // 빈틈 0.5 s
  // 안쪽 명령(−0.456)에서 넘어올 때도 그 출력에서 자른다
  goalAt(0.5, 0.0);
  EXPECT_TRUE(isInner(call(64.65, 0.0)));
  goalAt(0.10, 0.0);
  EXPECT_NEAR(call(64.7, 0.0).twist.angular.z, -0.456 + kAccelStep, 1e-12);
}

// R8b: 바깥 RotationShim이 한 주기를 맡아 빈 뒤에는 지금 w에서 자른다(앞 shim 출력이 아님)
TEST_F(ArriveTest, AccelBaseAfterMissedCycle)
{
  makeArrive();
  goalAt(0.10, 1.5);
  EXPECT_NEAR(call(64.0, 0.0).twist.angular.z, kAccelStep, 1e-12);
  EXPECT_NEAR(call(64.10, 0.5).twist.angular.z, 0.5 + kAccelStep, 1e-12);
}

// R8c: 속도 한계도 도착 명령에 먹는다(절대값 · 백분율, 0이면 풀림). 안쪽에도 넘긴다
TEST_F(ArriveTest, SpeedLimitCapsArrive)
{
  makeArrive();
  goalAt(0.149, 0.0);
  shim_->setSpeedLimit(0.05, false);  // min_v 0.08보다 작아도 한계를 따른다
  EXPECT_NEAR(call(64.0, 0.0).twist.linear.x, 0.05, 1e-12);
  shim_->setSpeedLimit(50.0, true);  // vx_max 0.12의 절반
  EXPECT_NEAR(call(64.05, 0.0).twist.linear.x, 0.06, 1e-12);
  shim_->setSpeedLimit(0.0, false);
  EXPECT_NEAR(call(64.10, 0.0).twist.linear.x, 0.12, 1e-12);
  EXPECT_EQ(shim_->fake->speed_limits, 3);
  // 비스듬하면 곡률은 그대로: w = v · 2 sin α / d
  shim_->setSpeedLimit(0.05, false);
  goalAt(0.10, 0.3);
  const double w = 0.05 * 2.0 * std::sin(0.3) / 0.10;
  const auto c = call(65.0, w);
  EXPECT_NEAR(c.twist.linear.x, 0.05, 1e-12);
  EXPECT_NEAR(c.twist.angular.z, w, 1e-9);
}

// R9: 요약 줄 키(판정 도구가 arrive_cycles를 읽는다). 거리 밖으로 나갔다 오면 새로 들어감
TEST_F(ArriveTest, SummaryLine)
{
  makeArrive();
  goalAt(0.3, 0.0);
  call(64.0, 0.0);
  goalAt(0.10, 0.0);
  call(64.05, 0.0);
  goalAt(0.10, 1.5);
  call(64.10, 1.0);
  goalAt(0.3, 0.0);
  call(64.15, 0.0);
  goalAt(0.10, 0.0);
  shim_->cost_fn = [](double, double, double) {return 254.0;};
  call(64.20, 0.0);
  shim_->deactivate();
  const std::regex line(
    R"(^delay_comp_arrive FollowPathMPPI: entries=2 arrive_cycles=2 rotate_cycles=1 )"
    R"(blocked_cycles=1$)");
  EXPECT_TRUE(std::regex_match(shim_->arriveLine(), line)) << shim_->arriveLine();
}

// R10: 거리는 앞당긴 자세 기준
TEST_F(ArriveTest, UsesPredictedPose)
{
  const std::string n = kName;
  makeSettle(false, {{n + ".delay_comp_arrive_enabled", true}});  // 지연 0.055 s, 나이 0.02 s
  for (int k = 6; k >= 0; --k) {
    shim_->inject(63.95 - 0.05 * k, 0.12, 0.0);
  }
  goalAt(0.155, 0.0);  // 받은 자세에서는 밖, 앞당기면 약 1 cm 다가와 안
  shim_->fake_now = 64.0;
  auto v = vel();
  v.linear.x = 0.12;
  v.angular.z = 0.0;
  const auto c = shim_->computeVelocityCommands(pose(63.98), v, nullptr);
  EXPECT_FALSE(isInner(c));
  ASSERT_FALSE(shim_->cost_xs.empty());
  EXPECT_GT(shim_->cost_xs.front(), 1.005);  // 검사도 앞당긴 자리에서 시작
}

// R11: 경로가 다른 틀이면 tf로 바꾼다. 변환이 없으면 안쪽 명령
TEST_F(ArriveTest, GoalInOtherFrame)
{
  makeArrive();
  tf_->setUsingDedicatedThread(true);
  goalAt(0.10, 0.0, "map");
  EXPECT_TRUE(isInner(call(64.0, 0.0)));
  geometry_msgs::msg::TransformStamped t;
  t.header.frame_id = "odom";
  t.child_frame_id = "map";
  t.transform.translation.x = 0.5;  // map 원점이 odom에서 0.5 m 앞
  t.transform.rotation.w = 1.0;
  tf_->setTransform(t, "test", true);
  EXPECT_TRUE(isInner(call(64.05, 0.0)));  // odom에서 goal이 0.5 m 더 멀다
  nav_msgs::msg::Path path;
  path.header.frame_id = "map";
  path.poses.resize(1);
  path.poses[0].pose.position.x = 1.0 + 0.1 * std::cos(0.3) - 0.5;
  path.poses[0].pose.position.y = 2.0 + 0.1 * std::sin(0.3);
  shim_->setPlan(path);
  const auto c = call(65.0, 0.0);  // 빈틈 뒤라 가속 기준은 앞당긴 w 0
  EXPECT_NEAR(c.twist.linear.x, 0.12, 1e-9);
  EXPECT_NEAR(c.twist.angular.z, 0.0, 1e-9);
}

// R12: 속도 한계는 안쪽이 선언한 vx_max를 읽는다
TEST_F(ArriveTest, ReadsInnerSpeedLimit)
{
  const std::string n = kName;
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({{n + ".inner_controller", std::string("fake::Ctl")},
      {n + ".delay_comp_enabled", true}, {n + ".delay_comp_delay_s", 0.0},
      {n + ".delay_comp_use_stamp_age", false}, {n + ".delay_comp_arrive_enabled", true}});
  node_ = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_arrive_vx", opts);
  node_->declare_parameter(n + ".vx_max", 0.2);
  tf_ = std::make_shared<tf2_ros::Buffer>(node_->get_clock());
  shim_ = std::make_shared<Probe>();
  shim_->configure(node_, kName, tf_, nullptr);
  shim_->activate();
  goalAt(0.149, 0.0);  // 경계 바로 안(0.15는 부동소수로 넘칠 수 있다)
  EXPECT_NEAR(call(64.0, 0.0).twist.linear.x, 0.2, 1e-12);
  EXPECT_FALSE(node_->has_parameter(n + ".delay_comp_arrive_vx_max"));
  EXPECT_TRUE(node_->has_parameter(n + ".delay_comp_arrive_wz_max"));
}

TEST(Configure, ArriveParameters)
{
  const rclcpp::Parameter in{"X.inner_controller", std::string("fake::Ctl")};
  const rclcpp::Parameter dc{"X.delay_comp_enabled", true};
  const rclcpp::Parameter on{"X.delay_comp_arrive_enabled", true};
  const std::vector<std::vector<rclcpp::Parameter>> bad{
    {in, on},  // 지연 보상 없이 켬
    {in, dc, on, {"X.delay_comp_arrive_dist_m", 0.0}},
    {in, dc, on, {"X.delay_comp_arrive_min_v", 0.0}},
    {in, dc, on, {"X.delay_comp_arrive_min_v", 0.13}},  // vx_max 0.12보다 큼
    {in, dc, on, {"X.delay_comp_arrive_scale_dist_m", 0.0}},
    {in, dc, on, {"X.delay_comp_arrive_rotate_min_angle", 3.2}},
    {in, dc, on, {"X.delay_comp_arrive_rotate_w", 0.0}},
    {in, dc, on, {"X.delay_comp_arrive_max_angular_accel", 0.0}},
    {in, dc, on, {"X.delay_comp_arrive_check_s", 0.0}},
  };
  for (std::size_t i = 0; i < bad.size(); ++i) {
    rclcpp::NodeOptions opts;
    opts.parameter_overrides(bad[i]);
    auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>(
      "dc_bad_arrive_" + std::to_string(i), opts);
    auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
    Probe shim;
    EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error) << i;
  }
  // 끄면 수치는 선언하지 않는다(타입이 틀린 덮어쓰기로 실패하지 않는다)
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({in, dc, {"X.delay_comp_arrive_dist_m", std::string("abc")}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_arrive_off_types", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  Probe shim;
  EXPECT_NO_THROW(shim.configure(node, "X", tf, nullptr));
  EXPECT_FALSE(node->has_parameter("X.delay_comp_arrive_dist_m"));
  EXPECT_TRUE(node->has_parameter("X.delay_comp_arrive_enabled"));
}

// ---- controller_server처럼 이름으로 ----

TEST(Plugin, LoadsByName)
{
  pluginlib::ClassLoader<nav2_core::Controller> loader("nav2_core", "nav2_core::Controller");
  EXPECT_NO_THROW({
    auto c = loader.createSharedInstance("pode_delay_comp::DelayCompShim");
    EXPECT_NE(c, nullptr);
  });
}

// 14 · S10: RotationShim → TimingShim → DelayCompShim → MPPI를 같은 이름으로 겹쳐 불러온다(정착 · 도착 끔 · 켬)
class NestedTest : public ::testing::TestWithParam<bool> {};

TEST_P(NestedTest, NestedRotationTimingDelayCompMppi)
{
  const bool settle = GetParam();
  const std::string tag = settle ? "_settle" : "";
  const std::string n = kName;
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({
    {"controller_frequency", 20.0},  // MPPI는 model_dt 0.05 이하를 요구
    {n + ".primary_controller", std::string("pode_timing_shim::TimingShim")},
    {n + ".timed_controller", std::string("pode_delay_comp::DelayCompShim")},
    {n + ".inner_controller", std::string("nav2_mppi_controller::MPPIController")},
    {n + ".delay_comp_enabled", true},
    {n + ".angular_dist_threshold", 0.785},
    {n + ".forward_sampling_distance", 0.3},
    {n + ".rotate_to_heading_angular_vel", 1.0},
    {n + ".max_angular_accel", 3.2},
    {n + ".delay_comp_settle_enabled", settle},
    {n + ".delay_comp_arrive_enabled", settle},  // 켬: MPPI의 vx_max · wz_max를 읽는다
  });
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("dc_nested" + tag, opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  tf->setUsingDedicatedThread(true);
  auto costmap = std::make_shared<nav2_costmap_2d::Costmap2DROS>("dc_nested_costmap" + tag);
  costmap->set_parameter(rclcpp::Parameter("global_frame", std::string("map")));
  costmap->on_configure(rclcpp_lifecycle::State());

  pluginlib::ClassLoader<nav2_core::Controller> loader("nav2_core", "nav2_core::Controller");
  auto shim = loader.createSharedInstance(
    "nav2_rotation_shim_controller::RotationShimController");
  ASSERT_NO_THROW(shim->configure(node, kName, tf, costmap));
  EXPECT_NO_THROW(shim->activate());
  EXPECT_NO_THROW(shim->deactivate());
  EXPECT_NO_THROW(shim->cleanup());
}

INSTANTIATE_TEST_SUITE_P(Settle, NestedTest, ::testing::Values(false, true));

int main(int argc, char ** argv)
{
  ::testing::InitGoogleTest(&argc, argv);
  rclcpp::init(argc, argv);
  const int result = RUN_ALL_TESTS();
  rclcpp::shutdown();
  return result;
}
