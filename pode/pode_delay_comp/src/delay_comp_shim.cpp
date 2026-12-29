#include "pode_delay_comp/delay_comp_shim.hpp"

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <stdexcept>

#include "nav2_costmap_2d/cost_values.hpp"
#include "nav2_costmap_2d/footprint_collision_checker.hpp"
#include "nav2_util/node_utils.hpp"
#include "nav2_util/robot_utils.hpp"
#include "pluginlib/class_list_macros.hpp"

namespace pode_delay_comp
{

using nav2_util::declare_parameter_if_not_declared;
using rclcpp::ParameterValue;

namespace
{
constexpr char kSelf[] = "pode_delay_comp::DelayCompShim";

double yawOf(const geometry_msgs::msg::Quaternion & q)
{
  return std::atan2(2.0 * (q.w * q.z + q.x * q.y), 1.0 - 2.0 * (q.y * q.y + q.z * q.z));
}

// z축으로 dyaw만큼 돌린다(roll · pitch는 그대로)
geometry_msgs::msg::Quaternion rotateYaw(const geometry_msgs::msg::Quaternion & q, double dyaw)
{
  const double c = std::cos(0.5 * dyaw);
  const double s = std::sin(0.5 * dyaw);
  geometry_msgs::msg::Quaternion o;
  o.w = c * q.w - s * q.z;
  o.x = c * q.x - s * q.y;
  o.y = c * q.y + s * q.x;
  o.z = c * q.z + s * q.w;
  return o;
}
}  // namespace

DelayCompShim::DelayCompShim()
: loader_("nav2_core", "nav2_core::Controller")
{
}

nav2_core::Controller::Ptr DelayCompShim::createInner(const std::string & type)
{
  return loader_.createSharedInstance(type);
}

double DelayCompShim::nowSec()
{
  return clock_->now().seconds();
}

// ---- 수명 주기 ----

void DelayCompShim::configure(
  const rclcpp_lifecycle::LifecycleNode::WeakPtr & parent, std::string name,
  std::shared_ptr<tf2_ros::Buffer> tf,
  std::shared_ptr<nav2_costmap_2d::Costmap2DROS> costmap_ros)
{
  auto node = parent.lock();
  if (!node) {
    throw std::runtime_error("DelayCompShim: unable to lock node");
  }
  plugin_name_ = name;
  logger_ = node->get_logger();
  clock_ = node->get_clock();

  // 겹친 shim들이 같은 namespace를 읽으므로 delay_comp_ 접두어
  const std::string n = name + ".";
  declare_parameter_if_not_declared(node, n + "inner_controller", ParameterValue(std::string("")));
  declare_parameter_if_not_declared(node, n + "delay_comp_enabled", ParameterValue(false));
  declare_parameter_if_not_declared(node, n + "delay_comp_delay_s", ParameterValue(0.055));
  declare_parameter_if_not_declared(node, n + "delay_comp_tau_s", ParameterValue(0.065));
  declare_parameter_if_not_declared(node, n + "delay_comp_use_stamp_age", ParameterValue(true));
  declare_parameter_if_not_declared(node, n + "delay_comp_age_max_s", ParameterValue(0.1));
  declare_parameter_if_not_declared(
    node, n + "delay_comp_cmd_topic", ParameterValue(std::string("cmd_vel")));
  declare_parameter_if_not_declared(node, n + "delay_comp_cmd_hold_s", ParameterValue(0.2));
  declare_parameter_if_not_declared(node, n + "delay_comp_history_s", ParameterValue(1.0));
  declare_parameter_if_not_declared(node, n + "summary_level", ParameterValue(std::string("info")));
  declare_parameter_if_not_declared(node, n + "delay_comp_settle_enabled", ParameterValue(false));
  declare_parameter_if_not_declared(node, n + "delay_comp_arrive_enabled", ParameterValue(false));

  const std::string inner_type = node->get_parameter(n + "inner_controller").as_string();
  enabled_ = node->get_parameter(n + "delay_comp_enabled").as_bool();
  DelayPredictor::Params p;
  p.delay_s = node->get_parameter(n + "delay_comp_delay_s").as_double();
  p.tau_s = node->get_parameter(n + "delay_comp_tau_s").as_double();
  p.use_stamp_age = node->get_parameter(n + "delay_comp_use_stamp_age").as_bool();
  p.age_max_s = node->get_parameter(n + "delay_comp_age_max_s").as_double();
  p.cmd_hold_s = node->get_parameter(n + "delay_comp_cmd_hold_s").as_double();
  p.history_s = node->get_parameter(n + "delay_comp_history_s").as_double();
  const std::string topic = node->get_parameter(n + "delay_comp_cmd_topic").as_string();
  summary_warn_ = node->get_parameter(n + "summary_level").as_string() == "warn";

  if (inner_type.empty()) {
    throw std::runtime_error("DelayCompShim " + name + ": parameter inner_controller is required");
  }
  if (inner_type == kSelf) {
    throw std::runtime_error("DelayCompShim " + name + ": inner_controller must not be DelayCompShim");
  }
  if (!(p.delay_s >= 0.0 && p.delay_s <= 0.5)) {
    throw std::runtime_error("DelayCompShim " + name + ": delay_comp_delay_s must be in [0, 0.5]");
  }
  if (!(p.tau_s >= 0.0 && p.tau_s <= 1.0)) {
    throw std::runtime_error("DelayCompShim " + name + ": delay_comp_tau_s must be in [0, 1.0]");
  }

  // 넘김 정착(기본 끔)
  Settle st;
  st.enabled = node->get_parameter(n + "delay_comp_settle_enabled").as_bool();
  if (st.enabled) {
    // 수치는 켰을 때만 선언 · 읽는다(끄면 지금과 같게: 타입이 틀린 덮어쓰기로 실패하지 않는다)
    declare_parameter_if_not_declared(node, n + "delay_comp_settle_w_thresh", ParameterValue(0.3));
    declare_parameter_if_not_declared(node, n + "delay_comp_settle_max_s", ParameterValue(0.4));
    declare_parameter_if_not_declared(node, n + "delay_comp_settle_decel", ParameterValue(2.0));
    declare_parameter_if_not_declared(node, n + "delay_comp_settle_gap_s", ParameterValue(0.075));
    st.w_thresh = node->get_parameter(n + "delay_comp_settle_w_thresh").as_double();
    st.max_s = node->get_parameter(n + "delay_comp_settle_max_s").as_double();
    st.decel = node->get_parameter(n + "delay_comp_settle_decel").as_double();
    st.gap_s = node->get_parameter(n + "delay_comp_settle_gap_s").as_double();
    if (!enabled_) {
      throw std::runtime_error(
        "DelayCompShim " + name + ": delay_comp_settle_enabled needs delay_comp_enabled");
    }
    const auto range = [&name](double v, double hi, const char * key) {
        if (!(v > 0.0 && v <= hi)) {
          throw std::runtime_error(
            "DelayCompShim " + name + ": " + key + " must be in (0, " + std::to_string(hi) + "]");
        }
      };
    range(st.w_thresh, 2.0, "delay_comp_settle_w_thresh");
    range(st.max_s, 2.0, "delay_comp_settle_max_s");
    range(st.decel, 50.0, "delay_comp_settle_decel");
    range(st.gap_s, 1.0, "delay_comp_settle_gap_s");
    declare_parameter_if_not_declared(node, "controller_frequency", ParameterValue(20.0));
    const double hz = node->get_parameter("controller_frequency").as_double();
    if (!(hz > 0.0)) {
      throw std::runtime_error("DelayCompShim " + name + ": controller_frequency must be > 0");
    }
    st.dt = 1.0 / hz;
  }
  settle_ = st;
  costmap_ros_ = costmap_ros;
  tf_ = tf;

  // 도착 단계(기본 끔). 수치는 켰을 때만 선언 · 읽는다
  Arrive ar;
  ar.enabled = node->get_parameter(n + "delay_comp_arrive_enabled").as_bool();
  if (ar.enabled) {
    if (!enabled_) {
      throw std::runtime_error(
        "DelayCompShim " + name + ": delay_comp_arrive_enabled needs delay_comp_enabled");
    }
    const auto num = [&](const char * key, double def, double hi) {
        const std::string k = n + "delay_comp_arrive_" + key;
        declare_parameter_if_not_declared(node, k, ParameterValue(def));
        const double v = node->get_parameter(k).as_double();
        if (!(v > 0.0 && v <= hi)) {
          throw std::runtime_error(
            "DelayCompShim " + name + ": delay_comp_arrive_" + key + " must be in (0, " +
            std::to_string(hi) + "]");
        }
        return v;
      };
    ar.dist_m = num("dist_m", 0.15, 1.0);
    ar.min_v = num("min_v", 0.08, 1.0);
    ar.scale_dist_m = num("scale_dist_m", 0.10, 1.0);
    ar.rotate_min_angle = num("rotate_min_angle", 0.7, M_PI);
    ar.rotate_w = num("rotate_w", 1.0, 5.0);
    ar.max_angular_accel = num("max_angular_accel", 3.2, 50.0);
    ar.check_s = num("check_s", 0.5, 5.0);
    declare_parameter_if_not_declared(node, "controller_frequency", ParameterValue(20.0));
    const double hz = node->get_parameter("controller_frequency").as_double();
    if (!(hz > 0.0)) {
      throw std::runtime_error("DelayCompShim " + name + ": controller_frequency must be > 0");
    }
    ar.dt = 1.0 / hz;
  }

  // 안쪽 controller는 같은 이름으로: 그 파라미터를 그대로 읽는다
  inner_ = createInner(inner_type);
  inner_->configure(parent, name, tf, costmap_ros);

  if (ar.enabled) {
    // 속도 한계 · 변환 허용 시간은 안쪽(MPPI)이 선언한 값, 없으면 도착 단계 값
    const auto own = [&](const char * key, const char * fallback, double def) {
        const std::string k = n + key;
        if (node->has_parameter(k)) {
          return node->get_parameter(k).as_double();
        }
        const std::string f = n + fallback;
        declare_parameter_if_not_declared(node, f, ParameterValue(def));
        return node->get_parameter(f).as_double();
      };
    ar.vx_max = own("vx_max", "delay_comp_arrive_vx_max", 0.12);
    ar.wz_max = own("wz_max", "delay_comp_arrive_wz_max", 1.0);
    ar.transform_tolerance = own(
      "transform_tolerance", "delay_comp_arrive_transform_tolerance", 0.1);
    if (!(ar.vx_max >= ar.min_v && ar.wz_max > 0.0 && ar.transform_tolerance >= 0.0)) {
      throw std::runtime_error(
        "DelayCompShim " + name + ": arrive needs vx_max >= delay_comp_arrive_min_v, wz_max > 0");
    }
  }
  arrive_ = ar;

  {
    std::lock_guard<std::mutex> lock(hist_mutex_);
    predictor_ = DelayPredictor(p);
  }

  if (enabled_) {
    declare_parameter_if_not_declared(node, "enable_stamped_cmd_vel", ParameterValue(false));
    const bool stamped = node->get_parameter("enable_stamped_cmd_vel").as_bool();
    if (stamped) {
      stamped_sub_ = node->create_subscription<geometry_msgs::msg::TwistStamped>(
        topic, rclcpp::QoS(10),
        [this](geometry_msgs::msg::TwistStamped::ConstSharedPtr m) {
          onCmd(m->twist.linear.x, m->twist.angular.z);
        });
    } else {
      twist_sub_ = node->create_subscription<geometry_msgs::msg::Twist>(
        topic, rclcpp::QoS(10),
        [this](geometry_msgs::msg::Twist::ConstSharedPtr m) {
          onCmd(m->linear.x, m->angular.z);
        });
    }
    pred_pub_ = node->create_publisher<nav_msgs::msg::Odometry>(name + "/delay_comp_pred", 10);
    RCLCPP_INFO(logger_,
      "%s: delay compensation for %s on (d %.3f s, tau %.3f s, stamp age %s max %.3f s, "
      "cmd %s%s, hold %.3f s, history %.2f s)",
      name.c_str(), inner_type.c_str(), p.delay_s, p.tau_s, p.use_stamp_age ? "on" : "off",
      p.age_max_s, topic.c_str(), stamped ? " stamped" : "", p.cmd_hold_s, p.history_s);
    if (settle_.enabled) {
      RCLCPP_INFO(logger_,
        "%s: handoff settle on (|w| < %.2f rad/s, max %.2f s, decel %.2f rad/s^2, gap %.3f s, "
        "dt %.3f s)", name.c_str(), settle_.w_thresh, settle_.max_s, settle_.decel, settle_.gap_s,
        settle_.dt);
    }
    if (arrive_.enabled) {
      RCLCPP_INFO(logger_,
        "%s: arrive stage on (goal within %.2f m, v %.2f~%.2f m/s, scale %.2f m, rotate over "
        "%.2f rad at %.2f rad/s, w max %.2f rad/s, accel %.2f rad/s^2, check %.2f s)",
        name.c_str(), arrive_.dist_m, arrive_.min_v, arrive_.vx_max, arrive_.scale_dist_m,
        arrive_.rotate_min_angle, arrive_.rotate_w, arrive_.wz_max, arrive_.max_angular_accel,
        arrive_.check_s);
    }
  } else {
    RCLCPP_INFO(logger_, "%s: delay compensation for %s off (pass-through)",
      name.c_str(), inner_type.c_str());
  }
}

void DelayCompShim::cleanup()
{
  if (inner_) {
    inner_->cleanup();
  }
  inner_.reset();
  twist_sub_.reset();
  stamped_sub_.reset();
  pred_pub_.reset();
}

void DelayCompShim::activate()
{
  inner_->activate();
  if (pred_pub_) {
    pred_pub_->on_activate();
  }
}

void DelayCompShim::deactivate()
{
  inner_->deactivate();
  if (pred_pub_) {
    pred_pub_->on_deactivate();
  }
  std::lock_guard<std::mutex> lock(stats_mutex_);
  const double np = predicted_ > 0 ? static_cast<double>(predicted_) : 1.0;
  const double nr = predict_runs_ > 0 ? static_cast<double>(predict_runs_) : 1.0;
  char buf[512];
  std::snprintf(buf, sizeof(buf),
    "delay_comp %s: calls=%zu predicted=%zu unknown_cmd=%zu stamp_bad=%zu horizon_ms_mean=%.1f "
    "dyaw_abs_mean=%.4f predict_us_mean=%.1f predict_us_max=%.1f predict_over_500us=%zu",
    plugin_name_.c_str(), calls_, predicted_, unknown_, stamp_bad_,
    horizon_s_sum_ / np * 1000.0, dyaw_abs_sum_ / np, predict_us_sum_ / nr, predict_us_max_,
    predict_over_500us_);
  last_summary_line_ = buf;
  logSummary(last_summary_line_);
  if (settle_.enabled) {
    const double nd = settle_done_ > 0 ? static_cast<double>(settle_done_) : 1.0;
    const double ns = settles_ > 0 ? static_cast<double>(settles_) : 1.0;
    std::snprintf(buf, sizeof(buf),
      "delay_comp_settle %s: handoffs=%zu settles=%zu timeouts=%zu blocked=%zu wait_s_mean=%.3f "
      "wait_s_max=%.3f w_start_abs_mean=%.3f w_end_abs_mean=%.3f",
      plugin_name_.c_str(), handoffs_, settles_, timeouts_, blocked_, wait_sum_ / nd, wait_max_,
      w_start_sum_ / ns, w_end_sum_ / nd);
    last_settle_line_ = buf;
    logSummary(last_settle_line_);
  }
  if (arrive_.enabled) {
    std::snprintf(buf, sizeof(buf),
      "delay_comp_arrive %s: entries=%zu arrive_cycles=%zu rotate_cycles=%zu blocked_cycles=%zu",
      plugin_name_.c_str(), arrive_entries_, arrive_cycles_, rotate_cycles_, arrive_blocked_);
    last_arrive_line_ = buf;
    logSummary(last_arrive_line_);
  }
}

// ---- 넘기기 ----

void DelayCompShim::setPlan(const nav_msgs::msg::Path & path)
{
  inner_->setPlan(path);
  if (arrive_.enabled) {
    have_goal_ = !path.poses.empty();
    if (have_goal_) {
      goal_ = path.poses.back();
      if (goal_.header.frame_id.empty()) {
        goal_.header.frame_id = path.header.frame_id;
      }
    }
  }
}

geometry_msgs::msg::TwistStamped DelayCompShim::computeVelocityCommands(
  const geometry_msgs::msg::PoseStamped & pose, const geometry_msgs::msg::Twist & velocity,
  nav2_core::GoalChecker * goal_checker)
{
  if (!enabled_) {
    {
      std::lock_guard<std::mutex> lock(stats_mutex_);
      ++calls_;
    }
    return inner_->computeVelocityCommands(pose, velocity, goal_checker);
  }

  State s0;
  s0.x = pose.pose.position.x;
  s0.y = pose.pose.position.y;
  s0.yaw = yawOf(pose.pose.orientation);
  s0.v = velocity.linear.x;
  s0.w = velocity.angular.z;
  const double now = nowSec();
  const double stamp = rclcpp::Time(pose.header.stamp).seconds();

  const auto start = Clock::now();
  Prediction r;
  {
    std::lock_guard<std::mutex> lock(hist_mutex_);
    // 명령이 끊겨도 보관 길이를 넘긴 기록은 쓰지 않는다
    predictor_.prune(now);
    r = predictor_.predictAt(s0, now, stamp);
  }
  const double us = std::chrono::duration<double, std::micro>(Clock::now() - start).count();
  const bool moved = r.t1 > r.t0;

  {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++calls_;
    ++predict_runs_;
    predict_us_sum_ += us;
    predict_us_max_ = std::max(predict_us_max_, us);
    if (us > 500.0) {
      ++predict_over_500us_;
    }
    if (r.stamp_bad) {
      ++stamp_bad_;
    }
    if (moved) {
      ++predicted_;
      horizon_s_sum_ += r.t1 - r.t0;
      dyaw_abs_sum_ += std::abs(r.state.yaw - s0.yaw);
      if (r.unknown) {
        ++unknown_;
      }
    }
  }
  if (settle_.enabled) {
    settleBegin(now, moved ? r.state.w : s0.w);
  }
  if (!moved) {
    auto out = inner_->computeVelocityCommands(pose, velocity, goal_checker);
    // 예측 구간 0: r.state = s0
    const bool settled = settle_.enabled && settleStep(now, s0, r, out);
    if (arrive_.enabled) {
      arriveCycle(settled, now, r.state, pose.header.frame_id, out);
    }
    return out;
  }
  if (r.unknown) {
    RCLCPP_WARN_THROTTLE(logger_, steady_ros_clock_, 5000,
      "%s: no recent command on the command topic, holding velocity in prediction",
      plugin_name_.c_str());
  }

  // x · y · yaw만 바꾸고 머리 · z는 그대로
  geometry_msgs::msg::PoseStamped pose_pred = pose;
  pose_pred.pose.position.x = r.state.x;
  pose_pred.pose.position.y = r.state.y;
  pose_pred.pose.orientation = rotateYaw(pose.pose.orientation, r.state.yaw - s0.yaw);
  geometry_msgs::msg::Twist vel_pred = velocity;
  vel_pred.linear.x = r.state.v;
  vel_pred.angular.z = r.state.w;

  if (pred_pub_ && pred_pub_->is_activated()) {
    nav_msgs::msg::Odometry odom;
    odom.header.frame_id = pose.header.frame_id;
    odom.header.stamp = rclcpp::Time(
      static_cast<int64_t>(std::llround(r.t1 * 1e9)), clock_->get_clock_type());
    odom.pose.pose = pose_pred.pose;
    odom.twist.twist = vel_pred;
    pred_pub_->publish(odom);
  }

  auto out = inner_->computeVelocityCommands(pose_pred, vel_pred, goal_checker);
  const bool settled = settle_.enabled && settleStep(now, s0, r, out);
  if (arrive_.enabled) {
    arriveCycle(settled, now, r.state, pose.header.frame_id, out);
  }
  return out;
}

bool DelayCompShim::cancel()
{
  if (settle_.enabled) {
    settleStop();
  }
  return inner_->cancel();
}

void DelayCompShim::setSpeedLimit(const double & speed_limit, const bool & percentage)
{
  inner_->setSpeedLimit(speed_limit, percentage);
  if (arrive_.enabled) {
    // 도착 명령도 같은 한계를 따른다. 0 이하 = 한계 없음
    arrive_v_cap_ = speed_limit <= 0.0 ? 0.0 :
      (percentage ? arrive_.vx_max * speed_limit / 100.0 : speed_limit);
  }
}

void DelayCompShim::reset()
{
  // 이미 나간 명령은 goal이 바뀌어도 먹히므로 기록은 지우지 않는다
  inner_->reset();
  if (settle_.enabled) {
    settleStop();
  }
}

// ---- 넘김 정착 ----

void DelayCompShim::settleStop()
{
  // 정착을 끝내고, 이 시각까지 받은 명령으로는 정착을 시작하지 않는다
  settling_ = false;
  settle_first_ = false;
  have_last_call_ = false;
  have_out_ = false;
  reset_time_ = nowSec();
}

void DelayCompShim::settleBegin(double now, double w_pred)
{
  const bool gap = !have_last_call_ || now - last_call_ > settle_.gap_s;
  have_last_call_ = true;
  last_call_ = now;
  if (!gap) {
    return;
  }
  Cmd last;
  bool have;
  double hold;
  std::size_t count;
  {
    std::lock_guard<std::mutex> lock(hist_mutex_);
    have = predictor_.last(last);
    hold = predictor_.params().cmd_hold_s;
    count = cmd_count_;
  }
  // 직전 출력 뒤 받은 명령이 없거나(자기 출력이 아직 닿지 않음), 하나뿐이고 자기 출력과 같으면
  // 그 사이 다른 명령이 없었다(주기 지연 · 놓침). controller_server는 한 주기에 명령 하나를 낸다.
  // 넘김이 아니고, 하던 정착은 처음 시작 시각 그대로 잇는다
  if (have_out_) {
    const std::size_t n = count - out_count_;
    if (n == 0 || (n == 1 && have && last.v == out_v_ && last.w == out_w_)) {
      return;
    }
  }
  // 빈틈 사이 다른 명령(RotationShim 재개입 등)이 나갔다: 앞 정착은 끝내고 새로 본다
  if (settling_) {
    settleFinish(now, w_pred, false, false);
  }
  // RotationShim 꼴(v 0, w ≠ 0)이고, reset 뒤에 받았고, 낡지 않은 명령이어야 넘김이다
  if (!have || last.v != 0.0 || last.w == 0.0 || last.t <= reset_time_ || now - last.t > hold) {
    return;
  }
  std::lock_guard<std::mutex> lock(stats_mutex_);
  ++handoffs_;
  if (std::abs(w_pred) < settle_.w_thresh) {
    return;
  }
  settling_ = true;
  settle_first_ = true;
  settle_start_ = now;
  settle_w_prev_ = last.w;
}

bool DelayCompShim::settleStep(
  double now, const State & s_now, const Prediction & r, geometry_msgs::msg::TwistStamped & out)
{
  if (settling_) {
    const double wp = r.state.w;
    const bool low = std::abs(wp) < settle_.w_thresh;
    const bool timeout = now - settle_start_ >= settle_.max_s;
    // 감속 한계는 명령 기준: 앞 명령 |w|에서 주기마다 decel · dt만큼 줄인다(명령의 감속 = decel).
    // 실제 회전은 응답 지연만큼 늦게 따라온다. 예측 w는 끝 판정(문턱 · 충돌 검사)에만 쓴다.
    // 방향은 앞 명령 그대로, 한 번 0이 되면 0을 유지한다
    const double w_cmd = std::copysign(
      std::max(0.0, std::abs(settle_w_prev_) - settle_.decel * settle_.dt), settle_w_prev_);
    if (low || timeout) {
      settleFinish(now, wp, timeout && !low, false);
    } else if (!settleSweepFree(s_now, r, w_cmd)) {
      {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        ++blocked_;
      }
      settleFinish(now, wp, false, true);
    } else {
      {
        std::lock_guard<std::mutex> lock(stats_mutex_);
        if (settle_first_) {
          ++settles_;
          w_start_sum_ += std::abs(wp);
          settle_first_ = false;
        }
      }
      settle_w_prev_ = w_cmd;
      out.twist = geometry_msgs::msg::Twist();
      out.twist.angular.z = w_cmd;
    }
  }
  settleNoteOut(out);
  return settling_;
}

void DelayCompShim::settleNoteOut(const geometry_msgs::msg::TwistStamped & out)
{
  have_out_ = true;
  {
    std::lock_guard<std::mutex> lock(hist_mutex_);
    out_count_ = cmd_count_;
  }
  out_v_ = out.twist.linear.x;
  out_w_ = out.twist.angular.z;
}

void DelayCompShim::settleFinish(double now, double w_pred, bool timeout, bool /*blocked*/)
{
  settling_ = false;
  if (settle_first_) {
    // 정착 명령을 하나도 내지 않았다(시작에서 걸림)
    settle_first_ = false;
    return;
  }
  std::lock_guard<std::mutex> lock(stats_mutex_);
  const double wait = now - settle_start_;
  ++settle_done_;
  wait_sum_ += wait;
  wait_max_ = std::max(wait_max_, wait);
  w_end_sum_ += std::abs(w_pred);
  if (timeout) {
    ++timeouts_;
  }
}

bool DelayCompShim::settleSweepFree(const State & s0, const Prediction & r, double w_cmd)
{
  // 지연 동안의 예측 궤적: s0(t0)부터 r.state(t1)까지 0.01 s 이하 간격의 자세
  if (r.t1 > r.t0) {
    const int n = std::max(1, static_cast<int>(std::ceil((r.t1 - r.t0) / 0.01 - 1e-9)));
    for (int k = 0; k <= n; ++k) {
      State st = s0;
      if (k == n) {
        st = r.state;
      } else if (k > 0) {
        std::lock_guard<std::mutex> lock(hist_mutex_);
        st = predictor_.predict(s0, r.t0, r.t0 + (r.t1 - r.t0) * k / n).state;
      }
      if (footprintCost(st.x, st.y, st.yaw) >= nav2_costmap_2d::LETHAL_OBSTACLE) {
        return false;
      }
    }
  }
  // 그 뒤 남은 회전: 예측 w와 이번 명령 w 각각으로 decel로 서기까지 + 응답 시정수만큼, 예측 위치에서.
  // 명령은 예측보다 크거나 반대 방향일 수 있으므로(v3) 두 쪽을 모두 덮는다.
  // 지금 yaw에서 음 · 양 방향으로 따로 돌려 보아 지금 yaw를 늘 검사한다
  const double tau = predictor_.params().tau_s;
  const auto reach = [&](double w) {
      return std::copysign(w * w / (2.0 * settle_.decel) + std::abs(w) * tau, w);
    };
  const double a = reach(r.state.w);
  const double b = reach(w_cmd);
  const double yaw = r.t1 > r.t0 ? r.state.yaw : s0.yaw;
  return sweepFree(r.state.x, r.state.y, yaw, yaw + std::min({0.0, a, b})) &&
         sweepFree(r.state.x, r.state.y, yaw, yaw + std::max({0.0, a, b}));
}

bool DelayCompShim::sweepFree(double x, double y, double yaw_from, double yaw_to)
{
  const double d = yaw_to - yaw_from;
  const int n = std::max(1, static_cast<int>(std::ceil(std::abs(d) / 0.05 - 1e-9)));
  for (int k = 0; k <= n; ++k) {
    if (footprintCost(x, y, yaw_from + d * k / n) >= nav2_costmap_2d::LETHAL_OBSTACLE) {
      return false;
    }
  }
  return true;
}

double DelayCompShim::footprintCost(double x, double y, double yaw)
{
  if (!costmap_ros_) {
    return nav2_costmap_2d::LETHAL_OBSTACLE;
  }
  auto * costmap = costmap_ros_->getCostmap();
  std::unique_lock<nav2_costmap_2d::Costmap2D::mutex_t> lock(*(costmap->getMutex()));
  nav2_costmap_2d::FootprintCollisionChecker<nav2_costmap_2d::Costmap2D *> checker(costmap);
  double cost = checker.footprintCostAtPose(x, y, yaw, costmap_ros_->getRobotFootprint());
  // RotationShim과 같게: 모름은 모름을 추적할 때만 걸림으로 본다
  if (cost == nav2_costmap_2d::NO_INFORMATION &&
    !costmap_ros_->getLayeredCostmap()->isTrackingUnknown())
  {
    cost = nav2_costmap_2d::FREE_SPACE;
  }
  return cost;
}

// ---- 도착 단계 ----

void DelayCompShim::arriveCycle(
  bool settled, double now, const State & s, const std::string & frame,
  geometry_msgs::msg::TwistStamped & out)
{
  // 정착이 먼저: 정착 명령을 낸 주기에는 끼지 않는다
  if (!settled && arriveStep(now, s, frame, out) && settle_.enabled) {
    settleNoteOut(out);  // 도착 회전(v 0)을 다음 주기에 넘김으로 보지 않게
  }
  have_w_prev_ = true;
  w_prev_ = out.twist.angular.z;
  w_prev_t_ = now;
}

bool DelayCompShim::arriveStep(
  double now, const State & s, const std::string & frame, geometry_msgs::msg::TwistStamped & out)
{
  if (!have_goal_) {
    arrive_in_ = false;
    return false;
  }
  geometry_msgs::msg::PoseStamped g = goal_;
  if (!g.header.frame_id.empty() && !frame.empty() && g.header.frame_id != frame) {
    // goal은 멈춰 있으니 가장 늦은 변환으로
    geometry_msgs::msg::PoseStamped in = goal_;
    in.header.stamp = builtin_interfaces::msg::Time();
    if (!tf_ ||
      !nav2_util::transformPoseInTargetFrame(in, g, *tf_, frame, arrive_.transform_tolerance))
    {
      arrive_in_ = false;
      return false;
    }
  }
  const double dx = g.pose.position.x - s.x;
  const double dy = g.pose.position.y - s.y;
  const double d = std::hypot(dx, dy);
  if (!(d <= arrive_.dist_m)) {
    arrive_in_ = false;
    return false;
  }
  if (!arrive_in_) {
    arrive_in_ = true;
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++arrive_entries_;
  }
  // α: 앞당긴 자세의 방향과 goal 쪽 방향의 차이
  const double alpha = d > 0.0 ? std::remainder(std::atan2(dy, dx) - s.yaw, 2.0 * M_PI) : 0.0;
  const bool rotate = std::abs(alpha) > arrive_.rotate_min_angle;
  double v = 0.0;
  double w = 0.0;
  if (rotate) {
    w = std::copysign(arrive_.rotate_w, alpha);
  } else {
    v = std::min(
      std::max(arrive_.vx_max * d / arrive_.scale_dist_m, arrive_.min_v), arrive_.vx_max);
    const double cap = arrive_v_cap_;
    if (cap > 0.0) {
      v = std::min(v, cap);
    }
    w = d > 0.0 ? v * 2.0 * std::sin(alpha) / d : 0.0;
    w = std::min(std::max(w, -arrive_.wz_max), arrive_.wz_max);
  }
  // w 변화 자르기: 바로 앞 주기에 돌려준 w 기준. 한 주기라도 비었으면(바깥 RotationShim 등) 앞당긴 w 기준
  const double base = have_w_prev_ && now - w_prev_t_ <= 1.5 * arrive_.dt ? w_prev_ : s.w;
  const double lim = arrive_.max_angular_accel * arrive_.dt;
  w = std::min(std::max(w, base - lim), base + lim);
  if (!rollFree(s, v, w, arrive_.check_s)) {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++arrive_blocked_;
    return false;
  }
  {
    std::lock_guard<std::mutex> lock(stats_mutex_);
    ++arrive_cycles_;
    if (rotate) {
      ++rotate_cycles_;
    }
  }
  out.twist = geometry_msgs::msg::Twist();
  out.twist.linear.x = v;
  out.twist.angular.z = w;
  return true;
}

bool DelayCompShim::rollFree(const State & s, double v, double w, double t)
{
  const int n = std::max(1, static_cast<int>(std::ceil(
      std::max(std::abs(w) * t / 0.05, std::abs(v) * t / 0.01) - 1e-9)));
  for (int k = 0; k <= n; ++k) {
    const double tk = t * k / n;
    const double yaw = s.yaw + w * tk;
    double x = s.x;
    double y = s.y;
    if (std::abs(w) < 1e-9) {
      x += v * tk * std::cos(s.yaw);
      y += v * tk * std::sin(s.yaw);
    } else {
      x += v / w * (std::sin(yaw) - std::sin(s.yaw));
      y -= v / w * (std::cos(yaw) - std::cos(s.yaw));
    }
    if (footprintCost(x, y, yaw) >= nav2_costmap_2d::LETHAL_OBSTACLE) {
      return false;
    }
  }
  return true;
}

// ---- 기록 ----

void DelayCompShim::onCmd(double v, double w)
{
  const double now = nowSec();
  std::lock_guard<std::mutex> lock(hist_mutex_);
  predictor_.add(now, v, w);
  predictor_.prune(now);
  ++cmd_count_;
}

void DelayCompShim::logSummary(const std::string & line)
{
  if (summary_warn_) {
    RCLCPP_WARN(logger_, "%s", line.c_str());
  } else {
    RCLCPP_INFO(logger_, "%s", line.c_str());
  }
}

}  // namespace pode_delay_comp

PLUGINLIB_EXPORT_CLASS(pode_delay_comp::DelayCompShim, nav2_core::Controller)
