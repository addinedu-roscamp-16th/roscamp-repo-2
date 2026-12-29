#include "pode_rpp_center/center_shim.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>
#include <vector>

#include "nav2_util/node_utils.hpp"
#include "pluginlib/class_list_macros.hpp"

namespace pode_rpp_center
{

using nav2_util::declare_parameter_if_not_declared;
using rclcpp::ParameterValue;

namespace
{
constexpr char kSelf[] = "pode_rpp_center::CenterShim";
constexpr double kStraight = 0.15;  // 로봇 앞 이만큼의 경로가 곧아야 맞춘다 (m)
constexpr double kBend = 0.006;  // 곧다고 볼 어긋남 (m)
constexpr double kGain = 0.5;  // 새로 잰 선을 섞는 비율
constexpr double kEndSide = 0.035;  // 경로 끝에서 남기는 고침 한계. 도착 허용치 0.05 m 안에 들게 (m)
constexpr double kEndSlope = 0.3;  // 끝에서 멀어지며 한계를 늘리는 기울기
constexpr double kTurned = 0.5;  // 새 경로 방향이 이보다 다르면 고침을 버린다 (rad)
constexpr double kPauseS = 1.0;  // 이보다 오래 쉬었으면 처음부터 다시 한다 (s)

double wrap(double a) {return std::remainder(a, 2.0 * M_PI);}

double yawOf(const geometry_msgs::msg::Quaternion & q)
{
  return std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
}

double yawOf(const tf2::Transform & t)
{
  const tf2::Matrix3x3 & m = t.getBasis();
  return std::atan2(m[1][0], m[0][0]);
}

double step(double from, double to, double most)
{
  return from + std::clamp(to - from, -most, most);
}
}  // namespace

CenterShim::CenterShim()
: loader_("nav2_core", "nav2_core::Controller")
{
}

nav2_core::Controller::Ptr CenterShim::createInner(const std::string & type)
{
  return loader_.createSharedInstance(type);
}

// ---- 수명 주기 ----

void CenterShim::configure(
  const rclcpp_lifecycle::LifecycleNode::WeakPtr & parent, std::string name,
  std::shared_ptr<tf2_ros::Buffer> tf,
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros)
{
  auto node = parent.lock();
  if (!node) {
    throw std::runtime_error("CenterShim: unable to lock node");
  }
  plugin_name_ = name;
  logger_ = node->get_logger();
  clock_ = node->get_clock();
  tf_ = tf;
  odom_frame_ = costmap_ros->getGlobalFrameID();
  base_frame_ = costmap_ros->getBaseFrameID();

  const std::string n = name + ".";
  const auto num = [&](const char * key, double def, double lo, double hi) {
      const std::string k = n + "center_" + key;
      declare_parameter_if_not_declared(node, k, ParameterValue(def));
      const double v = node->get_parameter(k).as_double();
      if (!(v >= lo && v <= hi)) {
        throw std::runtime_error(
          "CenterShim " + name + ": center_" + key + " must be in [" + std::to_string(lo) + ", " +
          std::to_string(hi) + "]");
      }
      return v;
    };
  declare_parameter_if_not_declared(
    node, n + "center_inner_controller", ParameterValue(std::string("")));
  declare_parameter_if_not_declared(
    node, n + "center_scan_topic", ParameterValue(std::string("scan")));
  const std::string type = node->get_parameter(n + "center_inner_controller").as_string();
  if (type.empty() || type == kSelf) {
    throw std::runtime_error(
      "CenterShim " + name + ": center_inner_controller must name another controller");
  }
  corridor_.width_min = num("width_min_m", corridor_.width_min, 0.12, 0.50);
  corridor_.width_max = num("width_max_m", corridor_.width_max, corridor_.width_min, 0.50);
  max_side_ = num("max_side_m", max_side_, 0.0, 0.10);
  max_angle_ = num("max_angle_rad", max_angle_, 0.0, 0.50);
  side_rate_ = num("side_rate", side_rate_, 0.001, 1.0);
  angle_rate_ = num("angle_rate", angle_rate_, 0.01, 10.0);
  fade_m_ = num("fade_m", fade_m_, 0.01, 2.0);

  // 안쪽 controller는 같은 이름으로: 그 파라미터를 그대로 읽는다
  inner_ = createInner(type);
  inner_->configure(parent, name, tf, costmap_ros);

  sub_ = node->create_subscription<sensor_msgs::msg::LaserScan>(
    node->get_parameter(n + "center_scan_topic").as_string(), rclcpp::SensorDataQoS().keep_last(1),
    [this](sensor_msgs::msg::LaserScan::ConstSharedPtr m) {onScan(m);});
  pub_ = node->create_publisher<geometry_msgs::msg::Vector3Stamped>(
    "center_correction", rclcpp::QoS(5));
  RCLCPP_INFO(
    logger_, "center: %s follows the corridor middle (width %.2f-%.2f m), inner %s", name.c_str(),
    corridor_.width_min, corridor_.width_max, type.c_str());
}

void CenterShim::cleanup()
{
  inner_->cleanup();
  inner_.reset();
  sub_.reset();
  pub_.reset();
}

void CenterShim::activate()
{
  pub_->on_activate();
  inner_->activate();
}

void CenterShim::deactivate()
{
  endCorridor();
  inner_->deactivate();
  pub_->on_deactivate();
}

bool CenterShim::cancel() {return inner_->cancel();}

void CenterShim::setSpeedLimit(const double & speed_limit, const bool & percentage)
{
  inner_->setSpeedLimit(speed_limit, percentage);
}

// 고침 값은 남긴다: 통로 안에서 다음 조각으로 넘어가도 이어진다(오래 쉬면 compute에서 지운다)
void CenterShim::reset() {inner_->reset();}

void CenterShim::setPlan(const nav_msgs::msg::Path & path)
{
  plan_ = path;
  at_ = 0;
  fresh_plan_ = true;
  moved_ = false;
  inner_->setPlan(path);
}

void CenterShim::onScan(sensor_msgs::msg::LaserScan::ConstSharedPtr scan)
{
  std::lock_guard<std::mutex> lock(scan_mutex_);
  scan_ = scan;
}

// ---- 재기 ----

bool CenterShim::lookup(
  const std::string & frame, const std::string & child, const rclcpp::Time & t,
  tf2::Transform & out) const
{
  try {
    const auto m = tf_->lookupTransform(
      frame, child, tf2::TimePoint(std::chrono::nanoseconds(t.nanoseconds())));
    const auto & p = m.transform.translation;
    const auto & q = m.transform.rotation;
    out = tf2::Transform(tf2::Quaternion(q.x, q.y, q.z, q.w), tf2::Vector3(p.x, p.y, p.z));
    return true;
  } catch (const tf2::TransformException &) {
    return false;
  }
}

void CenterShim::measure(const rclcpp::Time & now)
{
  sensor_msgs::msg::LaserScan::ConstSharedPtr scan;
  {
    std::lock_guard<std::mutex> lock(scan_mutex_);
    scan.swap(scan_);
  }
  if (!scan) {
    return;
  }
  // 한 바퀴 도는 동안의 가운데 시각. 그때의 변환이 아직 없으면 가장 최근 것을 쓴다
  const double sweep = std::clamp(static_cast<double>(scan->scan_time), 0.0, 0.2);
  const rclcpp::Time t = rclcpp::Time(scan->header.stamp, now.get_clock_type()) +
    rclcpp::Duration::from_seconds(0.5 * sweep);
  const rclcpp::Time latest(0, 0, now.get_clock_type());
  if ((now - t).seconds() > keep_s_) {
    return;
  }
  tf2::Transform laser, base;
  if (!lookup(base_frame_, scan->header.frame_id, latest, laser) ||
    (!lookup(odom_frame_, base_frame_, t, base) && !lookup(odom_frame_, base_frame_, latest, base)))
  {
    return;
  }
  std::vector<Point> pts;
  pts.reserve(scan->ranges.size());
  for (std::size_t i = 0; i < scan->ranges.size(); ++i) {
    const double r = scan->ranges[i];
    if (!std::isfinite(r) || r < scan->range_min || r > 0.6) {
      continue;
    }
    const double a = scan->angle_min + static_cast<double>(i) * scan->angle_increment;
    const tf2::Vector3 p = laser * tf2::Vector3(r * std::cos(a), r * std::sin(a), 0.0);
    pts.push_back({p.x(), p.y()});
  }
  const auto c = findCenter(pts, corridor_);
  if (!c) {
    return;  // 한두 장 놓친 것은 keep_s_가 지나야 잃은 것으로 본다
  }

  // ---- odom 틀의 선으로 바꿔 섞는다 ----
  const double yaw = wrap(yawOf(base) + c->angle);
  const tf2::Vector3 foot = base * tf2::Vector3(
    -std::sin(c->angle) * c->offset, std::cos(c->angle) * c->offset, 0.0);
  const bool fresh = line_ok_ && (t - line_time_).seconds() < keep_s_ &&
    std::abs(wrap(yaw - line_yaw_)) < 0.2;
  if (!fresh) {
    line_x_ = foot.x();
    line_y_ = foot.y();
    line_yaw_ = yaw;
    seen_ = 0;
  } else {
    // 옛 선에서 로봇 옆 점까지의 옆 거리만 섞는다
    const double off = -std::sin(line_yaw_) * (foot.x() - line_x_) +
      std::cos(line_yaw_) * (foot.y() - line_y_);
    line_x_ = foot.x() + std::sin(line_yaw_) * off * (1.0 - kGain);
    line_y_ = foot.y() - std::cos(line_yaw_) * off * (1.0 - kGain);
    line_yaw_ = wrap(line_yaw_ + kGain * wrap(yaw - line_yaw_));
  }
  ++seen_;
  line_ok_ = true;
  line_width_ = c->width;
  line_time_ = t;
}

// ---- 경로 옮기기 ----

void CenterShim::restore()
{
  if (moved_) {
    // 안쪽은 경로 앞머리에서 얼마까지만 로봇을 찾으므로 남은 쪽만 넘긴다
    nav_msgs::msg::Path rest = plan_;
    rest.poses.erase(
      rest.poses.begin(),
      rest.poses.begin() + static_cast<std::ptrdiff_t>(at_ > 0 ? at_ - 1 : 0));
    inner_->setPlan(rest);
    moved_ = false;
  }
}

void CenterShim::endCorridor()
{
  if (in_corridor_) {
    // 로봇 launch 로그 수준이 warn이라 warn으로 남긴다
    RCLCPP_WARN(
      logger_, "center: %s corridor done, used %d, refused %d, most %.3f m %.1f deg",
      plugin_name_.c_str(), used_, refused_, top_side_, top_angle_ * 180.0 / M_PI);
  }
  in_corridor_ = false;
  used_ = refused_ = 0;
  top_side_ = top_angle_ = 0.0;
}

void CenterShim::steer(const geometry_msgs::msg::PoseStamped & pose)
{
  const rclcpp::Time now = clock_->now();
  const double x = pose.pose.position.x;
  const double y = pose.pose.position.y;
  double dt = have_last_ ? (now - last_time_).seconds() : 0.0;
  if (!have_last_ || dt > kPauseS || dt < 0.0) {
    side_ = angle_ = 0.0;
    fading_ = line_ok_ = false;
    dt = 0.0;
    endCorridor();
  }
  const double gone = have_last_ ? std::hypot(x - last_x_, y - last_y_) : 0.0;
  have_last_ = true;
  last_time_ = now;
  last_x_ = x;
  last_y_ = y;

  measure(now);
  if (plan_.poses.size() < 2 || pose.header.frame_id != odom_frame_) {
    return;
  }
  // ---- 경로를 odom 틀로 옮기고 로봇 옆 점을 찾는다 ----
  tf2::Transform map;
  if (!lookup(
      odom_frame_, plan_.header.frame_id, rclcpp::Time(0, 0, now.get_clock_type()), map))
  {
    return;
  }
  const auto point = [&](std::size_t i) {
      const auto & p = plan_.poses[i].pose.position;
      return map * tf2::Vector3(p.x, p.y, 0.0);
    };
  double best = 1e9, run = 0.0;
  std::size_t at = at_;
  for (std::size_t i = at_; i < plan_.poses.size(); ++i) {
    const tf2::Vector3 p = point(i);
    if (i > at_) {
      run += (p - point(i - 1)).length();
    }
    // 처음에는 길게, 그 뒤에는 조금만 앞을 본다(옆 줄로 건너뛰지 않게)
    if (run > (at_ == 0 ? 1.4 : 0.3)) {
      break;
    }
    const double d = std::hypot(p.x() - x, p.y() - y);
    if (d < best) {
      best = d;
      at = i;
    }
  }
  at_ = at;
  {
    const std::size_t i = std::min(at, plan_.poses.size() - 2);
    const tf2::Vector3 d = point(i + 1) - point(i);
    if (d.length() > 1e-4) {
      const double yaw = std::atan2(d.y(), d.x());
      if (fresh_plan_ && std::abs(wrap(yaw - path_yaw_)) > kTurned) {
        side_ = angle_ = 0.0;
        fading_ = false;
      }
      path_yaw_ = yaw;
      fresh_plan_ = false;
    }
  }

  const bool line = line_ok_ && seen_ >= confirm_ && (now - line_time_).seconds() < keep_s_;
  if (!line && side_ == 0.0 && angle_ == 0.0) {
    fading_ = false;
    endCorridor();
    restore();
    return;
  }

  // ---- 로봇 앞 경로가 곧을 때 가운데 선과 견준다 ----
  double want_side = 0.0, want_angle = 0.0;
  bool use = false;
  if (line) {
    std::size_t from = at, to = at;
    while (to + 1 < plan_.poses.size() && (point(to) - point(at)).length() < kStraight) {
      ++to;
    }
    // 경로 끝에 가까우면 지나온 쪽을 더해 방향을 잡는다
    while (from > 0 && (point(to) - point(from)).length() < kStraight) {
      --from;
    }
    const tf2::Vector3 a = point(from), b = point(to);
    const double len = (b - a).length();
    if (len > 0.5 * kStraight) {
      const double path_yaw = std::atan2(b.y() - a.y(), b.x() - a.x());
      const auto off = [&](const tf2::Vector3 & p, double yaw) {
          return -std::sin(yaw) * (p.x() - x) + std::cos(yaw) * (p.y() - y);
        };
      bool straight = true;
      for (std::size_t i = from; i <= to; ++i) {
        straight = straight && std::abs(off(point(i), path_yaw) - off(a, path_yaw)) < kBend;
      }
      want_angle = wrap(line_yaw_ - path_yaw);
      want_side = off(tf2::Vector3(line_x_, line_y_, 0.0), line_yaw_) - off(a, path_yaw);
      const bool near = std::abs(want_angle) <= max_angle_ && std::abs(want_side) <= max_side_;
      use = straight && near;
      refused_ += (straight && !near) ? 1 : 0;
    }
  }
  if (use) {
    fading_ = false;
    side_ = step(side_, want_side, side_rate_ * dt);
    angle_ = step(angle_, want_angle, angle_rate_ * dt);
    in_corridor_ = true;
    ++used_;
    top_side_ = std::max(top_side_, std::abs(side_));
    top_angle_ = std::max(top_angle_, std::abs(angle_));
  } else {
    // 벽이 끝나면 간 거리만큼 줄여 AMCL 경로로 돌아간다
    if (!fading_) {
      fading_ = true;
      fade_side_ = side_;
      fade_angle_ = angle_;
      gone_m_ = 0.0;
    }
    gone_m_ += gone;
    const double left = std::max(0.0, 1.0 - gone_m_ / fade_m_);
    side_ = fade_side_ * left;
    angle_ = fade_angle_ * left;
  }

  // ---- 도착은 AMCL 자리로 판정하므로 경로 끝 가까이에서는 고침을 줄인다 ----
  double rest = 0.0;
  for (std::size_t i = at; i + 1 < plan_.poses.size() && rest < 0.5; ++i) {
    rest += (point(i + 1) - point(i)).length();
  }
  const double most = kEndSide + kEndSlope * rest;
  side_ = std::clamp(side_, -most, most);

  geometry_msgs::msg::Vector3Stamped out;
  out.header.stamp = now;
  out.header.frame_id = odom_frame_;
  out.vector.x = side_;
  out.vector.y = angle_;
  out.vector.z = use ? line_width_ : 0.0;
  pub_->publish(out);

  if (side_ == 0.0 && angle_ == 0.0) {
    restore();
    return;
  }

  // ---- 로봇을 중심으로 돌리고 옆으로 민 경로를 넘긴다 ----
  nav_msgs::msg::Path moved;
  moved.header.frame_id = odom_frame_;
  moved.header.stamp = pose.header.stamp;
  const std::size_t first = at > 0 ? at - 1 : 0;
  moved.poses.reserve(plan_.poses.size() - first);
  const double map_yaw = yawOf(map);
  const double c = std::cos(angle_), s = std::sin(angle_);
  const tf2::Vector3 a = point(first), b = point(std::min(first + 1, plan_.poses.size() - 1));
  const double across = std::atan2(b.y() - a.y(), b.x() - a.x()) + angle_;
  for (std::size_t i = first; i < plan_.poses.size(); ++i) {
    const tf2::Vector3 p = point(i);
    geometry_msgs::msg::PoseStamped q;
    q.header = moved.header;
    q.pose.position.x = x + c * (p.x() - x) - s * (p.y() - y) - std::sin(across) * side_;
    q.pose.position.y = y + s * (p.x() - x) + c * (p.y() - y) + std::cos(across) * side_;
    // 끝 방향은 AMCL 방향으로 도착을 판정하므로 돌리지 않는다
    const double yaw = yawOf(plan_.poses[i].pose.orientation) + map_yaw +
      (i + 1 < plan_.poses.size() ? angle_ : 0.0);
    q.pose.orientation.z = std::sin(0.5 * yaw);
    q.pose.orientation.w = std::cos(0.5 * yaw);
    moved.poses.push_back(q);
  }
  // RPP는 끝에서 허용치만큼 앞에 멈춘다. 옆으로 민 만큼 끝을 늘려 본래 끝의 허용치 안에 들게 한다
  if (moved.poses.size() >= 2) {
    auto & e = moved.poses.back().pose.position;
    const auto & f = moved.poses[moved.poses.size() - 2].pose.position;
    const double len = std::hypot(e.x - f.x, e.y - f.y);
    if (len > 1e-4) {
      const double more = std::abs(side_) / len;
      const double dx = e.x - f.x, dy = e.y - f.y;
      e.x += dx * more;
      e.y += dy * more;
    }
  }
  inner_->setPlan(moved);
  moved_ = true;
}

geometry_msgs::msg::TwistStamped CenterShim::computeVelocityCommands(
  const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
  nav2_core::GoalChecker * goal_checker)
{
  steer(pose);
  return inner_->computeVelocityCommands(pose, velocity, goal_checker);
}

}  // namespace pode_rpp_center

PLUGINLIB_EXPORT_CLASS(pode_rpp_center::CenterShim, nav2_core::Controller)
