#pragma once
// 시간 판단만 담는다(ROS 없음).
#include <chrono>
#include <optional>

namespace pode_cmd_watchdog
{

using Clock = std::chrono::steady_clock;
constexpr std::chrono::milliseconds kWatchdog{400};

class WatchdogRule
{
public:
  // 움직이는 명령(NaN 포함)이면 시각을 적고, 둘 다 0이면 지운다.
  void onCommand(double linear_x, double angular_z, Clock::time_point now)
  {
    const bool moving = linear_x != 0.0 || angular_z != 0.0;
    if (moving) {
      since_ = now;
    } else {
      since_.reset();
    }
  }

  // 적힌 시각에서 kWatchdog보다 오래 지났는가(정확히 같으면 아직 아니다).
  bool overdue(Clock::time_point now) const
  {
    return since_.has_value() && now - *since_ > kWatchdog;
  }

private:
  std::optional<Clock::time_point> since_;
};

}  // namespace pode_cmd_watchdog
