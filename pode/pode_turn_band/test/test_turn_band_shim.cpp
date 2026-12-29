// TurnBandShim 시험
#include <gtest/gtest.h>

#include <array>
#include <cmath>
#include <functional>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "geometry_msgs/msg/transform_stamped.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "pode_turn_band/turn_band_shim.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_node.hpp"
#include "tf2_ros/buffer.h"

namespace
{

constexpr char kName[] = "FollowPathTB";
constexpr double kInnerV = 0.111;
constexpr double kInnerW = -0.222;

double deg(double d) {return d * M_PI / 180.0;}

// 직선: 29° 0.12 → 75° 0.03
double lineV(double a_deg) {return 0.12 - 0.09 * (a_deg - 29.0) / 46.0;}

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
    last_checker = gc;
    geometry_msgs::msg::TwistStamped out;
    out.header.frame_id = "inner_frame";
    out.twist.linear.x = kInnerV;
    out.twist.angular.z = kInnerW;
    return out;
  }
  bool cancel() override
  {
    ++cancels;
    return false;  // 기본값 true와 달라야 넘긴 것이 보인다
  }
  void setSpeedLimit(const double & l, const bool & pct) override
  {
    ++speed_limits;
    last_limit = l;
    last_pct = pct;
  }
  void reset() override {++resets;}

  int configures{0}, cleanups{0}, activates{0}, deactivates{0}, set_plans{0}, computes{0};
  int cancels{0}, speed_limits{0}, resets{0};
  double last_limit{0.0};
  bool last_pct{false};
  std::string name;
  const geometry_msgs::msg::PoseStamped * pose_ptr{nullptr};
  const geometry_msgs::msg::Twist * vel_ptr{nullptr};
  nav2_core::GoalChecker * last_checker{nullptr};
};

class Probe : public pode_turn_band::TurnBandShim
{
public:
  std::shared_ptr<FakeController> fake = std::make_shared<FakeController>();
  std::string requested_type;
  // 자세 (x, y, yaw)의 비용. 없으면 늘 비었음
  std::function<double(double, double, double)> cost_fn;
  int cost_calls{0};
  const std::string & summaryLine() const {return last_summary_line_;}
  const std::vector<geometry_msgs::msg::Point> & body() const {return body_;}

protected:
  nav2_core::Controller::Ptr createInner(const std::string & type) override
  {
    requested_type = type;
    return fake;
  }
  double footprintCost(double x, double y, double yaw) override
  {
    ++cost_calls;
    return cost_fn ? cost_fn(x, y, yaw) : 0.0;
  }
};

class TurnBandTest : public ::testing::Test
{
protected:
  void make(const std::vector<rclcpp::Parameter> & extra)
  {
    const std::string n = kName;
    std::vector<rclcpp::Parameter> params{
      {n + ".turn_band_inner_controller", std::string("fake::Ctl")}};
    params.insert(params.end(), extra.begin(), extra.end());
    rclcpp::NodeOptions opts;
    opts.parameter_overrides(params);
    node_ = std::make_shared<rclcpp_lifecycle::LifecycleNode>("tb_test", opts);
    tf_ = std::make_shared<tf2_ros::Buffer>(node_->get_clock());
    shim_ = std::make_shared<Probe>();
    shim_->configure(node_, kName, tf_, nullptr);
    shim_->activate();
  }

  void makeOn() {make({{std::string(kName) + ".turn_band_enabled", true}});}

  // 로봇은 (0, 0), yaw 0. 경로는 a_deg 방향 직선(왼쪽 +), 길이 len
  static nav_msgs::msg::Path plan(double a_deg, double len = 2.0, const std::string & frame = "odom")
  {
    nav_msgs::msg::Path p;
    p.header.frame_id = frame;
    for (double s = 0.0; s <= len + 1e-9; s += 0.05) {
      geometry_msgs::msg::PoseStamped q;
      q.header.frame_id = frame;
      q.pose.position.x = s * std::cos(deg(a_deg));
      q.pose.position.y = s * std::sin(deg(a_deg));
      q.pose.orientation.w = 1.0;
      p.poses.push_back(q);
    }
    return p;
  }

  static geometry_msgs::msg::PoseStamped pose()
  {
    geometry_msgs::msg::PoseStamped p;
    p.header.frame_id = "odom";
    p.pose.orientation.w = 1.0;
    return p;
  }

  static geometry_msgs::msg::Twist vel(double w)
  {
    geometry_msgs::msg::Twist v;
    v.linear.x = 0.1;
    v.angular.z = w;
    return v;
  }

  // a_deg 경로에서 받은 w가 길 쪽 1.0일 때 한 번 부른다
  geometry_msgs::msg::TwistStamped at(double a_deg)
  {
    shim_->setPlan(plan(a_deg));
    const auto p = pose();
    const auto v = vel(a_deg >= 0.0 ? 1.0 : -1.0);
    return shim_->computeVelocityCommands(p, v, nullptr);
  }

  bool passed(const geometry_msgs::msg::TwistStamped & out) const
  {
    return out.twist.linear.x == kInnerV && out.twist.angular.z == kInnerW &&
           out.header.frame_id == "inner_frame";
  }

  rclcpp_lifecycle::LifecycleNode::SharedPtr node_;
  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::shared_ptr<Probe> shim_;
};

}  // namespace

// 1: 꺼짐이면 같은 객체 · 같은 출력, 모든 호출을 넘긴다
TEST_F(TurnBandTest, DisabledPassesEverything)
{
  make({});
  auto & f = *shim_->fake;
  EXPECT_EQ(shim_->requested_type, "fake::Ctl");
  EXPECT_EQ(f.name, kName);
  EXPECT_EQ(f.configures, 1);
  EXPECT_EQ(f.activates, 1);
  shim_->setPlan(plan(50.0));  // 구간 안의 각이어도
  EXPECT_EQ(f.set_plans, 1);
  const auto p = pose();
  const auto v = vel(1.0);
  int gc_dummy = 0;
  auto * gc = reinterpret_cast<nav2_core::GoalChecker *>(&gc_dummy);
  const auto out = shim_->computeVelocityCommands(p, v, gc);
  EXPECT_TRUE(passed(out));
  EXPECT_EQ(f.pose_ptr, &p);
  EXPECT_EQ(f.vel_ptr, &v);
  EXPECT_EQ(f.last_checker, gc);
  EXPECT_EQ(shim_->cost_calls, 0);
  EXPECT_FALSE(shim_->cancel());
  EXPECT_EQ(f.cancels, 1);
  shim_->setSpeedLimit(42.0, true);
  EXPECT_EQ(f.speed_limits, 1);
  EXPECT_EQ(f.last_limit, 42.0);
  EXPECT_TRUE(f.last_pct);
  shim_->reset();
  EXPECT_EQ(f.resets, 1);
  shim_->deactivate();
  EXPECT_EQ(f.deactivates, 1);
  EXPECT_EQ(shim_->summaryLine(), "");
  shim_->cleanup();
  EXPECT_EQ(f.cleanups, 1);
}

// 꺼짐이면 수치 파라미터를 읽지 않는다(타입이 틀린 덮어쓰기로 실패하지 않음)
TEST_F(TurnBandTest, DisabledIgnoresNumericParameters)
{
  const std::string n = kName;
  EXPECT_NO_THROW(make({{n + ".turn_band_v_max", std::string("oops")},
      {n + ".turn_band_shape", std::string("oops")},
      {n + ".turn_band_knee_deg", std::string("oops")}, {n + ".turn_band_knee_v", std::string("oops")},
      {n + ".angular_dist_threshold", 0.5}}));
}

// 2: 각도별 속도
TEST_F(TurnBandTest, SpeedFollowsAngle)
{
  makeOn();
  EXPECT_TRUE(passed(at(28.99)));
  auto o = at(29.01);
  EXPECT_NEAR(o.twist.linear.x, 0.12, 1e-4);
  EXPECT_NEAR(o.twist.linear.x, lineV(29.01), 1e-6);
  o = at(30.0);
  EXPECT_NEAR(o.twist.linear.x, 0.118, 5e-4);
  EXPECT_NEAR(o.twist.linear.x, lineV(30.0), 1e-6);
  o = at(52.0);
  EXPECT_NEAR(o.twist.linear.x, 0.075, 1e-6);
  o = at(74.99);
  EXPECT_NEAR(o.twist.linear.x, 0.03, 1e-4);
  EXPECT_TRUE(passed(at(75.01)));  // 75° 넘음: 바깥 RotationShim 몫
  EXPECT_TRUE(passed(at(120.0)));
  EXPECT_TRUE(passed(at(5.0)));
}

// 곡선 지수 p(turn_band_shape, 사용자 12-13 14:45): v = v_min + (v_max - v_min)(1 - t)^p
TEST(BandSpeed, ShapeOneIsTheLineBitForBit)
{
  pode_turn_band::TurnBandShim::Params p;
  p.min_rad = deg(29.0);
  p.max_rad = deg(75.0);
  EXPECT_EQ(p.shape, 1.0);  // 기본값
  for (double a = 29.0; a <= 75.0; a += 0.25) {
    const double f = (deg(a) - p.min_rad) / (p.max_rad - p.min_rad);
    EXPECT_EQ(pode_turn_band::TurnBandShim::bandSpeed(p, deg(a)), p.v_max - (p.v_max - p.v_min) * f) << a;
  }
}

TEST(BandSpeed, ShapeCurves)
{
  using pode_turn_band::TurnBandShim;
  TurnBandShim::Params p;
  p.min_rad = deg(20.0);
  p.max_rad = deg(75.0);
  const double want2[4] = {0.090, 0.067, 0.049, 0.037};
  const double want3[4] = {0.079, 0.053, 0.039, 0.032};
  for (int i = 0; i < 4; ++i) {
    p.shape = 2.0;
    EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(30.0 + 10.0 * i)), want2[i], 1e-3) << "p 2, " << 30 + 10 * i;
    p.shape = 3.0;
    EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(30.0 + 10.0 * i)), want3[i], 1e-3) << "p 3, " << 30 + 10 * i;
  }
  for (double s : {1.0, 2.0, 3.0, 5.0}) {
    p.shape = s;
    EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(20.0)), 0.12, 1e-12) << s;
    EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(75.0)), 0.03, 1e-12) << s;
    EXPECT_LT(TurnBandShim::bandSpeed(p, deg(19.9)), 0.0) << s;
    EXPECT_LT(TurnBandShim::bandSpeed(p, deg(75.1)), 0.0) << s;
    double last = 1.0;
    for (double a = 20.0; a <= 75.0; a += 0.5) {  // 각이 커지면 느려지기만 하고 [v_min, v_max] 안
      const double v = TurnBandShim::bandSpeed(p, deg(a));
      EXPECT_LE(v, last) << s << ", " << a;
      EXPECT_GE(v, 0.03 - 1e-12);
      EXPECT_LE(v, 0.12 + 1e-12);
      last = v;
    }
  }
}

// 꺾인 직선(turn_band_knee_deg · turn_band_knee_v, 사용자 12-13 15:20): min → knee에서 v_max → knee_v, knee → max에서 knee_v → v_min
TEST(BandSpeed, KneeOffIsUnchanged)
{
  pode_turn_band::TurnBandShim::Params p;
  p.min_rad = deg(29.0);
  p.max_rad = deg(75.0);
  EXPECT_EQ(p.knee_rad, 0.0);  // 기본값 = 끔
  for (double a = 29.0; a <= 75.0; a += 0.25) {
    const double f = (deg(a) - p.min_rad) / (p.max_rad - p.min_rad);
    EXPECT_EQ(pode_turn_band::TurnBandShim::bandSpeed(p, deg(a)), p.v_max - (p.v_max - p.v_min) * f) << a;
  }
}

TEST(BandSpeed, KneeLines)
{
  using pode_turn_band::TurnBandShim;
  TurnBandShim::Params p;
  p.min_rad = deg(20.0);
  p.max_rad = deg(75.0);
  p.knee_rad = deg(30.0);
  p.knee_v = 0.06;
  const double at_deg[6] = {25.0, 30.0, 40.0, 50.0, 60.0, 75.0};
  const double want[6] = {0.090, 0.060, 0.053, 0.047, 0.040, 0.030};
  for (int i = 0; i < 6; ++i) {
    EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(at_deg[i])), want[i], 1e-3) << at_deg[i];
  }
  EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(20.0)), 0.12, 1e-12);
  EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(30.0)), 0.06, 1e-12);
  EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(30.0) + 1e-9), 0.06, 1e-9);  // 꺾이는 곳 양쪽이 이어진다(Codex 12-13 15:2x)
  EXPECT_NEAR(TurnBandShim::bandSpeed(p, deg(30.0) - 1e-9), 0.06, 1e-9);
  EXPECT_LT(TurnBandShim::bandSpeed(p, deg(19.9)), 0.0);
  EXPECT_LT(TurnBandShim::bandSpeed(p, deg(75.1)), 0.0);
  double last = TurnBandShim::bandSpeed(p, deg(20.0));
  for (double a = 20.0; a <= 75.0; a += 0.25) {  // 꺾이는 곳에서도 이어지고, 각이 커지면 느려지기만
    const double v = TurnBandShim::bandSpeed(p, deg(a));
    EXPECT_LE(v, last + 1e-12) << a;
    EXPECT_LE(last - v, 0.0015 + 1e-12) << a;  // 0.25°마다 많아야 (0.12 - 0.06)/10 · 0.25 = 0.0015 내려감
    last = v;
  }
}

TEST_F(TurnBandTest, KneeFromParameter)
{
  const std::string n = kName;
  make({{n + ".turn_band_enabled", true}, {n + ".turn_band_min_deg", 20.0},
      {n + ".turn_band_knee_deg", 30.0}, {n + ".turn_band_knee_v", 0.06}});
  EXPECT_NEAR(at(40.0).twist.linear.x, 0.06 - 0.03 * 10.0 / 45.0, 1e-6);
  EXPECT_NEAR(at(25.0).twist.linear.x, 0.09, 1e-6);
}

// 노드 파라미터로 켠 곡선이 명령 속도에 들어간다
TEST_F(TurnBandTest, ShapeFromParameter)
{
  const std::string n = kName;
  make({{n + ".turn_band_enabled", true}, {n + ".turn_band_min_deg", 20.0},
      {n + ".turn_band_shape", 2.0}});
  const double t = (40.0 - 20.0) / 55.0;
  EXPECT_NEAR(at(40.0).twist.linear.x, 0.03 + 0.09 * (1.0 - t) * (1.0 - t), 1e-6);
  EXPECT_TRUE(passed(at(19.9)));
}

TEST(BandSpeed, Line)
{
  pode_turn_band::TurnBandShim::Params p;
  p.min_rad = deg(29.0);
  p.max_rad = deg(75.0);
  EXPECT_NEAR(pode_turn_band::TurnBandShim::bandSpeed(p, deg(29.0)), 0.12, 1e-9);
  EXPECT_NEAR(pode_turn_band::TurnBandShim::bandSpeed(p, deg(75.0)), 0.03, 1e-9);
  EXPECT_NEAR(pode_turn_band::TurnBandShim::bandSpeed(p, deg(30.0)), 0.11804, 1e-5);
  EXPECT_LT(pode_turn_band::TurnBandShim::bandSpeed(p, deg(28.9)), 0.0);
  EXPECT_LT(pode_turn_band::TurnBandShim::bandSpeed(p, deg(75.1)), 0.0);
}

// 3: 회전 상한 · 방향 · 가속 한계
TEST_F(TurnBandTest, TurnTowardPathCappedAndRateLimited)
{
  makeOn();
  EXPECT_NEAR(at(40.0).twist.angular.z, 1.0, 1e-9);
  EXPECT_NEAR(at(-40.0).twist.angular.z, -1.0, 1e-9);
  EXPECT_NEAR(at(-40.0).twist.linear.x, lineV(40.0), 1e-6);
  const auto p = pose();
  shim_->setPlan(plan(40.0));
  auto v = vel(0.0);
  // 받은 w 0에서 3.2 rad/s² × 0.05 s만큼만
  EXPECT_NEAR(shim_->computeVelocityCommands(p, v, nullptr).twist.angular.z, 0.16, 1e-9);
  v = vel(1.5);
  // 가속 한계 안이어도 상한 1.0을 넘지 않는다
  EXPECT_NEAR(shim_->computeVelocityCommands(p, v, nullptr).twist.angular.z, 1.0, 1e-9);
  shim_->setPlan(plan(-40.0));
  v = vel(-3.0);
  EXPECT_NEAR(shim_->computeVelocityCommands(p, v, nullptr).twist.angular.z, -1.0, 1e-9);
}

// 4: 원호가 254에 닿으면 감속
TEST_F(TurnBandTest, ArcHitSlowsDown)
{
  makeOn();
  // 30°, w 1.0: 0.5236 s 돌 때까지 v 0.118이면 x 약 0.059, v/2면 약 0.030
  shim_->cost_fn = [](double x, double, double) {return x > 0.045 ? 254.0 : 0.0;};
  const auto o = at(30.0);
  EXPECT_NEAR(o.twist.linear.x, lineV(30.0) / 2.0, 1e-9);
  EXPECT_NEAR(o.twist.angular.z, 1.0, 1e-9);
  EXPECT_EQ(shim_->fake->computes, 0);
}

// 감속해도 닿으면 제자리 회전
TEST_F(TurnBandTest, ArcHitFallsBackToRotateInPlace)
{
  makeOn();
  shim_->cost_fn = [](double x, double, double) {return x > 1e-4 ? 254.0 : 0.0;};
  const auto o = at(30.0);
  EXPECT_EQ(o.twist.linear.x, 0.0);
  EXPECT_NEAR(o.twist.angular.z, 1.0, 1e-9);
  EXPECT_EQ(shim_->fake->computes, 0);
}

// 받은 w가 반대쪽이라 명령 w도 반대쪽이면 각이 줄지 않으므로 check_s 끝까지 본다
TEST_F(TurnBandTest, ArcAwayFromPathChecksFullHorizon)
{
  makeOn();
  // 30° 왼쪽, 받은 w −1.0 → 명령 w −0.84. |a|/|w| = 0.62 s에서 끝내면 x 약 0.072만 보고,
  // 1.0 s 끝까지 보면 x 약 0.104까지 본다
  shim_->cost_fn = [](double x, double, double) {return x > 0.09 ? 254.0 : 0.0;};
  shim_->setPlan(plan(30.0));
  const auto p = pose();
  const auto v = vel(-1.0);
  const auto o = shim_->computeVelocityCommands(p, v, nullptr);
  EXPECT_NEAR(o.twist.angular.z, -0.84, 1e-9);
  EXPECT_NEAR(o.twist.linear.x, lineV(30.0) / 2.0, 1e-9);
}

// 제자리 회전도 닿으면 안쪽(MPPI)에 넘긴다
TEST_F(TurnBandTest, RotationHitPassesToInner)
{
  makeOn();
  shim_->cost_fn = [](double, double, double) {return 254.0;};
  EXPECT_TRUE(passed(at(30.0)));
  EXPECT_EQ(shim_->fake->computes, 1);
  shim_->deactivate();
  EXPECT_NE(shim_->summaryLine().find("blocked_cycles=1"), std::string::npos)
    << shim_->summaryLine();
}

// 253(LETHAL 아래)은 닿음이 아니다
TEST_F(TurnBandTest, InscribedIsNotHit)
{
  makeOn();
  shim_->cost_fn = [](double, double, double) {return 253.0;};
  EXPECT_NEAR(at(30.0).twist.linear.x, lineV(30.0), 1e-9);
}

// 5: goal 가까이 · 빈 경로 · 틀을 못 옮김은 안쪽
TEST_F(TurnBandTest, GoalNearEmptyPlanOrNoTransformPassesToInner)
{
  makeOn();
  const auto p = pose();
  const auto v = vel(1.0);
  shim_->setPlan(plan(50.0, 0.15));
  EXPECT_TRUE(passed(shim_->computeVelocityCommands(p, v, nullptr)));
  shim_->setPlan(nav_msgs::msg::Path());
  EXPECT_TRUE(passed(shim_->computeVelocityCommands(p, v, nullptr)));
  shim_->setPlan(plan(50.0, 2.0, "map"));  // tf 없음
  EXPECT_TRUE(passed(shim_->computeVelocityCommands(p, v, nullptr)));
  shim_->deactivate();
  EXPECT_NE(shim_->summaryLine().find("goal_skip_cycles=1"), std::string::npos)
    << shim_->summaryLine();
  EXPECT_NE(shim_->summaryLine().find("calls=3"), std::string::npos) << shim_->summaryLine();
}

// 각은 경로 첫 점에서 0.15 m 이상 떨어진 첫 점으로 잰다(RotationShim과 같음)
TEST_F(TurnBandTest, AngleFromSampledPoint)
{
  makeOn();
  // 처음 0.1 m는 똑바로, 그 뒤 60° 쪽: 0.15 m 점은 꺾인 뒤라 구간에 든다
  nav_msgs::msg::Path path;
  path.header.frame_id = "odom";
  const double pts[][2] = {{0.0, 0.0}, {0.05, 0.0}, {0.10, 0.0},
    {0.10 + 0.1 * std::cos(deg(60.0)), 0.1 * std::sin(deg(60.0))}, {1.0, 1.5}};
  for (const auto & q : pts) {
    geometry_msgs::msg::PoseStamped s;
    s.header.frame_id = "odom";
    s.pose.position.x = q[0];
    s.pose.position.y = q[1];
    s.pose.orientation.w = 1.0;
    path.poses.push_back(s);
  }
  shim_->setPlan(path);
  const auto p = pose();
  const auto v = vel(1.0);
  const auto o = shim_->computeVelocityCommands(p, v, nullptr);
  const double a = std::atan2(pts[3][1], pts[3][0]) * 180.0 / M_PI;
  EXPECT_NEAR(o.twist.linear.x, lineV(a), 1e-6);
}

// 길을 받은 뒤 로봇이 나아가 경로 첫 점이 몸 뒤에 남아도, 각은 몸에 가장 가까운 점부터 0.15 m 간 점으로 잰다
// (Codex 12-13 16:1x: 첫 점 기준이면 다음 길이 올 때까지 지나온 점을 본다. Gazebo 판 구간마다 0.9 ~ 2.1 s)
TEST_F(TurnBandTest, AngleFromThePointNearestTheRobot)
{
  makeOn();
  // (-0.5, 0)에서 (0.10, 0)까지 똑바로, 그 뒤 70° 쪽. 로봇은 (0, 0): 첫 점 기준 점(-0.35, 0)은 몸 뒤라 구간 밖
  nav_msgs::msg::Path path;
  path.header.frame_id = "odom";
  std::vector<std::array<double, 2>> pts;
  for (double x = -0.5; x <= 0.10 + 1e-9; x += 0.05) {
    pts.push_back({x, 0.0});
  }
  for (int i = 1; i <= 6; ++i) {
    pts.push_back({0.10 + 0.05 * i * std::cos(deg(70.0)), 0.05 * i * std::sin(deg(70.0))});
  }
  for (const auto & q : pts) {
    geometry_msgs::msg::PoseStamped s;
    s.header.frame_id = "odom";
    s.pose.position.x = q[0];
    s.pose.position.y = q[1];
    s.pose.orientation.w = 1.0;
    path.poses.push_back(s);
  }
  shim_->setPlan(path);
  const auto o = shim_->computeVelocityCommands(pose(), vel(1.0), nullptr);
  // 가장 가까운 점 (0, 0)에서 0.15 m 이상 떨어진 첫 점
  std::array<double, 2> want = pts.back();
  for (const auto & q : pts) {
    if (q[0] > -1e-9 && std::hypot(q[0], q[1]) >= 0.15) {
      want = q;
      break;
    }
  }
  const double a = std::atan2(want[1], want[0]) * 180.0 / M_PI;
  ASSERT_GT(a, 29.0);  // 기본 구간 29 ~ 75°(lineV)
  ASSERT_LT(a, 75.0);
  EXPECT_FALSE(passed(o));
  EXPECT_NEAR(o.twist.linear.x, lineV(a), 1e-6);
}

// 가장 가까운 점은 몸과 첫 점의 거리 + sampling_m만큼의 길 안에서만 찾는다: 길이 몸 옆으로 되돌아와도
// 아직 가지 않은 뒤 구간으로 건너뛰지 않는다(Codex 12-13 16:4x)
TEST_F(TurnBandTest, NearestPointSkipsALaterStretchThatPassesByTheRobot)
{
  makeOn();
  // 지금 구간은 y = -0.02를 따라 동쪽. 길은 크게 돌아 나중에 y = x + 0.005 대각선(45°)으로 로봇 바로 옆을 지난다.
  // 경로 전체에서 찾으면 대각선 점(0, 0.005)을 골라 46° 띠 명령을 내고, 지금 구간에서 찾으면 각이 -8° 안팎이라 안쪽에 넘긴다
  std::vector<std::array<double, 2>> pts;
  for (int i = 0; i <= 13; ++i) {pts.push_back({-0.05 + 0.05 * i, -0.02});}   // 동쪽, (0.60, -0.02)까지
  for (int j = 1; j <= 8; ++j) {pts.push_back({0.60, -0.02 + 0.05 * j});}     // 북쪽, (0.60, 0.38)까지
  for (int i = 1; i <= 18; ++i) {pts.push_back({0.60 - 0.05 * i, 0.38});}     // 서쪽, (-0.30, 0.38)까지
  for (int j = 1; j <= 13; ++j) {pts.push_back({-0.30, 0.38 - 0.05 * j});}    // 남쪽, (-0.30, -0.27)까지
  for (int i = 0; i <= 10; ++i) {                                              // 북동쪽 대각선
    const double x = -0.25 + 0.05 * i;
    pts.push_back({x, x + 0.005});
  }
  nav_msgs::msg::Path path;
  path.header.frame_id = "odom";
  for (const auto & q : pts) {
    geometry_msgs::msg::PoseStamped s;
    s.header.frame_id = "odom";
    s.pose.position.x = q[0];
    s.pose.position.y = q[1];
    s.pose.orientation.w = 1.0;
    path.poses.push_back(s);
  }
  shim_->setPlan(path);
  const auto o = shim_->computeVelocityCommands(pose(), vel(1.0), nullptr);
  EXPECT_TRUE(passed(o));
}

// 경로가 map, 로봇이 odom일 때(Gazebo · 실물과 같은 틀): 가장 가까운 점은 로봇을 map으로 옮겨 찾아야 한다.
// 로봇은 경로 중간에 있어, 옮기지 않거나 거꾸로 옮기면 첫 점을 골라 몸 뒤를 보고 안쪽에 넘긴다(Codex 12-13 18:1x)
TEST_F(TurnBandTest, PathInMapRobotInOdomFindsTheNearestPointInMap)
{
  makeOn();
  geometry_msgs::msg::TransformStamped t;
  t.header.frame_id = "map";
  t.child_frame_id = "odom";
  t.transform.translation.x = 0.5;
  t.transform.translation.y = 0.6;
  t.transform.rotation.w = 1.0;
  tf_->setTransform(t, "test", true);
  // map에서 (0, 0.6) → (0.6, 0.6) 직선, 그 뒤 70° 쪽. 로봇은 odom (0, 0) = map (0.5, 0.6)
  std::vector<std::array<double, 2>> pts;
  for (int i = 0; i <= 12; ++i) {pts.push_back({0.05 * i, 0.6});}
  for (int i = 1; i <= 6; ++i) {
    pts.push_back({0.6 + 0.05 * i * std::cos(deg(70.0)), 0.6 + 0.05 * i * std::sin(deg(70.0))});
  }
  nav_msgs::msg::Path path;
  path.header.frame_id = "map";
  for (const auto & q : pts) {
    geometry_msgs::msg::PoseStamped s;
    s.header.frame_id = "map";
    s.pose.position.x = q[0];
    s.pose.position.y = q[1];
    s.pose.orientation.w = 1.0;
    path.poses.push_back(s);
  }
  shim_->setPlan(path);
  const auto o = shim_->computeVelocityCommands(pose(), vel(1.0), nullptr);
  // map에서 몸에 가장 가까운 점 (0.5, 0.6)부터 0.15 m 이상 떨어진 첫 점
  std::array<double, 2> want = pts.back();
  for (std::size_t i = 11; i < pts.size(); ++i) {
    if (std::hypot(pts[i][0] - 0.5, pts[i][1] - 0.6) >= 0.15) {
      want = pts[i];
      break;
    }
  }
  const double a = std::atan2(want[1] - 0.6, want[0] - 0.5) * 180.0 / M_PI;
  ASSERT_GT(a, 29.0);
  ASSERT_LT(a, 75.0);
  EXPECT_FALSE(passed(o));
  EXPECT_NEAR(o.twist.linear.x, lineV(a), 1e-6);
}

// 속도 한계도 구간 v를 자른다
TEST_F(TurnBandTest, SpeedLimitCapsBand)
{
  makeOn();
  shim_->setSpeedLimit(0.05, false);
  EXPECT_EQ(shim_->fake->speed_limits, 1);
  EXPECT_NEAR(at(30.0).twist.linear.x, 0.05, 1e-9);
  shim_->setSpeedLimit(50.0, true);
  EXPECT_NEAR(at(30.0).twist.linear.x, 0.06, 1e-9);
  shim_->setSpeedLimit(0.0, false);
  EXPECT_NEAR(at(30.0).twist.linear.x, lineV(30.0), 1e-9);
}

// 몸 직사각형
TEST_F(TurnBandTest, BodyRectangle)
{
  makeOn();
  const auto & b = shim_->body();
  ASSERT_EQ(b.size(), 4u);
  double x0 = 1, x1 = -1, y0 = 1, y1 = -1;
  for (const auto & q : b) {
    x0 = std::min(x0, q.x);
    x1 = std::max(x1, q.x);
    y0 = std::min(y0, q.y);
    y1 = std::max(y1, q.y);
  }
  EXPECT_NEAR(x0, -0.078, 1e-9);
  EXPECT_NEAR(x1, 0.042, 1e-9);
  EXPECT_NEAR(y0, -0.056, 1e-9);
  EXPECT_NEAR(y1, 0.056, 1e-9);
}

TEST_F(TurnBandTest, SummaryCountsBandCycles)
{
  makeOn();
  at(40.0);
  shim_->cost_fn = [](double x, double, double) {return x > 0.03 ? 254.0 : 0.0;};
  at(40.0);
  shim_->cost_fn = [](double x, double, double) {return x > 1e-4 ? 254.0 : 0.0;};
  at(40.0);
  shim_->deactivate();
  const auto & s = shim_->summaryLine();
  EXPECT_NE(s.find("band_cycles=3"), std::string::npos) << s;
  EXPECT_NE(s.find("slowed_cycles=1"), std::string::npos) << s;
  EXPECT_NE(s.find("rotate_cycles=1"), std::string::npos) << s;
}

// 잘못된 파라미터는 configure에서 실패
using rparam = rclcpp::Parameter;
TEST(Configure, RejectsBadParameters)
{
  const std::string n = kName;
  // thr >= 0이면 바깥 RotationShim이 한 것처럼 angular_dist_threshold를 먼저 선언한다
  const auto attempt = [&](const std::vector<rclcpp::Parameter> & ps, double thr = -1.0) {
      rclcpp::NodeOptions opts;
      opts.parameter_overrides(ps);
      auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("tb_cfg", opts);
      if (thr >= 0.0) {
        node->declare_parameter(n + ".angular_dist_threshold", thr);
      }
      auto tf = std::make_shared<tf2_ros::Buffer>(node->get_clock());
      auto shim = std::make_shared<Probe>();
      shim->configure(node, kName, tf, nullptr);
    };
  const rclcpp::Parameter inner{n + ".turn_band_inner_controller", std::string("fake::Ctl")};
  const rclcpp::Parameter on{n + ".turn_band_enabled", true};
  EXPECT_THROW(attempt({}), std::runtime_error);
  EXPECT_THROW(attempt({{n + ".turn_band_inner_controller",
      std::string("pode_turn_band::TurnBandShim")}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_min_deg", 80.0}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_v_min", 0.2}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_w", 0.0}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_check_s", 0.0}}), std::runtime_error);
  // 곡선 지수는 1 ~ 5만
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_shape", 0.99}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_shape", 5.01}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_shape", std::nan("")}}), std::runtime_error);
  EXPECT_NO_THROW(attempt({inner, on, {n + ".turn_band_shape", 1.0}}));
  EXPECT_NO_THROW(attempt({inner, on, {n + ".turn_band_shape", 5.0}}));
  // 꺾인 직선: 켜면(knee_deg > 0) min < knee < max, v_min <= knee_v <= v_max, shape 1만
  const rparam knee40{n + ".turn_band_knee_deg", 40.0};
  const rparam kv06{n + ".turn_band_knee_v", 0.06};
  EXPECT_NO_THROW(attempt({inner, on, knee40, kv06}));
  EXPECT_NO_THROW(attempt({inner, on, {n + ".turn_band_knee_deg", 0.0}, {n + ".turn_band_shape", 2.0}}));
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_knee_deg", 29.0}, kv06}), std::runtime_error);  // = min
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_knee_deg", 75.0}, kv06}), std::runtime_error);  // = max
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_knee_deg", -5.0}, kv06}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, knee40, {n + ".turn_band_knee_v", 0.13}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, knee40, {n + ".turn_band_knee_v", 0.02}}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, knee40}), std::runtime_error);  // knee_v를 주지 않음
  const double nan = std::numeric_limits<double>::quiet_NaN();
  EXPECT_THROW(attempt({inner, on, {n + ".turn_band_knee_deg", nan}, kv06}), std::runtime_error);
  EXPECT_THROW(attempt({inner, on, knee40, {n + ".turn_band_knee_v", nan}}), std::runtime_error);
  EXPECT_NO_THROW(attempt({inner, on, knee40, {n + ".turn_band_knee_v", 0.03}}));  // = v_min
  EXPECT_NO_THROW(attempt({inner, on, knee40, {n + ".turn_band_knee_v", 0.12}}));  // = v_max
  EXPECT_THROW(attempt({inner, on, knee40, kv06, {n + ".turn_band_shape", 2.0}}), std::runtime_error);
  // 바깥 RotationShim 문턱이 구간 위 끝(75°)과 다르면 틈이 생긴다
  EXPECT_THROW(attempt({inner, on}, 0.5), std::runtime_error);
  EXPECT_NO_THROW(attempt({inner, on}, 1.309));
  EXPECT_NO_THROW(attempt({inner}, 0.5));  // 꺼짐이면 보지 않는다
  EXPECT_NO_THROW(attempt({inner, on}));
}

int main(int argc, char ** argv)
{
  ::testing::InitGoogleTest(&argc, argv);
  rclcpp::init(argc, argv);
  const int result = RUN_ALL_TESTS();
  rclcpp::shutdown();
  return result;
}
