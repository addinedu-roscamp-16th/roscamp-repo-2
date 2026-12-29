// CenterShim 시험: 진짜 RPP를 안에 넣고 급행 통로를 달린다.
// 바퀴가 미끄러져 AMCL이 틀린 경우(2026-12-16 실물 두 번)를 흉내 낸다
#include <gtest/gtest.h>

#include <algorithm>
#include <cmath>
#include <deque>
#include <memory>
#include <random>
#include <string>
#include <vector>

#include "geometry_msgs/msg/transform_stamped.hpp"
#include "nav2_costmap_2d/costmap_2d_ros.hpp"
#include "pode_rpp_center/center_shim.hpp"
#include "rclcpp/rclcpp.hpp"
#include "rclcpp_lifecycle/lifecycle_node.hpp"
#include "tf2_ros/buffer.h"

namespace
{
constexpr char kRpp[] =
  "nav2_regulated_pure_pursuit_controller::RegulatedPurePursuitController";
constexpr double kDt = 0.05;
constexpr double kHalfBody = 0.056;

// 실물 general_goal_checker의 허용 거리만 준다
class Checker : public nav2_core::GoalChecker
{
public:
  void initialize(
    const rclcpp_lifecycle::LifecycleNode::WeakPtr &, const std::string &,
    const std::shared_ptr<nav2_costmap_2d::Costmap2DROS>) override {}
  void reset() override {}
  bool isGoalReached(
    const geometry_msgs::msg::Pose &, const geometry_msgs::msg::Pose &,
    const geometry_msgs::msg::Twist &) override {return false;}
  bool getTolerances(geometry_msgs::msg::Pose & p, geometry_msgs::msg::Twist &) override
  {
    p.position.x = p.position.y = 0.05;
    return true;
  }
};

struct Seg {double x0, y0, x1, y1;};

// 급행: 진열대 A(남)와 북쪽 벽, 서쪽 · 동쪽 벽
std::vector<Seg> arena()
{
  return {{-0.05, 0.987, 2.1, 0.987}, {0.77, 0.791, 1.57, 0.791}, {0.77, 0.741, 1.57, 0.741},
    {0.77, 0.741, 0.77, 0.791}, {1.57, 0.741, 1.57, 0.791}, {0.0, 0.0, 0.0, 1.0},
    {2.05, 0.0, 2.05, 1.0}, {0.0, 0.0, 2.05, 0.0}};
}

struct Pose {double x, y, yaw;};

Pose mul(const Pose & a, const Pose & b)
{
  return {a.x + std::cos(a.yaw) * b.x - std::sin(a.yaw) * b.y,
    a.y + std::sin(a.yaw) * b.x + std::cos(a.yaw) * b.y,
    std::remainder(a.yaw + b.yaw, 2.0 * M_PI)};
}

Pose inv(const Pose & a)
{
  return {-(std::cos(a.yaw) * a.x + std::sin(a.yaw) * a.y),
    std::sin(a.yaw) * a.x - std::cos(a.yaw) * a.y, -a.yaw};
}

struct Case
{
  bool shim{true};
  double slip{0.0};  // 1 m 갈 때 바퀴 계산보다 왼쪽으로 더 도는 각 (rad)
  double start_y{0.886};
  bool walls{true};
  bool split{false};  // O_X에서 다음 조각으로 넘긴다
  bool turn_back{false};  // 통로 가운데서 동쪽으로 가는 경로로 바꾼다
  double end_x{0.285};
  double amcl{0.25};  // 0.15 m마다 AMCL이 고치는 비율
};

struct Outcome
{
  double min_y{9.0}, max_y{-9.0};  // 통로 안 실제 자리
  double top_side{0.0}, top_w{0.0}, top_w_step{0.0};
  double end_side{0.0}, end_x{9.0};
  bool arrived{false};
  double side_after_turn{9.0};
  std::vector<double> w;
};

class CenterShimTest : public ::testing::Test
{
protected:
  static void SetUpTestSuite() {rclcpp::init(0, nullptr);}
  static void TearDownTestSuite() {rclcpp::shutdown();}

  void tfSet(const std::string & a, const std::string & b, const Pose & p, double t, bool st)
  {
    geometry_msgs::msg::TransformStamped m;
    m.header.frame_id = a;
    m.child_frame_id = b;
    m.header.stamp = rclcpp::Time(static_cast<int64_t>(t * 1e9), RCL_ROS_TIME);
    m.transform.translation.x = p.x;
    m.transform.translation.y = p.y;
    m.transform.rotation.z = std::sin(0.5 * p.yaw);
    m.transform.rotation.w = std::cos(0.5 * p.yaw);
    tf_->setTransform(m, "test", st);
  }

  static nav_msgs::msg::Path line(double x0, double y0, double x1, double y1)
  {
    nav_msgs::msg::Path p;
    p.header.frame_id = "map";
    const double len = std::hypot(x1 - x0, y1 - y0);
    const double yaw = std::atan2(y1 - y0, x1 - x0);
    const int n = static_cast<int>(len / 0.02);
    for (int i = 0; i <= n; ++i) {
      geometry_msgs::msg::PoseStamped q;
      q.header = p.header;
      q.pose.position.x = x0 + (x1 - x0) * i / n;
      q.pose.position.y = y0 + (y1 - y0) * i / n;
      q.pose.orientation.z = std::sin(0.5 * yaw);
      q.pose.orientation.w = std::cos(0.5 * yaw);
      p.poses.push_back(q);
    }
    return p;
  }

  sensor_msgs::msg::LaserScan::SharedPtr scan(const Pose & truth, double t, bool walls)
  {
    auto s = std::make_shared<sensor_msgs::msg::LaserScan>();
    s->header.frame_id = "laser";
    s->header.stamp = rclcpp::Time(static_cast<int64_t>(t * 1e9), RCL_ROS_TIME);
    s->angle_min = -M_PI;
    s->angle_increment = 2.0 * M_PI / 720.0;
    s->scan_time = 0.1;
    s->range_min = 0.02;
    s->range_max = 12.0;
    const Pose l = mul(truth, {-0.017, 0.0, M_PI});
    std::normal_distribution<double> noise(0.0, 0.002);
    for (int i = 0; i < 720; ++i) {
      const double a = l.yaw + s->angle_min + i * s->angle_increment;
      const double dx = std::cos(a), dy = std::sin(a);
      double best = INFINITY;
      for (const auto & g : walls ? arena() : std::vector<Seg>()) {
        const double ex = g.x1 - g.x0, ey = g.y1 - g.y0, den = dx * ey - dy * ex;
        if (std::abs(den) < 1e-9) {
          continue;
        }
        const double r = ((g.x0 - l.x) * ey - (g.y0 - l.y) * ex) / den;
        const double u = ((g.x0 - l.x) * dy - (g.y0 - l.y) * dx) / den;
        if (r > 0.0 && u >= 0.0 && u <= 1.0) {
          best = std::min(best, r);
        }
      }
      s->ranges.push_back(static_cast<float>(best + noise(rng_)));
    }
    return s;
  }

  Outcome drive(const Case & c)
  {
    static int serial = 0;
    const std::string tag = std::to_string(serial++);
    rng_.seed(3);
    auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("center_test" + tag);
    auto clock = node->get_clock();
    EXPECT_EQ(rcl_enable_ros_time_override(clock->get_clock_handle()), RCL_RET_OK);
    double t = 100.0;
    const auto setTime = [&] {
        (void)!rcl_set_ros_time_override(clock->get_clock_handle(), static_cast<int64_t>(t * 1e9));
      };
    setTime();
    tf_ = std::make_shared<tf2_ros::Buffer>(clock);
    tf_->setUsingDedicatedThread(true);
    auto costmap = std::make_shared<nav2_costmap_2d::Costmap2DROS>("center_costmap" + tag);
    costmap->set_parameter(rclcpp::Parameter("global_frame", std::string("odom")));
    costmap->set_parameter(rclcpp::Parameter("robot_base_frame", std::string("base")));
    costmap->set_parameter(rclcpp::Parameter("width", 8));
    costmap->set_parameter(rclcpp::Parameter("height", 8));
    costmap->set_parameter(rclcpp::Parameter("origin_x", -4.0));
    costmap->set_parameter(rclcpp::Parameter("origin_y", -4.0));
    costmap->on_configure(rclcpp_lifecycle::State());

    // 실물 FollowPath 값(nav2_params.yaml, 고정 경로 충돌 검사 끔)
    const std::string n = "FollowPath.";
    const auto set = [&](const std::string & k, auto v) {node->declare_parameter(n + k, v);};
    set("desired_linear_vel", 0.12);
    set("lookahead_dist", 0.10);
    set("min_lookahead_dist", 0.10);
    set("max_lookahead_dist", 0.25);
    set("lookahead_time", 0.8);
    set("use_velocity_scaled_lookahead_dist", true);
    set("rotate_to_heading_angular_vel", 1.0);
    set("transform_tolerance", 0.2);
    set("min_approach_linear_velocity", 0.08);
    set("approach_velocity_scaling_dist", 0.10);
    set("use_collision_detection", false);
    set("use_regulated_linear_velocity_scaling", true);
    set("use_cost_regulated_linear_velocity_scaling", false);
    set("regulated_linear_scaling_min_radius", 0.25);
    set("regulated_linear_scaling_min_speed", 0.05);
    set("use_rotate_to_heading", true);
    set("rotate_to_heading_min_angle", 0.70);
    set("max_angular_accel", 3.2);
    set("max_robot_pose_search_dist", 1.4875);

    nav2_core::Controller::Ptr ctl;
    pode_rpp_center::CenterShim * shim = nullptr;
    pluginlib::ClassLoader<nav2_core::Controller> loader("nav2_core", "nav2_core::Controller");
    if (c.shim) {
      set("center_inner_controller", std::string(kRpp));
      auto s = std::make_shared<pode_rpp_center::CenterShim>();
      shim = s.get();
      ctl = s;
    } else {
      ctl = loader.createSharedInstance(kRpp);
    }

    Pose truth{1.60, c.start_y, M_PI};
    Pose odom{0.0, 0.0, 1.5};  // odom 틀은 지도와 다르게 돌아 있다
    Pose map_odom = mul(truth, inv(odom));
    tfSet("base", "laser", {-0.017, 0.0, M_PI}, t, true);
    tfSet("map", "odom", map_odom, t, false);
    tfSet("odom", "base", odom, t, false);
    ctl->configure(node, "FollowPath", tf_, costmap);
    ctl->activate();
    const double mid = c.split ? 0.66 : c.end_x;
    ctl->setPlan(line(1.70, 0.882, mid, 0.882));
    bool second = !c.split;
    bool near = false;

    Outcome out;
    double v = 0.0, w = 0.0, since = 0.0;
    std::deque<std::pair<double, sensor_msgs::msg::LaserScan::SharedPtr>> wait;
    for (int i = 0; i < 400; ++i) {
      t += kDt;
      setTime();
      const double ds = v * kDt;
      odom = mul(odom, {ds, 0.0, w * kDt});
      // 미끄럼은 실물처럼 코너 뒤 40 cm에서만
      const double slip = truth.x > 1.15 ? c.slip * ds : 0.0;
      truth = mul(truth, {ds, 0.0, w * kDt + slip});
      since += ds;
      if (since > 0.15) {
        since = 0.0;
        const Pose guess = mul(map_odom, odom);
        const Pose fix{guess.x + c.amcl * (truth.x - guess.x),
          guess.y + c.amcl * (truth.y - guess.y),
          guess.yaw + c.amcl * std::remainder(truth.yaw - guess.yaw, 2.0 * M_PI)};
        map_odom = mul(fix, inv(odom));
      }
      tfSet("map", "odom", map_odom, t + 0.1, false);
      tfSet("odom", "base", odom, t, false);
      if (shim && i % 2 == 0) {
        wait.emplace_back(t + 0.1, scan(truth, t, c.walls));  // 실물처럼 0.1 s 늦게 받는다
      }
      while (shim && !wait.empty() && wait.front().first <= t) {
        shim->onScan(wait.front().second);
        wait.pop_front();
      }
      if (truth.x < 1.5 && truth.x > 0.80) {
        out.min_y = std::min(out.min_y, truth.y);
        out.max_y = std::max(out.max_y, truth.y);
      }
      const Pose seen = mul(map_odom, odom);
      if (!second && seen.x < 0.71) {
        second = true;
        ctl->reset();
        ctl->setPlan(line(0.66, 0.882, 0.285, 0.887));
      }
      // 실물 goal checker와 같은 5 cm
      if (c.turn_back && truth.x < 1.0) {
        ctl->setPlan(line(seen.x, 0.882, 1.60, 0.882));
        geometry_msgs::msg::PoseStamped at;
        at.header.frame_id = "odom";
        at.header.stamp = rclcpp::Time(static_cast<int64_t>(t * 1e9), RCL_ROS_TIME);
        at.pose.position.x = odom.x;
        at.pose.position.y = odom.y;
        at.pose.orientation.z = std::sin(0.5 * odom.yaw);
        at.pose.orientation.w = std::cos(0.5 * odom.yaw);
        EXPECT_GT(std::abs(shim->usedSide()), 0.015);
        ctl->computeVelocityCommands(at, geometry_msgs::msg::Twist(), &checker_);
        out.side_after_turn = std::abs(shim->usedSide());
        break;
      }
      const double gx = second ? c.end_x : 0.66;
      if (second && std::hypot(seen.x - gx, seen.y - (c.split ? 0.887 : 0.882)) < 0.05) {
        near = true;  // 자리 허용치는 한 번 들면 지난 것으로 본다(stateful)
      }
      if (near && std::abs(std::remainder(seen.yaw - M_PI, 2.0 * M_PI)) < 0.12) {
        out.arrived = true;
        break;
      }
      geometry_msgs::msg::PoseStamped pose;
      pose.header.frame_id = "odom";
      pose.header.stamp = rclcpp::Time(static_cast<int64_t>(t * 1e9), RCL_ROS_TIME);
      pose.pose.position.x = odom.x;
      pose.pose.position.y = odom.y;
      pose.pose.orientation.z = std::sin(0.5 * odom.yaw);
      pose.pose.orientation.w = std::cos(0.5 * odom.yaw);
      geometry_msgs::msg::Twist vel;
      vel.linear.x = v;
      vel.angular.z = w;
      const auto cmd = ctl->computeVelocityCommands(pose, vel, &checker_);
      out.top_w_step = std::max(out.top_w_step, i > 5 ? std::abs(cmd.twist.angular.z - w) : 0.0);
      v = cmd.twist.linear.x;
      w = cmd.twist.angular.z;
      out.w.push_back(w);
      out.top_w = std::max(out.top_w, std::abs(w));
      if (shim) {
        out.top_side = std::max(out.top_side, std::abs(shim->usedSide()));
        out.end_side = shim->usedSide();
      }
      out.end_x = truth.x;
    }
    ctl->deactivate();
    ctl->cleanup();
    ctl.reset();
    costmap->on_cleanup(rclcpp_lifecycle::State());
    std::printf(
      "shim %d slip %.2f walls %d split %d: true y %.3f..%.3f, side %.3f, |w| %.2f, dw %.2f, x %.2f"
      " arrived %d\n", c.shim, c.slip, c.walls, c.split, out.min_y, out.max_y, out.top_side,
      out.top_w, out.top_w_step, out.end_x, out.arrived);
    return out;
  }

  std::shared_ptr<tf2_ros::Buffer> tf_;
  std::mt19937 rng_{3};
  Checker checker_;
};

constexpr double kTouch = 0.791 + kHalfBody;

Case slipCase(bool shim)
{
  Case c;
  c.shim = shim;
  c.slip = 0.45;  // 45 cm에 11도. 실물 둘째 접촉과 같은 크기
  return c;
}

TEST_F(CenterShimTest, SlipHitsShelfWithoutShim)
{
  EXPECT_LT(drive(slipCase(false)).min_y, kTouch);
}

TEST_F(CenterShimTest, SlipStaysClearWithShim)
{
  const Outcome r = drive(slipCase(true));
  EXPECT_GT(r.min_y, kTouch + 0.02);
  EXPECT_LT(r.max_y, 0.987 - kHalfBody - 0.015);
  EXPECT_TRUE(r.arrived);
}

TEST_F(CenterShimTest, SlipToOtherSideStaysClear)
{
  Case c = slipCase(true);
  c.slip = -c.slip;
  const Outcome r = drive(c);
  EXPECT_GT(r.min_y, kTouch + 0.015);
  EXPECT_LT(r.max_y, 0.987 - kHalfBody - 0.02);
  EXPECT_TRUE(r.arrived);
}

TEST_F(CenterShimTest, NextSegmentKeepsCorrection)
{
  Case c = slipCase(true);
  c.split = true;
  const Outcome r = drive(c);
  EXPECT_GT(r.min_y, kTouch + 0.02);
  EXPECT_TRUE(r.arrived);
}

TEST_F(CenterShimTest, GoodLocalizationStaysSmooth)
{
  Case c;
  const Outcome on = drive(c);
  c.shim = false;
  const Outcome off = drive(c);
  EXPECT_TRUE(on.arrived);
  EXPECT_LT(on.top_side, 0.015);
  EXPECT_LT(on.top_w, std::max(0.35, off.top_w + 0.15));
  EXPECT_NEAR(on.end_side, 0.0, 1e-9);  // 통로를 나오면 AMCL 경로로 돌아온다
}

// 통로 안에서 끝나는 경로: AMCL이 크게 틀려도 AMCL 자리로 본 도착 허용치 안에 선다
TEST_F(CenterShimTest, StopsInsideGoalTolerance)
{
  Case c = slipCase(true);
  c.end_x = 0.66;
  const Outcome r = drive(c);
  EXPECT_GT(r.min_y, kTouch + 0.015);
  EXPECT_TRUE(r.arrived);
}

// 통로에서 되돌아가는 새 경로는 앞 경로의 고침을 물려받지 않는다
TEST_F(CenterShimTest, TurnedPathDropsCorrection)
{
  Case c = slipCase(true);
  c.turn_back = true;
  EXPECT_LT(drive(c).side_after_turn, 0.006);
}

TEST_F(CenterShimTest, NoWallsIsPlainRpp)
{
  Case c;
  c.walls = false;
  c.slip = 0.1;
  const Outcome on = drive(c);
  c.shim = false;
  const Outcome off = drive(c);
  ASSERT_EQ(on.w.size(), off.w.size());
  for (std::size_t i = 0; i < on.w.size(); ++i) {
    ASSERT_DOUBLE_EQ(on.w[i], off.w[i]) << i;
  }
}

TEST_F(CenterShimTest, NeedsInnerController)
{
  auto node = std::make_shared<rclcpp_lifecycle::LifecycleNode>("center_bad");
  auto costmap = std::make_shared<nav2_costmap_2d::Costmap2DROS>("center_bad_costmap");
  pode_rpp_center::CenterShim s;
  EXPECT_THROW(
    s.configure(node, "FollowPath", std::make_shared<tf2_ros::Buffer>(node->get_clock()), costmap),
    std::runtime_error);
}
}  // namespace
