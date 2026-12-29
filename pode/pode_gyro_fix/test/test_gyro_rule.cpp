#include <gtest/gtest.h>

#include <cmath>

#include "pode_gyro_fix/gyro_rule.hpp"

using pode_gyro_fix::GyroRule;

TEST(GyroRule, DividesByTheScale)
{
  GyroRule r(1.035, 0.2);
  EXPECT_NEAR(*r.onGyro(1.035, 0.0), 1.0, 1e-12);
  EXPECT_NEAR(*r.onGyro(-0.5175, 0.0), -0.5, 1e-12);
}

TEST(GyroRule, WheelsStandInOnlyWhileTheGyroIsSilent)
{
  GyroRule r(1.035, 0.2);
  EXPECT_NEAR(*r.onWheel(0.3, 0.0), 0.3, 1e-12);  // 자이로가 아직 안 옴
  r.onGyro(0.1, 1.0);
  EXPECT_FALSE(r.onWheel(0.3, 1.19));
  EXPECT_TRUE(r.onWheel(0.3, 1.21));
  r.onGyro(0.1, 2.0);
  EXPECT_FALSE(r.onWheel(0.3, 2.1));
}

TEST(GyroRule, WheelsAreLostOnlyAfterTheyWereSeen)
{
  GyroRule r(1.035, 0.2);
  EXPECT_FALSE(r.wheelsLost(100.0));  // 아직 안 온 것은 끊긴 것이 아니다
  r.onWheel(0.0, 100.0);
  EXPECT_FALSE(r.wheelsLost(100.9));
  EXPECT_TRUE(r.wheelsLost(101.1));
  r.onWheel(0.0, 101.2);
  EXPECT_FALSE(r.wheelsLost(101.3));
}

TEST(GyroRule, NonFiniteValuesAreDropped)
{
  GyroRule r(1.035, 0.2);
  EXPECT_FALSE(r.onGyro(std::nan(""), 0.0));
  EXPECT_TRUE(r.onWheel(0.3, 0.01));  // 숫자가 아닌 값은 온 것으로 치지 않는다
  EXPECT_FALSE(r.onWheel(std::nan(""), 0.01));
}

TEST(GyroRule, RefusesBadParameters)
{
  EXPECT_THROW(GyroRule(0.0, 0.2), std::invalid_argument);
  EXPECT_THROW(GyroRule(57.3, 0.2), std::invalid_argument);
  EXPECT_THROW(GyroRule(1.035, 0.0), std::invalid_argument);
}
