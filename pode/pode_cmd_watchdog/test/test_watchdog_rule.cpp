#include <gtest/gtest.h>

#include <chrono>
#include <limits>

#include "pode_cmd_watchdog/watchdog_rule.hpp"

using namespace std::chrono_literals;
using pode_cmd_watchdog::Clock;
using pode_cmd_watchdog::WatchdogRule;

static const Clock::time_point t0{1000s};

TEST(WatchdogRule, NoCommandNeverOverdue)
{
  WatchdogRule r;
  EXPECT_FALSE(r.overdue(t0 + 100s));
}

TEST(WatchdogRule, BoundaryExactlyNotOverdue)
{
  WatchdogRule r;
  r.onCommand(0.1, 0.0, t0);
  EXPECT_FALSE(r.overdue(t0 + 399ms));
  EXPECT_FALSE(r.overdue(t0 + 400ms));
  EXPECT_TRUE(r.overdue(t0 + 401ms));
  EXPECT_TRUE(r.overdue(t0 + 400ms + 1ns));
}

TEST(WatchdogRule, ZeroCommandClears)
{
  WatchdogRule r;
  r.onCommand(0.1, 0.0, t0);
  r.onCommand(0.0, 0.0, t0 + 100ms);
  EXPECT_FALSE(r.overdue(t0 + 10s));
}

TEST(WatchdogRule, RotationOnlyCounts)
{
  WatchdogRule r;
  r.onCommand(0.0, 0.5, t0);
  EXPECT_TRUE(r.overdue(t0 + 500ms));
}

TEST(WatchdogRule, NanCounts)
{
  const double nan = std::numeric_limits<double>::quiet_NaN();
  WatchdogRule a;
  a.onCommand(nan, 0.0, t0);
  EXPECT_TRUE(a.overdue(t0 + 500ms));
  WatchdogRule b;
  b.onCommand(0.0, nan, t0);
  EXPECT_TRUE(b.overdue(t0 + 500ms));
}

TEST(WatchdogRule, NewCommandRestampsTime)
{
  WatchdogRule r;
  r.onCommand(0.1, 0.0, t0);
  r.onCommand(0.2, 0.0, t0 + 300ms);
  EXPECT_FALSE(r.overdue(t0 + 600ms));
  EXPECT_TRUE(r.overdue(t0 + 701ms));
}

int main(int argc, char ** argv)
{
  testing::InitGoogleTest(&argc, argv);
  return RUN_ALL_TESTS();
}
