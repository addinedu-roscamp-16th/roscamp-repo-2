#include <gtest/gtest.h>

#include <cmath>

#include "pode_scan_deskew/deskew.hpp"

using namespace pode_scan_deskew;  // NOLINT

namespace
{
constexpr size_t kN = 720;
constexpr double kStep = 0.1 / (kN - 1);
const Pose2 kMount{-0.017, 0.0, M_PI};

// 사방 1 m 벽 안에서 로봇이 w로 돌고 v로 나아가며 찍은 스캔(번호가 큰 빔이 먼저)
Pose2 robot(double t, double v, double w) {return {v * t, 0.0, w * t};}

double wall(const Pose2 & lidar, double a)
{
  const double c = std::cos(lidar.yaw + a), s = std::sin(lidar.yaw + a);
  const double x = c > 0 ? (1 - lidar.x) / c : c < 0 ? (-1 - lidar.x) / c : 1e9;
  const double y = s > 0 ? (1 - lidar.y) / s : s < 0 ? (-1 - lidar.y) / s : 1e9;
  return std::min(x, y);
}

Scan shot(double v, double w, bool smeared)
{
  Scan s{-M_PI, 2 * M_PI / (kN - 1), 0.05, {}, {}};
  for (size_t i = 0; i < kN; ++i) {
    const double t = smeared ? kStep * static_cast<double>(kN - 1 - i) : 0.0;
    s.ranges.push_back(static_cast<float>(
        wall(compose(robot(t, v, w), kMount), s.angle_min + s.angle_increment * static_cast<double>(i))));
    s.intensities.push_back(static_cast<float>(i));
  }
  return s;
}

PoseHistory wheels(double v, double w)
{
  PoseHistory h;
  for (int k = -2; k < 6; ++k) {h.add(k * 33'000'000LL, robot(0.033 * k, v, w));}
  return h;
}
}  // namespace

TEST(Deskew, TurningScanMatchesOneTakenAtOnce)
{
  for (const double w : {1.0, -1.0, 0.0}) {
    const auto out = deskew(shot(0.1, w, true), 0, kStep, kMount, wheels(0.1, w));
    const auto raw = shot(0.1, w, true), want = shot(0.1, w, false);
    double bad = 0, bad_raw = 0;
    size_t seen = 0;
    for (size_t i = 0; i < kN; ++i) {
      bad_raw = std::max(bad_raw, std::abs(double(raw.ranges[i]) - want.ranges[i]));
      if (!std::isfinite(out.ranges[i])) {continue;}
      ++seen;
      bad = std::max(bad, std::abs(double(out.ranges[i]) - want.ranges[i]));
    }
    EXPECT_LT(bad, 0.01) << w;
    EXPECT_GT(seen, kN * 95 / 100) << w;
    if (w != 0.0) {EXPECT_GT(bad_raw, 0.05) << w;}
  }
}

TEST(Deskew, StandingStillChangesNothing)
{
  auto in = shot(0, 0, true);
  in.ranges[10] = INFINITY;
  in.ranges[11] = NAN;
  in.ranges[12] = 0.0f;
  const auto out = deskew(in, 0, kStep, kMount, wheels(0, 0));
  // 첫 칸과 끝 칸은 같은 방향(-π, π)이라 한 칸으로 모인다
  for (size_t i = 1; i + 1 < kN; ++i) {
    if (i >= 10 && i <= 12) {
      EXPECT_TRUE(std::isinf(out.ranges[i]));
    } else {
      EXPECT_NEAR(out.ranges[i], in.ranges[i], 1e-5);
      EXPECT_EQ(out.intensities[i], in.intensities[i]);
    }
  }
}

TEST(Deskew, HighBeamsAreTakenFirst)
{
  EXPECT_EQ(beamOffset(kN - 1, kN, kStep), 0);
  EXPECT_EQ(beamOffset(0, kN, kStep), 100'000'000);
  EXPECT_EQ(beamOffset(0, kN, 10 * kStep), 150'000'000);  // 시각이 이상한 스캔
  EXPECT_EQ(beamOffset(0, kN, -kStep), 0);  // 찍는 동안 시계가 뒤로 갔다
}

TEST(PoseHistory, InterpolatesAcrossThePiBorder)
{
  PoseHistory h;
  EXPECT_FALSE(h.covers(0, 0));
  h.add(0, {0, 0, M_PI - 0.1});
  h.add(100, {1, 0, -M_PI + 0.1});
  EXPECT_TRUE(h.covers(0, 100));
  EXPECT_FALSE(h.covers(-1, 100));
  EXPECT_FALSE(h.covers(0, 101));
  EXPECT_NEAR(std::abs(wrap(h.at(50).yaw)), M_PI, 1e-9);
  EXPECT_NEAR(h.at(50).x, 0.5, 1e-9);
}

TEST(PoseHistory, ClockJumpBackStartsOver)
{
  PoseHistory h;
  h.add(10'000'000'000, {});
  h.add(9'999'000'000, {});  // 조금 늦게 온 것은 버린다
  EXPECT_TRUE(h.reaches(10'000'000'000));
  h.add(1'000'000'000, {});
  EXPECT_FALSE(h.reaches(2'000'000'000));
}
