// 통로 가운데 선 계산 시험
#include <gtest/gtest.h>

#include <cmath>
#include <random>
#include <vector>

#include "pode_rpp_center/corridor.hpp"

using pode_rpp_center::CorridorParams;
using pode_rpp_center::findCenter;
using pode_rpp_center::Point;

namespace
{
// 폭 w 통로에서 가운데보다 왼쪽으로 off, 방향이 yaw만큼 튼 로봇이 보는 점(로봇 틀)
std::vector<Point> corridor(
  double off, double yaw, double w = 0.196, bool left = true, bool right = true,
  double noise = 0.002)
{
  std::mt19937 rng(7);
  std::normal_distribution<double> n(0.0, noise);
  std::vector<Point> out;
  for (int i = 0; i < 60; ++i) {
    const double s = -0.3 + 0.01 * i;
    for (int k = 0; k < 2; ++k) {
      if ((k == 0 && !left) || (k == 1 && !right)) {
        continue;
      }
      const double wy = (k == 0 ? 0.5 * w : -0.5 * w) - off + n(rng);
      out.push_back({std::cos(yaw) * s + std::sin(yaw) * wy, -std::sin(yaw) * s + std::cos(yaw) * wy});
    }
  }
  return out;
}
}  // namespace

TEST(Corridor, FindsOffsetAndAngle)
{
  for (const double off : {-0.035, -0.01, 0.0, 0.02, 0.035}) {
    for (const double deg : {-15.0, -5.0, 0.0, 4.0, 12.0}) {
      const double yaw = deg * M_PI / 180.0;
      const auto c = findCenter(corridor(off, yaw), CorridorParams());
      ASSERT_TRUE(c) << off << " " << deg;
      EXPECT_NEAR(c->angle, -yaw, 0.012) << off << " " << deg;
      EXPECT_NEAR(c->offset, -off, 0.003) << off << " " << deg;
      EXPECT_NEAR(c->width, 0.196, 0.004);
    }
  }
}

TEST(Corridor, IgnoresTrayPosts)
{
  auto p = corridor(0.01, 0.0);
  for (int i = 0; i < 15; ++i) {
    p.push_back({-0.067, 0.031});
    p.push_back({-0.065, -0.037});
  }
  const auto c = findCenter(p, CorridorParams());
  ASSERT_TRUE(c);
  EXPECT_NEAR(c->offset, -0.01, 0.002);
}

TEST(Corridor, NeedsBothWalls)
{
  EXPECT_FALSE(findCenter(corridor(0.0, 0.0, 0.196, true, false), CorridorParams()));
  EXPECT_FALSE(findCenter(corridor(0.0, 0.0, 0.196, false, true), CorridorParams()));
  EXPECT_FALSE(findCenter({}, CorridorParams()));
}

TEST(Corridor, RejectsOtherWidths)
{
  EXPECT_FALSE(findCenter(corridor(0.0, 0.0, 0.14), CorridorParams()));
  EXPECT_FALSE(findCenter(corridor(0.0, 0.0, 0.30), CorridorParams()));
}

TEST(Corridor, RejectsShortWall)
{
  std::vector<Point> p;
  for (const auto & q : corridor(0.0, 0.0)) {
    if (q.y > 0.0 || std::abs(q.x) < 0.05) {
      p.push_back(q);  // 오른쪽은 10 cm짜리 물체뿐
    }
  }
  EXPECT_FALSE(findCenter(p, CorridorParams()));
}

TEST(Corridor, RejectsWallsThatDoNotFaceEachOther)
{
  std::vector<Point> p;
  for (const auto & q : corridor(0.0, 0.0)) {
    if ((q.y > 0.0) == (q.x < 0.0)) {
      p.push_back(q);  // 왼쪽은 로봇 뒤, 오른쪽은 로봇 앞
    }
  }
  EXPECT_FALSE(findCenter(p, CorridorParams()));
}

TEST(Corridor, KeepsWallsBesideSmallObject)
{
  auto p = corridor(0.0, 0.0);
  for (int i = 0; i < 10; ++i) {
    p.push_back({0.15, -0.06 + 0.004 * i});  // 앞을 막은 물체
  }
  const auto c = findCenter(p, CorridorParams());
  ASSERT_TRUE(c);
  EXPECT_NEAR(c->offset, 0.0, 0.003);
  EXPECT_NEAR(c->angle, 0.0, 0.012);
}
