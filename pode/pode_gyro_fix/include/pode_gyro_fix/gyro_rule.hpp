// EKF에 넣을 yaw 속도를 고르는 규칙(ROS 없음)
#pragma once

#include <cmath>
#include <optional>
#include <stdexcept>

namespace pode_gyro_fix
{

class GyroRule
{
public:
  GyroRule(double scale, double timeout_s)
  : scale_(scale), timeout_s_(timeout_s)
  {
    if (!(std::isfinite(scale) && scale >= 0.9 && scale <= 1.1)) {
      throw std::invalid_argument("gyro_scale must be within 0.9 ~ 1.1");
    }
    if (!(std::isfinite(timeout_s) && timeout_s > 0.0)) {
      throw std::invalid_argument("gyro_timeout_s must be above 0");
    }
  }

  // 자이로 값이 왔을 때: 크기를 고친 값. 숫자가 아니면 버리고 온 것으로 치지 않는다
  std::optional<double> onGyro(double wz, double now_s)
  {
    if (!std::isfinite(wz)) {return std::nullopt;}
    last_gyro_s_ = now_s;
    return wz / scale_;
  }

  // 바퀴 odom이 왔을 때: 자이로가 끊겼으면 대신 쓸 바퀴 회전 속도
  std::optional<double> onWheel(double wz, double now_s)
  {
    last_wheel_s_ = now_s;
    if (last_gyro_s_ && now_s - *last_gyro_s_ <= timeout_s_) {return std::nullopt;}
    return std::isfinite(wz) ? std::optional<double>(wz) : std::nullopt;
  }

  // 오던 바퀴 odom이 끊겼는지. 끊긴 채 두면 EKF가 마지막 속도로 계속 나아간다
  bool wheelsLost(double now_s) const
  {
    return last_wheel_s_ && now_s - *last_wheel_s_ > kWheelTimeoutS;
  }

private:
  static constexpr double kWheelTimeoutS = 1.0;
  double scale_;
  double timeout_s_;
  std::optional<double> last_gyro_s_;
  std::optional<double> last_wheel_s_;
};

}  // namespace pode_gyro_fix
