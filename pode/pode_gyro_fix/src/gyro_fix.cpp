// imu_raw의 yaw 속도를 크기만 고쳐 imu_ekf로 낸다. 자이로가 끊기면 바퀴 회전 속도를 대신 낸다
// (안 그러면 EKF가 마지막 회전 속도로 계속 도는 것으로 안다). 튄 값은 EKF의 이상값 문턱이 거른다.
#include <chrono>
#include <memory>
#include <string>

#include "nav_msgs/msg/odometry.hpp"
#include "pode_gyro_fix/gyro_rule.hpp"
#include "rclcpp/rclcpp.hpp"
#include "sensor_msgs/msg/imu.hpp"

namespace
{

// IMU 노드가 내는 분산과 같은 값. EKF의 이상값 문턱은 이 값에 맞춰 정했다
constexpr double kGyroVariance = 0.01;

double steadyNow()
{
  return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

class GyroFix : public rclcpp::Node
{
public:
  GyroFix()
  : Node("gyro_fix"),
    rule_(declare_parameter("gyro_scale", 1.035), declare_parameter("gyro_timeout_s", 0.2)),
    frame_(declare_parameter("frame_id", "base_footprint"))
  {
    pub_ = create_publisher<sensor_msgs::msg::Imu>("imu_ekf", 10);
    imu_ = create_subscription<sensor_msgs::msg::Imu>(
      "imu_raw", rclcpp::SensorDataQoS(), [this](sensor_msgs::msg::Imu::ConstSharedPtr m) {
        if (const auto w = rule_.onGyro(m->angular_velocity.z, steadyNow())) {
          if (on_wheels_) {RCLCPP_INFO(get_logger(), "gyro is here: using it");}
          on_wheels_ = false;
          send(m->header.stamp, *w);
        }
      });
    odom_ = create_subscription<nav_msgs::msg::Odometry>(
      "odom_wheel", rclcpp::SensorDataQoS(), [this](nav_msgs::msg::Odometry::ConstSharedPtr m) {
        if (const auto w = rule_.onWheel(m->twist.twist.angular.z, steadyNow())) {
          if (!on_wheels_) {RCLCPP_WARN(get_logger(), "no gyro: using the wheel yaw rate");}
          on_wheels_ = true;
          send(m->header.stamp, *w);
        }
      });
    // 바퀴가 끊기면 끝난다. launch는 노드가 하나라도 끝나면 모두 내린다
    watch_ = create_wall_timer(std::chrono::milliseconds(100), [this]() {
          if (rule_.wheelsLost(steadyNow())) {
            RCLCPP_ERROR(get_logger(), "odom_wheel stopped: ending so that the robot launch stops");
            rclcpp::shutdown();
          }
        });
  }

private:
  void send(const builtin_interfaces::msg::Time & stamp, double wz)
  {
    sensor_msgs::msg::Imu out;
    out.header.stamp = stamp;
    out.header.frame_id = frame_;
    out.orientation_covariance[0] = -1.0;  // 자세 · 가속도는 내지 않는다
    out.linear_acceleration_covariance[0] = -1.0;
    out.angular_velocity.z = wz;
    for (int i : {0, 4, 8}) {out.angular_velocity_covariance[i] = kGyroVariance;}
    pub_->publish(out);
  }

  pode_gyro_fix::GyroRule rule_;
  std::string frame_;
  bool on_wheels_{false};
  rclcpp::Publisher<sensor_msgs::msg::Imu>::SharedPtr pub_;
  rclcpp::Subscription<sensor_msgs::msg::Imu>::SharedPtr imu_;
  rclcpp::Subscription<nav_msgs::msg::Odometry>::SharedPtr odom_;
  rclcpp::TimerBase::SharedPtr watch_;
};

}  // namespace

int main(int argc, char ** argv)
{
  rclcpp::init(argc, argv);
  rclcpp::spin(std::make_shared<GyroFix>());
  rclcpp::shutdown();
  return 0;
}
