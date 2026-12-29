#include "pode_turn_band/turn_band_shim.hpp"

#include <algorithm>
#include <cmath>
#include <cstdio>
#include <limits>
#include <stdexcept>

#include "nav2_costmap_2d/cost_values.hpp"
#include "nav2_costmap_2d/footprint_collision_checker.hpp"
#include "nav2_util/node_utils.hpp"
#include "nav2_util/robot_utils.hpp"
#include "pluginlib/class_list_macros.hpp"

namespace pode_turn_band
{

using nav2_util::declare_parameter_if_not_declared;
using rclcpp::ParameterValue;

namespace
{
constexpr char kSelf[] = "pode_turn_band::TurnBandShim";
}  // namespace

TurnBandShim::TurnBandShim()
: loader_("nav2_core", "nav2_core::Controller")
{
}

nav2_core::Controller::Ptr TurnBandShim::createInner(const std::string & type)
{
  return loader_.createSharedInstance(type);
}

double TurnBandShim::bandSpeed(const Params & p, double abs_angle)
{
  if (!(abs_angle >= p.min_rad && abs_angle <= p.max_rad)) {
    return -1.0;
  }
  if (p.knee_rad > 0.0) {  // 꺾인 직선(사용자 12-13 15:20)
    if (abs_angle <= p.knee_rad) {
      const double g = (abs_angle - p.min_rad) / (p.knee_rad - p.min_rad);
      return p.v_max - (p.v_max - p.knee_v) * g;
    }
    const double g = (abs_angle - p.knee_rad) / (p.max_rad - p.knee_rad);
    return p.knee_v - (p.knee_v - p.v_min) * g;
  }
  const double f = (abs_angle - p.min_rad) / (p.max_rad - p.min_rad);
  if (p.shape == 1.0) {
    return p.v_max - (p.v_max - p.v_min) * f;
  }
  return p.v_min + (p.v_max - p.v_min) * std::pow(1.0 - f, p.shape);
}

// ---- 수명 주기 ----

void TurnBandShim::configure(
  const rclcpp_lifecycle::LifecycleNode::WeakPtr & parent, std::string name,
  std::shared_ptr<tf2_ros::Buffer> tf,
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros)
{
  auto node = parent.lock();
  if (!node) {
    throw std::runtime_error("TurnBandShim: unable to lock node");
  }
  plugin_name_ = name;
  logger_ = node->get_logger();
  tf_ = tf;
  costmap_ros_ = costmap_ros;

  // 겹친 shim들이 같은 namespace를 읽으므로 turn_band_ 접두어
  const std::string n = name + ".";
  declare_parameter_if_not_declared(
    node, n + "turn_band_inner_controller", ParameterValue(std::string("")));
  declare_parameter_if_not_declared(node, n + "turn_band_enabled", ParameterValue(false));
  declare_parameter_if_not_declared(node, n + "summary_level", ParameterValue(std::string("info")));
  const std::string inner_type = node->get_parameter(n + "turn_band_inner_controller").as_string();
  enabled_ = node->get_parameter(n + "turn_band_enabled").as_bool();
  summary_warn_ = node->get_parameter(n + "summary_level").as_string() == "warn";

  if (inner_type.empty()) {
    throw std::runtime_error(
            "TurnBandShim " + name + ": parameter turn_band_inner_controller is required");
  }
  if (inner_type == kSelf) {
    throw std::runtime_error(
            "TurnBandShim " + name + ": turn_band_inner_controller must not be TurnBandShim");
  }

  if (enabled_) {
    // 수치는 켰을 때만 선언 · 읽는다(끄면 지금과 같게: 타입이 틀린 덮어쓰기로 실패하지 않는다)
    const auto num = [&](const char * key, double def) {
        const std::string k = n + "turn_band_" + key;
        declare_parameter_if_not_declared(node, k, ParameterValue(def));
        return node->get_parameter(k).as_double();
      };
    // RotationShim이 같은 namespace에 선언한 값이 있으면 그것, 없으면 turn_band_ 같은 이름
    const auto own = [&](const char * key, double def) {
        const std::string k = n + key;
        if (node->has_parameter(k)) {
          return node->get_parameter(k).as_double();
        }
        return num(key, def);
      };
    const double min_deg = num("min_deg", 29.0);
    const double max_deg = num("max_deg", 75.0);
    p_.min_rad = min_deg * M_PI / 180.0;
    p_.max_rad = max_deg * M_PI / 180.0;
    p_.v_max = num("v_max", 0.12);
    p_.v_min = num("v_min", 0.03);
    p_.shape = num("shape", 1.0);
    const double knee_deg = num("knee_deg", 0.0);  // 0이면 끔
    p_.knee_rad = knee_deg * M_PI / 180.0;
    p_.knee_v = num("knee_v", std::numeric_limits<double>::quiet_NaN());  // 켤 때는 꼭 준다
    p_.w = num("w", 1.0);
    p_.check_s = num("check_s", 1.0);
    p_.goal_dist_m = num("goal_dist_m", 0.2);
    const double len = num("body_length", 0.12);
    const double wid = num("body_width", 0.112);
    const double off = num("body_offset_x", -0.018);
    p_.sampling_m = own("forward_sampling_distance", 0.15);
    p_.max_angular_accel = own("max_angular_accel", 3.2);
    transform_tolerance_ = own("transform_tolerance", 0.1);
    declare_parameter_if_not_declared(node, "controller_frequency", ParameterValue(20.0));
    const double hz = node->get_parameter("controller_frequency").as_double();

    const auto bad = [&name](const std::string & what) {
        throw std::runtime_error("TurnBandShim " + name + ": " + what);
      };
    if (!(min_deg > 0.0 && min_deg < max_deg && max_deg < 180.0)) {
      bad("need 0 < turn_band_min_deg < turn_band_max_deg < 180");
    }
    if (!(p_.v_min >= 0.0 && p_.v_min <= p_.v_max && p_.v_max <= 1.0)) {
      bad("need 0 <= turn_band_v_min <= turn_band_v_max <= 1");
    }
    if (!(p_.shape >= 1.0 && p_.shape <= 5.0)) {
      bad("turn_band_shape must be in [1, 5]");
    }
    if (knee_deg != 0.0) {
      if (!(knee_deg > min_deg && knee_deg < max_deg)) {
        bad("turn_band_knee_deg must be 0 (off) or between turn_band_min_deg and turn_band_max_deg");
      }
      if (!(p_.knee_v >= p_.v_min && p_.knee_v <= p_.v_max)) {
        bad("turn_band_knee_v must be in [turn_band_v_min, turn_band_v_max] when the knee is on");
      }
      if (p_.shape != 1.0) {
        bad("turn_band_shape must be 1 when turn_band_knee_deg is on");
      }
    }
    if (!(p_.w > 0.0 && p_.w <= 5.0)) {
      bad("turn_band_w must be in (0, 5]");
    }
    if (!(p_.check_s > 0.0 && p_.check_s <= 5.0)) {
      bad("turn_band_check_s must be in (0, 5]");
    }
    if (!(p_.goal_dist_m >= 0.0 && p_.goal_dist_m <= 2.0)) {
      bad("turn_band_goal_dist_m must be in [0, 2]");
    }
    if (!(len > 0.0 && wid > 0.0 && len <= 1.0 && wid <= 1.0 && std::abs(off) <= 0.5)) {
      bad("bad turn_band_body_length, _width or _offset_x");
    }
    if (!(p_.sampling_m > 0.0 && p_.max_angular_accel > 0.0 && hz > 0.0)) {
      bad("need forward_sampling_distance, max_angular_accel and controller_frequency > 0");
    }
    // 75° 넘는 각은 바깥 RotationShim이 돌아야 한다: 그 문턱과 구간 위 끝이 같아야 틈 · 겹침이 없다
    const std::string thr = n + "angular_dist_threshold";
    if (node->has_parameter(thr) &&
      std::abs(node->get_parameter(thr).as_double() - p_.max_rad) > 1e-3)
    {
      bad("turn_band_max_deg must match angular_dist_threshold of the outer RotationShim");
    }
    p_.dt = 1.0 / hz;
    body_.clear();
    const double xs[4] = {off + len / 2, off + len / 2, off - len / 2, off - len / 2};
    const double ys[4] = {wid / 2, -wid / 2, -wid / 2, wid / 2};
    for (int i = 0; i < 4; ++i) {
      geometry_msgs::msg::Point pt;
      pt.x = xs[i];
      pt.y = ys[i];
      body_.push_back(pt);
    }
  }

  // 안쪽 controller는 같은 이름으로: 그 파라미터를 그대로 읽는다
  inner_ = createInner(inner_type);
  inner_->configure(parent, name, tf, costmap_ros);

  if (enabled_) {
    // 요약 줄과 같은 단계로 찍는다: summary_level warn이면 controller_server가 warn 로그일 때도 launch 로그에 남아
    // 실제로 읽은 숫자를 판 뒤에 확인할 수 있다
    char msg[512];
    std::snprintf(msg, sizeof(msg),
      "%s: turn band for %s on (%.1f~%.1f deg, v %.3f~%.3f m/s, shape p %.2f, knee %.3f deg v %.4f, w %.2f rad/s, "
      "check %.2f s, goal skip %.2f m, sample %.2f m, accel %.2f rad/s^2)",
      name.c_str(), inner_type.c_str(), p_.min_rad * 180.0 / M_PI, p_.max_rad * 180.0 / M_PI,
      p_.v_max, p_.v_min, p_.shape, p_.knee_rad * 180.0 / M_PI, p_.knee_v, p_.w, p_.check_s, p_.goal_dist_m, p_.sampling_m,
      p_.max_angular_accel);
    if (summary_warn_) {
      RCLCPP_WARN(logger_, "%s", msg);
    } else {
      RCLCPP_INFO(logger_, "%s", msg);
    }
  } else {
    RCLCPP_INFO(logger_, "%s: turn band for %s off (pass-through)", name.c_str(),
      inner_type.c_str());
  }
}

void TurnBandShim::cleanup()
{
  if (inner_) {
    inner_->cleanup();
  }
  inner_.reset();
}

void TurnBandShim::activate()
{
  inner_->activate();
}

void TurnBandShim::deactivate()
{
  inner_->deactivate();
  if (!enabled_) {
    return;
  }
  std::lock_guard<std::mutex> lock(stats_mutex_);
  char buf[256];
  std::snprintf(buf, sizeof(buf),
    "turn_band %s: calls=%zu band_cycles=%zu slowed_cycles=%zu rotate_cycles=%zu "
    "blocked_cycles=%zu goal_skip_cycles=%zu",
    plugin_name_.c_str(), calls_, band_, slowed_, rotate_, blocked_, goal_skip_);
  last_summary_line_ = buf;
  logSummary(last_summary_line_);
}

// ---- 넘기기 ----

void TurnBandShim::setPlan(const nav_msgs::msg::Path & path)
{
  inner_->setPlan(path);
  if (enabled_) {
    plan_ = path;
  }
}

geometry_msgs::msg::TwistStamped TurnBandShim::computeVelocityCommands(
  const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
  nav2_core::GoalChecker * goal_checker)
{
  if (!enabled_) {
    return inner_->computeVelocityCommands(pose, velocity, goal_checker);
  }
  {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++calls_;
  }
  double v = 0.0;
  double w = 0.0;
  if (!bandCommand(pose, velocity, v, w)) {
    return inner_->computeVelocityCommands(pose, velocity, goal_checker);
  }
  geometry_msgs::msg::TwistStamped out;
  out.header.frame_id = pose.header.frame_id;
  out.header.stamp = pose.header.stamp;
  out.twist.linear.x = v;
  out.twist.angular.z = w;
  return out;
}

bool TurnBandShim::cancel()
{
  return inner_->cancel();
}

void TurnBandShim::setSpeedLimit(const double & speed_limit, const bool & percentage)
{
  inner_->setSpeedLimit(speed_limit, percentage);
  if (enabled_) {
    // 구간 v도 같은 한계를 따른다. 0 이하 = 한계 없음
    v_cap_ = speed_limit <= 0.0 ? 0.0 :
      (percentage ? p_.v_max * speed_limit / 100.0 : speed_limit);
  }
}

void TurnBandShim::reset()
{
  inner_->reset();
}

// ---- 구간 ----

bool TurnBandShim::bandCommand(
  const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
  double & v, double & w)
{
  const auto & poses = plan_.poses;
  if (poses.empty()) {
    return false;
  }
  const auto stamped = [this](const geometry_msgs::msg::PoseStamped & q) {
      geometry_msgs::msg::PoseStamped s = q;
      if (s.header.frame_id.empty()) {
        s.header.frame_id = plan_.header.frame_id;
      }
      return s;
    };
  // 각을 재는 점: 몸에 가장 가까운 경로 점에서 sampling_m 이상 떨어진 첫 점, 없으면 끝점.
  // RotationShim은 경로 첫 점에서 재지만 그것은 길을 받은 직후 제자리에서만 쓰기 때문이다. 띠는 달리는 동안 매 주기
  // 쓰므로, 첫 점에서 재면 다음 길(1 Hz)이 올 때까지 지나온 점을 본다(Codex 12-13 16:1x, Gazebo 판 구간마다 0.9 ~ 2.1 s)
  geometry_msgs::msg::PoseStamped here;
  {
    geometry_msgs::msg::PoseStamped from = pose;
    if (!toFrame(from, plan_.header.frame_id.empty() ? poses.front().header.frame_id : plan_.header.frame_id,
      here))
    {
      return false;
    }
  }
  // 가장 가까운 점은 경로 첫 점부터 (몸과 첫 점의 거리 + sampling_m)만큼의 길 안에서만 찾는다. 길이 몸 옆으로 되돌아오거나
  // 스스로 엇갈려도 아직 가지 않은 뒤 구간으로 건너뛰지 않게 한다(Codex 12-13 16:4x)
  const auto & start = poses.front().pose.position;
  const double reach =
    std::hypot(start.x - here.pose.position.x, start.y - here.pose.position.y) + p_.sampling_m;
  std::size_t near = 0;
  double best = std::numeric_limits<double>::infinity();
  double along = 0.0;
  for (std::size_t i = 0; i < poses.size(); ++i) {
    const auto & q = poses[i].pose.position;
    if (i > 0) {
      const auto & r = poses[i - 1].pose.position;
      along += std::hypot(q.x - r.x, q.y - r.y);
      if (along > reach) {
        break;
      }
    }
    const double d = std::hypot(q.x - here.pose.position.x, q.y - here.pose.position.y);
    if (d < best) {
      best = d;
      near = i;
    }
  }
  const auto & first = poses[near].pose.position;
  std::size_t k = poses.size() - 1;
  for (std::size_t i = near + 1; i < poses.size(); ++i) {
    const auto & q = poses[i].pose.position;
    if (std::hypot(q.x - first.x, q.y - first.y) >= p_.sampling_m) {
      k = i;
      break;
    }
  }
  const std::string & frame = pose.header.frame_id;
  geometry_msgs::msg::PoseStamped goal;
  geometry_msgs::msg::PoseStamped pt;
  if (!toFrame(stamped(poses.back()), frame, goal) || !toFrame(stamped(poses[k]), frame, pt)) {
    return false;
  }
  const double x = pose.pose.position.x;
  const double y = pose.pose.position.y;
  if (std::hypot(goal.pose.position.x - x, goal.pose.position.y - y) < p_.goal_dist_m) {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++goal_skip_;
    return false;
  }
  const auto & q = pose.pose.orientation;
  const double yaw = std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
  const double dx = pt.pose.position.x - x;
  const double dy = pt.pose.position.y - y;
  const double a = std::atan2(-std::sin(yaw) * dx + std::cos(yaw) * dy,
      std::cos(yaw) * dx + std::sin(yaw) * dy);
  double v0 = bandSpeed(p_, std::abs(a));
  if (v0 < 0.0) {
    return false;
  }
  const double cap = v_cap_.load();
  if (cap > 0.0) {
    v0 = std::min(v0, cap);
  }
  // 길 쪽으로 최대 w, 받은 w에서 가속 한계만큼만 바꾸고 상한으로 자른다(상한이 가속 한계보다 먼저)
  const double lim = p_.max_angular_accel * p_.dt;
  w = std::copysign(p_.w, a);
  w = std::min(std::max(w, velocity.angular.z - lim), velocity.angular.z + lim);
  w = std::min(std::max(w, -p_.w), p_.w);
  // 원호 검사: v → v/2 → v/4 → 0(제자리 회전). 모두 닿으면 안쪽에 넘긴다
  const double tries[4] = {v0, v0 / 2.0, v0 / 4.0, 0.0};
  for (int i = 0; i < 4; ++i) {
    if (arcFree(x, y, yaw, tries[i], w, a)) {
      v = tries[i];
      std::lock_guard<std::mutex> lock(stats_mutex_);
      ++band_;
      if (i == 3) {
        ++rotate_;
      } else if (i > 0) {
        ++slowed_;
      }
      return true;
    }
  }
  std::lock_guard<std::mutex> lock(stats_mutex_);
  ++blocked_;
  return false;
}

bool TurnBandShim::toFrame(
  const geometry_msgs::msg::PoseStamped & in, const std::string & frame,
  geometry_msgs::msg::PoseStamped & out)
{
  if (in.header.frame_id.empty() || frame.empty() || in.header.frame_id == frame) {
    out = in;
    return true;
  }
  // 경로 점은 멈춰 있으니 가장 늦은 변환으로
  geometry_msgs::msg::PoseStamped latest = in;
  latest.header.stamp = builtin_interfaces::msg::Time();
  return tf_ && nav2_util::transformPoseInTargetFrame(latest, out, *tf_, frame,
           transform_tolerance_);
}

bool TurnBandShim::arcFree(double x, double y, double yaw, double v, double w, double turn)
{
  // check_s 동안, 또는 길 쪽으로 돈 각이 turn(부호 있음)에 닿을 때까지(RotationShim 검사와 같은 끝).
  // w가 길 반대쪽이면 각이 줄지 않으므로 check_s 끝까지 본다
  const bool toward = std::abs(w) > 1e-9 && w * turn > 0.0;
  const double t_end = toward ? std::min(p_.check_s, std::abs(turn) / std::abs(w)) : p_.check_s;
  // 자세 간격: 회전 0.05 rad 이하, 이동 0.01 m 이하(DelayCompShim rollFree와 같음)
  const int n = std::max(1, static_cast<int>(std::ceil(
      std::max(std::abs(w) * t_end / 0.05, std::abs(v) * t_end / 0.01) - 1e-9)));
  for (int k = 0; k <= n; ++k) {
    const double t = t_end * k / n;
    const double th = yaw + w * t;
    double px = x;
    double py = y;
    if (std::abs(w) < 1e-9) {
      px += v * t * std::cos(yaw);
      py += v * t * std::sin(yaw);
    } else {
      px += v / w * (std::sin(th) - std::sin(yaw));
      py -= v / w * (std::cos(th) - std::cos(yaw));
    }
    if (footprintCost(px, py, th) >= nav2_costmap_2d::LETHAL_OBSTACLE) {
      return false;
    }
  }
  return true;
}

double TurnBandShim::footprintCost(double x, double y, double yaw)
{
  if (!costmap_ros_) {
    return nav2_costmap_2d::LETHAL_OBSTACLE;
  }
  auto * costmap = costmap_ros_->getCostmap();
  std::unique_lock<nav2_costmap_2d::Costmap2D::mutex_t> lock(*(costmap->getMutex()));
  nav2_costmap_2d::FootprintCollisionChecker<nav2_costmap_2d::Costmap2D *> checker(costmap);
  double cost = checker.footprintCostAtPose(x, y, yaw, body_);
  // RotationShim과 같게: 모름은 모름을 추적할 때만 걸림으로 본다
  if (cost == nav2_costmap_2d::NO_INFORMATION &&
    !costmap_ros_->getLayeredCostmap()->isTrackingUnknown())
  {
    cost = nav2_costmap_2d::FREE_SPACE;
  }
  return cost;
}

void TurnBandShim::logSummary(const std::string & line)
{
  if (summary_warn_) {
    RCLCPP_WARN(logger_, "%s", line.c_str());
  } else {
    RCLCPP_INFO(logger_, "%s", line.c_str());
  }
}

}  // namespace pode_turn_band

PLUGINLIB_EXPORT_CLASS(pode_turn_band::TurnBandShim, nav2_core::Controller)
