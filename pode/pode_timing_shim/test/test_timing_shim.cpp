// TimingShim 시험: 가짜 controller로 넘기기 · 통계 · 예외 · 요약 줄, 이름으로 불러오기, RotationShim 안 배치
#include <gtest/gtest.h>

#include <atomic>
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <deque>
#include <memory>
#include <regex>
#include <stdexcept>
#include <string>
#include <thread>
#include <vector>

#include "nav2_core/controller_exceptions.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "pode_timing_shim/timing_shim.hpp"
#include "pode_timing_shim/timing_stats.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_node.hpp"
#include "rcutils/logging.h"
#include "std_msgs/msg/float32.hpp"
#include "tf2_ros/buffer.h"

using pode_timing_shim::HistogramStats;
using pode_timing_shim::Summary;
using pode_timing_shim::WindowStats;
using pode_timing_shim::nearestRank;

namespace
{

constexpr char kName[] = "FollowPathMPPI";

// 부른 함수와 인자를 남기는 가짜. compute는 줄 세운 지연만큼 자고, 원하면 예외를 던진다
class FakeController : public nav2_core::Controller
{
public:
  void configure(
    const rclcpp_lifecycle::LifecycleNode::WeakPtr & p, std::string n,
    std::shared_ptr<tf2_ros::Buffer> t, std::shared_ptr<nav2_costmap_2d::Costmap2DROS> c) override
  {
    ++configures;
    parent = p;
    name = n;
    tf = t;
    costmap = c;
  }
  void cleanup() override {++cleanups;}
  void activate() override {++activates;}
  void deactivate() override {++deactivates;}
  void setPlan(const nav_msgs::msg::Path & path) override
  {
    ++set_plans;
    plan_size = path.poses.size();
  }
  geometry_msgs::msg::TwistStamped computeVelocityCommands(
    const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & vel,
    nav2_core::GoalChecker * gc) override
  {
    ++computes;
    last_pose_x = pose.pose.position.x;
    last_vel_x = vel.linear.x;
    last_checker = gc;
    if (!delays_ms.empty()) {
      std::this_thread::sleep_for(std::chrono::duration<double, std::milli>(delays_ms.front()));
      delays_ms.pop_front();
    }
    if (throw_next) {
      throw nav2_core::NoValidControl("fake failure");
    }
    geometry_msgs::msg::TwistStamped out;
    out.twist.linear.x = 0.123;
    return out;
  }
  bool cancel() override
  {
    ++cancels;
    return false;  // 기본값 true와 달라야 넘긴 것이 보인다
  }
  void setSpeedLimit(const double & l, const bool & p) override
  {
    ++speed_limits;
    speed_limit = l;
    percentage = p;
  }
  void reset() override {++resets;}

  int configures{0}, cleanups{0}, activates{0}, deactivates{0}, set_plans{0}, computes{0};
  int cancels{0}, speed_limits{0}, resets{0};
  rclcpp_lifecycle::LifecycleNode::WeakPtr parent;
  std::string name;
  std::shared_ptr<tf2_ros::Buffer> tf;
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap;
  std::size_t plan_size{0};
  double last_pose_x{0.0}, last_vel_x{0.0};
  nav2_core::GoalChecker * last_checker{nullptr};
  double speed_limit{0.0};
  bool percentage{false};
  std::deque<double> delays_ms;
  bool throw_next{false};
};

// 감쌀 controller를 가짜로 바꾸고 통계를 본다
class TimingShimProbe : public pode_timing_shim::TimingShim
{
public:
  std::shared_ptr<FakeController> fake = std::make_shared<FakeController>();
  std::string requested_type;

  Summary windowSummary() {return window_.summarize();}
  Summary totalSummary() const {return total_.summarize();}
  const std::string & lastWindowLine() const {return last_window_line_;}
  const std::string & lastTotalLine() const {return last_total_line_;}

protected:
  nav2_core::Controller::Ptr createTimed(const std::string & type) override
  {
    requested_type = type;
    return fake;
  }
};

// RotationShim · RPP · MPPI가 허용치를 묻는 goal checker
class StubGoalChecker : public nav2_core::GoalChecker
{
public:
  void initialize(
    const rclcpp_lifecycle::LifecycleNode::WeakPtr &, const std::string &,
    const std::shared_ptr<nav2_costmap_2d::Costmap2DROS>) override {}
  void reset() override {}
  bool isGoalReached(
    const geometry_msgs::msg::Pose &, const geometry_msgs::msg::Pose &,
    const geometry_msgs::msg::Twist &) override {return false;}
  bool getTolerances(geometry_msgs::msg::Pose & pose, geometry_msgs::msg::Twist & vel) override
  {
    pose.position.x = 0.05;
    pose.position.y = 0.05;
    vel = geometry_msgs::msg::Twist();
    return true;
  }
};

// <이름>/compute_ms를 받아 센다
class ComputeListener
{
public:
  explicit ComputeListener(const std::string & topic)
  {
    node_ = std::make_shared<rclcpp::Node>("compute_listener");
    sub_ = node_->create_subscription<std_msgs::msg::Float32>(
      topic, 10, [this](std_msgs::msg::Float32::ConstSharedPtr m) {
        ++count;
        last = m->data;
      });
    exec_.add_node(node_);
  }
  // 받을 때까지 call()을 거듭 부르며 돌린다(발견 전에 낸 것은 잃을 수 있다)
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
  std::atomic<int> count{0};
  std::atomic<float> last{0.0f};

private:
  rclcpp::Node::SharedPtr node_;
  rclcpp::Subscription<std_msgs::msg::Float32>::SharedPtr sub_;
  rclcpp::executors::SingleThreadedExecutor exec_;
};

}  // namespace

// ---- 통계 계산 ----

TEST(Stats, NearestRank)
{
  EXPECT_EQ(nearestRank(0.95, 20), 19u);
  EXPECT_EQ(nearestRank(0.50, 20), 10u);
  EXPECT_EQ(nearestRank(0.50, 1), 1u);
  EXPECT_EQ(nearestRank(0.50, 2), 1u);
  EXPECT_EQ(nearestRank(0.95, 1), 1u);
  EXPECT_EQ(nearestRank(0.95, 200), 190u);
  EXPECT_EQ(nearestRank(0.5, 0), 0u);
}

TEST(Stats, WindowExactPercentiles)
{
  WindowStats w;
  w.reserve(64);
  for (int v = 20; v >= 1; --v) {  // 거꾸로 넣어도 같다
    w.add(v, 15.0);
  }
  const auto s = w.summarize();
  EXPECT_EQ(s.n, 20u);
  EXPECT_DOUBLE_EQ(s.p50, 10.0);
  EXPECT_DOUBLE_EQ(s.p95, 19.0);
  EXPECT_DOUBLE_EQ(s.max, 20.0);
  EXPECT_EQ(s.over_slow, 5u);  // 16..20, 15는 넘지 않음
  // 요약해도 표본은 남는다
  EXPECT_EQ(w.count(), 20u);
  w.clear();
  EXPECT_EQ(w.summarize().n, 0u);
  EXPECT_DOUBLE_EQ(w.summarize().max, 0.0);
}

TEST(Stats, HistogramPercentilesWithinOneBin)
{
  HistogramStats h(0.1, 2000.0);
  for (int v = 1; v <= 20; ++v) {
    h.add(v, 15.0);
  }
  const auto s = h.summarize();
  EXPECT_EQ(s.n, 20u);
  EXPECT_NEAR(s.p50, 10.0, 0.1 + 1e-9);
  EXPECT_GE(s.p50, 10.0 - 1e-9);
  EXPECT_NEAR(s.p95, 19.0, 0.1 + 1e-9);
  EXPECT_DOUBLE_EQ(s.max, 20.0);
  EXPECT_EQ(s.over_slow, 5u);
}

TEST(Stats, HistogramOverflowReportsMax)
{
  HistogramStats h(0.1, 10.0);
  h.add(1.0, 50.0);
  h.add(3000.0, 50.0);
  const auto s = h.summarize();
  EXPECT_DOUBLE_EQ(s.p95, 3000.0);
  EXPECT_DOUBLE_EQ(s.max, 3000.0);
  EXPECT_EQ(s.over_slow, 1u);
  h.clear();
  EXPECT_EQ(h.summarize().n, 0u);
}

TEST(Stats, SummaryLineFormat)
{
  Summary s;
  s.n = 200;
  s.p50 = 12.3;
  s.p95 = 20.1;
  s.max = 31.0;
  s.over_slow = 0;
  EXPECT_EQ(
    pode_timing_shim::formatSummary("timing", kName, s, "window_s", 10.0, 50.0),
    "timing FollowPathMPPI: n=200 p50=12.30 p95=20.10 max=31.00 over_slow=0 window_s=10.0 "
    "slow_ms=50.0");
}

// ---- 가짜를 품은 플러그인 ----

class TimingShimTest : public ::testing::Test
{
protected:
  void make(double period_s, double slow_ms = 50.0, const std::string & level = "")
  {
    rclcpp::NodeOptions opts;
    std::vector<rclcpp::Parameter> params{
      {std::string(kName) + ".timed_controller", std::string("fake::Controller")},
      {std::string(kName) + ".summary_period_s", period_s},
      {std::string(kName) + ".slow_ms", slow_ms},
    };
    if (!level.empty()) {
      params.emplace_back(std::string(kName) + ".summary_level", level);
    }
    opts.parameter_overrides(params);
    node_ = std::make_shared<rclcpp_lifecycle::LifecycleNode>("timing_test", opts);
    tf_ = std::make_shared<tf2_ros::Buffer>(node_->get_clock());
    shim_ = std::make_shared<TimingShimProbe>();
    shim_->configure(node_, kName, tf_, nullptr);
    shim_->activate();
  }

  geometry_msgs::msg::TwistStamped call()
  {
    geometry_msgs::msg::PoseStamped pose;
    pose.pose.position.x = 1.5;
    geometry_msgs::msg::Twist vel;
    vel.linear.x = 0.1;
    return shim_->computeVelocityCommands(pose, vel, &checker_);
  }

  rclcpp_lifecycle::LifecycleNode::SharedPtr node_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<TimingShimProbe> shim_;
  StubGoalChecker checker_;
};

TEST_F(TimingShimTest, ForwardsEveryCall)
{
  make(1000.0);
  auto & f = *shim_->fake;
  EXPECT_EQ(shim_->requested_type, "fake::Controller");
  EXPECT_EQ(f.configures, 1);
  EXPECT_EQ(f.name, kName);  // 같은 이름으로: 감싼 controller의 파라미터가 그대로
  EXPECT_EQ(f.parent.lock(), node_);
  EXPECT_EQ(f.tf, tf_);
  EXPECT_EQ(f.activates, 1);

  nav_msgs::msg::Path path;
  path.poses.resize(7);
  shim_->setPlan(path);
  EXPECT_EQ(f.set_plans, 1);
  EXPECT_EQ(f.plan_size, 7u);

  const auto cmd = call();
  EXPECT_EQ(f.computes, 1);
  EXPECT_DOUBLE_EQ(cmd.twist.linear.x, 0.123);
  EXPECT_DOUBLE_EQ(f.last_pose_x, 1.5);
  EXPECT_DOUBLE_EQ(f.last_vel_x, 0.1);
  EXPECT_EQ(f.last_checker, &checker_);

  EXPECT_FALSE(shim_->cancel());
  EXPECT_EQ(f.cancels, 1);
  shim_->setSpeedLimit(0.42, true);
  EXPECT_EQ(f.speed_limits, 1);
  EXPECT_DOUBLE_EQ(f.speed_limit, 0.42);
  EXPECT_TRUE(f.percentage);
  shim_->reset();
  EXPECT_EQ(f.resets, 1);
  shim_->deactivate();
  EXPECT_EQ(f.deactivates, 1);
  shim_->cleanup();
  EXPECT_EQ(f.cleanups, 1);
}

TEST_F(TimingShimTest, DelayedFakeGivesStats)
{
  make(1000.0, 50.0);
  auto & f = *shim_->fake;
  for (int i = 0; i < 18; ++i) {
    f.delays_ms.push_back(2.0);
  }
  f.delays_ms.push_back(60.0);
  f.delays_ms.push_back(60.0);
  for (int i = 0; i < 20; ++i) {
    call();
  }
  // sleep는 늦게 깰 수만 있으므로 아래 끝은 정확하고 위 끝은 여유를 둔다
  for (const auto & s : {shim_->windowSummary(), shim_->totalSummary()}) {
    EXPECT_EQ(s.n, 20u);
    EXPECT_GE(s.p50, 2.0);
    EXPECT_LT(s.p50, 30.0);
    EXPECT_GE(s.p95, 60.0);  // 20개 중 19번째 = 60 ms 쪽
    EXPECT_GE(s.max, 60.0);
    EXPECT_LT(s.max, 120.0);
    EXPECT_EQ(s.over_slow, 2u);
  }
  EXPECT_TRUE(shim_->lastWindowLine().empty());  // 창(1000 s)이 아직 차지 않음
}

TEST_F(TimingShimTest, ExceptionPassesThroughAndIsTimed)
{
  make(1000.0);
  auto & f = *shim_->fake;
  f.delays_ms.push_back(5.0);
  f.throw_next = true;
  EXPECT_THROW(call(), nav2_core::NoValidControl);
  const auto s = shim_->totalSummary();
  EXPECT_EQ(s.n, 1u);
  EXPECT_GE(s.max, 5.0);
  // 다음 호출은 다시 정상
  f.throw_next = false;
  EXPECT_DOUBLE_EQ(call().twist.linear.x, 0.123);
  EXPECT_EQ(shim_->totalSummary().n, 2u);
}

TEST_F(TimingShimTest, WindowAndTotalLines)
{
  make(0.0);  // 창 0 s: 호출마다 요약 줄
  shim_->fake->delays_ms.push_back(3.0);
  call();
  const std::regex window(
    R"(^timing FollowPathMPPI: n=1 p50=(\d+\.\d\d) p95=\1 max=\1 over_slow=0 )"
    R"(window_s=\d+\.\d slow_ms=50\.0 total_n=1$)");
  EXPECT_TRUE(std::regex_match(shim_->lastWindowLine(), window)) << shim_->lastWindowLine();
  call();
  EXPECT_EQ(shim_->windowSummary().n, 0u);  // 줄을 남기면 창을 비운다
  // total_n은 configure 이후 누적 호출 수: 분석에서 실행 경계를 잡는다
  EXPECT_NE(shim_->lastWindowLine().find(" n=1 "), std::string::npos);
  EXPECT_NE(shim_->lastWindowLine().find(" total_n=2"), std::string::npos)
    << shim_->lastWindowLine();
  shim_->deactivate();
  const std::regex total(
    R"(^timing_total FollowPathMPPI: n=2 p50=\d+\.\d\d p95=\d+\.\d\d max=\d+\.\d\d )"
    R"(over_slow=0 span_s=\d+\.\d slow_ms=50\.0$)");
  EXPECT_TRUE(std::regex_match(shim_->lastTotalLine(), total)) << shim_->lastTotalLine();
}

TEST_F(TimingShimTest, WindowLineAfterPeriod)
{
  make(0.05);
  shim_->fake->delays_ms.assign(5, 15.0);
  for (int i = 0; i < 5; ++i) {
    call();
  }
  // 15 ms × 5: 넷째 호출(60 ms)에서 창이 찬다
  EXPECT_FALSE(shim_->lastWindowLine().empty());
  EXPECT_LT(shim_->windowSummary().n, 5u);
  EXPECT_EQ(shim_->totalSummary().n, 5u);
}

TEST_F(TimingShimTest, PublishesComputeMs)
{
  make(1000.0);
  ComputeListener listener(std::string("/") + kName + "/compute_ms");
  ASSERT_TRUE(listener.waitFor([this]() {call();}));
  EXPECT_GE(listener.last.load(), 0.0f);
  EXPECT_LT(listener.last.load(), 50.0f);
}

TEST_F(TimingShimTest, NoPublishWhenInactive)
{
  make(1000.0);
  ComputeListener listener(std::string("/") + kName + "/compute_ms");
  // 먼저 활성 상태에서 받아 연결이 섰음을 확인한다(아니면 아래 확인이 헛돈다)
  ASSERT_TRUE(listener.waitFor([this]() {call();}));
  // 누적 수는 deactivate 앞의 수 + 비활성 동안 부른 수와 같아야 한다
  // (deactivate가 수를 지우거나 비활성 호출을 빼면 잡힌다)
  const auto before = shim_->totalSummary().n;
  shim_->deactivate();
  listener.count = 0;
  std::size_t inactive_calls = 0;
  EXPECT_FALSE(listener.waitFor([&]() {call(); ++inactive_calls;}, 0.5));
  ASSERT_GT(inactive_calls, 0u);
  EXPECT_EQ(shim_->totalSummary().n, before + inactive_calls);
}

TEST(Configure, MissingTimedControllerThrows)
{
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("timing_missing");
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  pode_timing_shim::TimingShim shim;
  EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error);
}

TEST(Configure, UnknownSummaryLevelThrows)
{
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({
    {"X.timed_controller", std::string("fake::Controller")},
    {"X.summary_level", std::string("debug")},
  });
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("timing_level", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  TimingShimProbe shim;
  EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error);
  // 감쌀 controller를 만들기 전에 거절
  EXPECT_TRUE(shim.requested_type.empty()) << shim.requested_type;
  EXPECT_EQ(shim.fake->configures, 0);
}

// 요약 줄이 실제로 어느 수준으로 나가는지 rcutils 출력 처리기로 잡는다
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
  if (std::string(buf).rfind("timing", 0) == 0) {
    g_logged.emplace_back(severity, buf);
  }
  if (g_prev_handler) {
    g_prev_handler(location, severity, name, timestamp, format, args);
  }
}
}  // namespace

class SummaryLevelTest : public TimingShimTest, public ::testing::WithParamInterface<std::string>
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

TEST_P(SummaryLevelTest, WindowAndTotalLinesAtLevel)
{
  const std::string level = GetParam();
  make(0.0, 50.0, level);  // 창 0 s: 호출마다 창 줄
  call();
  shim_->deactivate();
  const int want = level == "warn" ? RCUTILS_LOG_SEVERITY_WARN : RCUTILS_LOG_SEVERITY_INFO;
  ASSERT_EQ(g_logged.size(), 2u);
  EXPECT_EQ(g_logged[0].second.rfind("timing FollowPathMPPI: ", 0), 0u);
  EXPECT_EQ(g_logged[1].second.rfind("timing_total FollowPathMPPI: ", 0), 0u);
  for (const auto & [severity, text] : g_logged) {
    EXPECT_EQ(severity, want) << text;
  }
}

// ""는 파라미터를 주지 않은 경우(기본 info)
INSTANTIATE_TEST_SUITE_P(Levels, SummaryLevelTest, ::testing::Values("", "info", "warn"));

TEST(Configure, SelfAsTimedControllerThrows)
{
  rclcpp::NodeOptions opts;
  opts.parameter_overrides({{"X.timed_controller", std::string("pode_timing_shim::TimingShim")}});
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("timing_self", opts);
  auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
  pode_timing_shim::TimingShim shim;
  EXPECT_THROW(shim.configure(node, "X", tf, nullptr), std::runtime_error);
}

// ---- controller_server처럼 이름으로 ----

TEST(Plugin, LoadsByName)
{
  pluginlib::ClassLoader<nav2_core::Controller> loader("nav2_core", "nav2_core::Controller");
  EXPECT_NO_THROW({
    auto c = loader.createSharedInstance("pode_timing_shim::TimingShim");
    EXPECT_NE(c, nullptr);
  });
}

// ---- RotationShim 안 배치: 같은 이름으로 중첩 configure ----

class NestedTest : public ::testing::TestWithParam<std::string>
{
protected:
  void SetUp() override
  {
    const std::string n = kName;
    rclcpp::NodeOptions opts;
    opts.parameter_overrides({
      {"controller_frequency", 20.0},  // controller_server 값(MPPI는 model_dt 0.05 이하를 요구)
      {n + ".primary_controller", std::string("pode_timing_shim::TimingShim")},
      {n + ".timed_controller", GetParam()},
      {n + ".angular_dist_threshold", 0.785},
      {n + ".forward_sampling_distance", 0.3},
      {n + ".rotate_to_heading_angular_vel", 1.0},
      {n + ".max_angular_accel", 3.2},
      // RPP 값(MPPI는 읽지 않음)
      {n + ".desired_linear_vel", 0.12},
      {n + ".lookahead_dist", 0.10},
      {n + ".use_rotate_to_heading", false},
      {n + ".transform_tolerance", 0.2},
    });
    node_ = std::make_shared<rclcpp_lifecycle::LifecycleNode>("nested_test", opts);
    tf_ = std::make_shared<tf2_ros::Buffer>(node_->get_clock());
    tf_->setUsingDedicatedThread(true);
    costmap_ = std::make_shared<nav2_costmap_2d::Costmap2DROS>("nested_costmap");
    costmap_->set_parameter(rclcpp::Parameter("global_frame", std::string("map")));
    costmap_->on_configure(rclcpp_lifecycle::State());

    geometry_msgs::msg::TransformStamped t;
    t.header.frame_id = "map";
    t.child_frame_id = "base_link";
    t.transform.translation.x = 1.0;
    t.transform.translation.y = 2.0;
    t.transform.rotation.w = 1.0;
    tf_->setTransform(t, "test", true);

    path_.header.frame_id = "map";
    for (int i = 0; i <= 40; ++i) {
      geometry_msgs::msg::PoseStamped p;
      p.header.frame_id = "map";
      p.pose.position.x = 1.0 + 0.05 * i;
      p.pose.position.y = 2.0;
      p.pose.orientation.w = 1.0;
      path_.poses.push_back(p);
    }
  }

  rclcpp_lifecycle::LifecycleNode::SharedPtr node_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_;
  nav_msgs::msg::Path path_;
  StubGoalChecker checker_;
};

TEST_P(NestedTest, RotationShimWrapsTimingShimWithoutRecursion)
{
  pluginlib::ClassLoader<nav2_core::Controller> loader("nav2_core", "nav2_core::Controller");
  auto shim = loader.createSharedInstance(
    "nav2_rotation_shim_controller::RotationShimController");
  // 같은 이름 FollowPathMPPI로 RotationShim → TimingShim → 감쌀 controller
  ASSERT_NO_THROW(shim->configure(node_, kName, tf_, costmap_));
  shim->activate();
  shim->setPlan(path_);

  ComputeListener listener(std::string("/") + kName + "/compute_ms");
  geometry_msgs::msg::PoseStamped pose;
  pose.header.frame_id = "map";
  pose.header.stamp = node_->now();
  pose.pose.position.x = 1.0;
  pose.pose.position.y = 2.0;
  pose.pose.orientation.w = 1.0;
  geometry_msgs::msg::Twist vel;
  vel.linear.x = 0.1;
  geometry_msgs::msg::TwistStamped cmd;
  // 길이 로봇 앞으로 곧게: RotationShim은 돌지 않고 품은 TimingShim을 부른다
  ASSERT_TRUE(listener.waitFor([&]() {cmd = shim->computeVelocityCommands(pose, vel, &checker_);}));
  EXPECT_GT(cmd.twist.linear.x, 0.0);
  shim->deactivate();
  shim->cleanup();
}

INSTANTIATE_TEST_SUITE_P(
  Timed, NestedTest,
  ::testing::Values(
    std::string("nav2_regulated_pure_pursuit_controller::RegulatedPurePursuitController"),
    std::string("nav2_mppi_controller::MPPIController")));

int main(int argc, char ** argv)
{
  ::testing::InitGoogleTest(&argc, argv);
  rclcpp::init(argc, argv);
  const int result = RUN_ALL_TESTS();
  rclcpp::shutdown();
  return result;
}
