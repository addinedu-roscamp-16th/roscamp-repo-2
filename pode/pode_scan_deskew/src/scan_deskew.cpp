// scan_raw(라이다)를 바퀴 TF로 펴서 scan으로 낸다. stamp는 그대로 두고 모든 빔을 그 시각의 자세로 옮긴다.
// 마지막 빔보다 늦은 TF가 올 때까지 기다린다. 다음 스캔이 올 때까지도 안 오면 받은 대로 낸다.
#include <memory>
#include <optional>
#include <string>
#include <utility>

#include "pode_scan_deskew/deskew.hpp"
#include "rclcpp/rclcpp.hpp"
#include "sensor_msgs/msg/laser_scan.hpp"
#include "tf2/buffer_core.h"
#include "tf2/exceptions.h"
#include "tf2_msgs/msg/tf_message.hpp"

namespace
{

using sensor_msgs::msg::LaserScan;
using pode_scan_deskew::Pose2;

Pose2 flat(const geometry_msgs::msg::Transform & t)
{
  const auto & q = t.rotation;
  return {t.translation.x, t.translation.y,
    std::atan2(2 * (q.w * q.z + q.x * q.y), 1 - 2 * (q.y * q.y + q.z * q.z))};
}

class ScanDeskew : public rclcpp::Node
{
public:
  ScanDeskew()
  : Node("scan_deskew"), odom_(declare_parameter("odom_frame", "odom")),
    base_(declare_parameter("base_frame", "base_footprint"))
  {
    pub_ = create_publisher<LaserScan>("scan", 10);
    static_sub_ = create_subscription<tf2_msgs::msg::TFMessage>(
      "tf_static", rclcpp::QoS(100).transient_local(),
      [this](tf2_msgs::msg::TFMessage::ConstSharedPtr m) {
        for (const auto & t : m->transforms) {static_.setTransform(t, "tf_static", true);}
      });
    tf_sub_ = create_subscription<tf2_msgs::msg::TFMessage>(
      "tf", rclcpp::QoS(100), [this](tf2_msgs::msg::TFMessage::ConstSharedPtr m) {onTf(*m);});
    scan_sub_ = create_subscription<LaserScan>(
      "scan_raw", rclcpp::SensorDataQoS(), [this](LaserScan::UniquePtr m) {
        if (waiting_) {sendRaw("no wheel tf after the last beam");}
        waiting_ = std::move(m);
        tryFlatten();
      });
  }

private:
  void onTf(const tf2_msgs::msg::TFMessage & m)
  {
    for (const auto & t : m.transforms) {
      if (t.child_frame_id == base_ && t.header.frame_id == odom_) {
        history_.add(rclcpp::Time(t.header.stamp).nanoseconds(), flat(t.transform));
        if (waiting_) {tryFlatten();}
      }
    }
  }

  void tryFlatten()
  {
    using pode_scan_deskew::beamOffset;
    auto & m = *waiting_;
    const size_t n = m.ranges.size();
    const int64_t t0 = rclcpp::Time(m.header.stamp).nanoseconds();
    const int64_t t1 = t0 + (n ? beamOffset(0, n, m.time_increment) : 0);
    if (!history_.reaches(t1)) {return;}
    if (n < 2 || !history_.covers(t0, t1)) {return sendRaw("wheel tf starts after the scan");}
    if (!mount_ || mount_frame_ != m.header.frame_id) {
      try {
        mount_ = flat(static_.lookupTransform(base_, m.header.frame_id, tf2::TimePointZero).transform);
        mount_frame_ = m.header.frame_id;
      } catch (const tf2::TransformException & e) {
        return sendRaw(e.what());
      }
    }
    auto out = pode_scan_deskew::deskew(
      {m.angle_min, m.angle_increment, m.range_min, std::move(m.ranges), std::move(m.intensities)},
      t0, m.time_increment, *mount_, history_);
    m.ranges = std::move(out.ranges);
    m.intensities = std::move(out.intensities);
    m.time_increment = 0.0f;  // 이제 모든 빔이 같은 시각이다
    pub_->publish(std::move(waiting_));
    waiting_.reset();
  }

  void sendRaw(const std::string & why)
  {
    RCLCPP_WARN_THROTTLE(
      get_logger(), *get_clock(), 5000, "scan passed on as it came: %s", why.c_str());
    pub_->publish(std::move(waiting_));
    waiting_.reset();
  }

  std::string odom_, base_, mount_frame_;
  std::optional<Pose2> mount_;
  pode_scan_deskew::PoseHistory history_;
  tf2::BufferCore static_;
  LaserScan::UniquePtr waiting_;
  rclcpp::Publisher<LaserScan>::SharedPtr pub_;
  rclcpp::Subscription<tf2_msgs::msg::TFMessage>::SharedPtr static_sub_, tf_sub_;
  rclcpp::Subscription<LaserScan>::SharedPtr scan_sub_;
};

}  // namespace

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<ScanDeskew>());
  rclcpp::shutdown();
  return 0;
}
