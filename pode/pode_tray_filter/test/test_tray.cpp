#include <gtest/gtest.h>

#include <cmath>
#include <limits>
#include <vector>

#include "pode_tray_filter/tray.hpp"

using pode_tray_filter::dropTray;

namespace
{
constexpr double DEG = M_PI / 180.0;
const pode_tray_filter::Tray TRAY{130 * DEG, 170 * DEG, 0.09};

// 1도 간격 360빔, 모두 range
std::vector<float> ring(float range) {return std::vector<float>(360, range);}

// 로봇 앞 기준 각도(도)의 빔이 지워졌나. 라이다는 뒤를 보고 달려 있다(mount_yaw = 180도)
bool gone(const std::vector<float> & r, int robot_deg)
{
  return std::isnan(r[((robot_deg % 360) + 360) % 360]);
}
}  // namespace

TEST(Tray, DropsOnlyTheRearCornersWithinReach)
{
  auto r = ring(0.077f);  // 12-24 pode1 오른쪽 뒤 기둥 거리
  EXPECT_NEAR(dropTray(r, -M_PI, DEG, M_PI, TRAY), 80, 2);  // 양 끝 빔은 반올림에 따라
  for (int deg : {131, 140, 150, 169, -131, -140, -150, -169}) {EXPECT_TRUE(gone(r, deg)) << deg;}
  for (int deg : {0, 45, 90, 128, 172, 180, -45, -90, -128, -172}) {
    EXPECT_FALSE(gone(r, deg)) << deg;
  }
}

TEST(Tray, KeepsObjectsBeyondTheReach)
{
  auto r = ring(0.095f);
  EXPECT_EQ(dropTray(r, -M_PI, DEG, M_PI, TRAY), 0u);
}

TEST(Tray, FollowsTheMountingDirection)
{
  auto r = ring(0.077f);
  dropTray(r, 0.0, DEG, 0.0, TRAY);  // 라이다 0도가 로봇 앞
  EXPECT_TRUE(gone(r, 140));
  EXPECT_FALSE(gone(r, 40));
  r = ring(0.077f);
  dropTray(r, 0.0, DEG, M_PI, TRAY);  // 라이다 0도가 로봇 뒤
  EXPECT_FALSE(std::isnan(r[140]));
  EXPECT_TRUE(std::isnan(r[40]));
}

TEST(Tray, LeavesInvalidBeamsAsTheyCame)
{
  auto r = ring(std::numeric_limits<float>::infinity());
  r[140] = std::numeric_limits<float>::quiet_NaN();
  EXPECT_EQ(dropTray(r, 0.0, DEG, 0.0, TRAY), 0u);
  EXPECT_TRUE(std::isinf(r[141]));
}
