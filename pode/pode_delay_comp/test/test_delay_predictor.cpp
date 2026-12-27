// DelayPredictor 시험. 기대값은 지연 예측의 닫힌 식으로 손 계산
#include <gtest/gtest.h>

#include <cmath>

#include "pode_delay_comp/delay_predictor.hpp"

using pode_delay_comp::Cmd;
using pode_delay_comp::DelayPredictor;
using pode_delay_comp::Prediction;
using pode_delay_comp::State;

namespace
{

constexpr double kNow = 10.0;

DelayPredictor make(double d, double tau, bool use_age = true)
{
  DelayPredictor::Params p;
  p.delay_s = d;
  p.tau_s = tau;
  p.use_stamp_age = use_age;
  return DelayPredictor(p);
}

State state(double x, double y, double yaw, double v, double w)
{
  State s;
  s.x = x;
  s.y = y;
  s.yaw = yaw;
  s.v = v;
  s.w = w;
  return s;
}

// 일정 속도 원호의 닫힌 해
State arc(const State & s, double h)
{
  State o = s;
  o.yaw = s.yaw + s.w * h;
  o.x = s.x + s.v / s.w * (std::sin(o.yaw) - std::sin(s.yaw));
  o.y = s.y - s.v / s.w * (std::cos(o.yaw) - std::cos(s.yaw));
  return o;
}

}  // namespace

// 1: d = 0, 나이 0이면 비트까지 그대로
TEST(Predictor, ZeroHorizonIsIdentity)
{
  auto p = make(0.0, 0.065);
  p.add(kNow - 0.1, 0.1, 0.5);
  const State s0 = state(1.234567, -2.5, 0.7, 0.0812, -0.33);
  const Prediction r = p.predictAt(s0, kNow, kNow);
  EXPECT_EQ(r.t0, r.t1);
  EXPECT_EQ(r.state.x, s0.x);
  EXPECT_EQ(r.state.y, s0.y);
  EXPECT_EQ(r.state.yaw, s0.yaw);
  EXPECT_EQ(r.state.v, s0.v);
  EXPECT_EQ(r.state.w, s0.w);
  EXPECT_FALSE(r.unknown);
}

// 3: 일정 명령 한 조각(v0 0, 명령 0.1, d 0.05, τ 0.05)
TEST(Predictor, ConstantCommandOneSegment)
{
  auto p = make(0.05, 0.05);
  p.add(kNow - 0.06, 0.1, 0.0);
  const Prediction r = p.predictAt(state(0, 0, 0, 0, 0), kNow, kNow);
  EXPECT_NEAR(r.t1 - r.t0, 0.05, 1e-12);
  EXPECT_NEAR(r.state.v, 0.063212056, 1e-9);  // 0.1·(1 − e⁻¹)
  // 0.1·0.05 − 0.1·0.05·(1 − e⁻¹), 5 ms 가운데 값 합의 오차 ≤ 2.1e-6
  EXPECT_NEAR(r.state.x, 0.0018393972, 3e-6);
  EXPECT_DOUBLE_EQ(r.state.y, 0.0);
  EXPECT_DOUBLE_EQ(r.state.yaw, 0.0);
  EXPECT_FALSE(r.unknown);
}

// 4: 회전 한 조각(w0 0.8, 명령 0, d 0.055, τ 0.065)
TEST(Predictor, RotationOneSegment)
{
  auto p = make(0.055, 0.065);
  p.add(kNow - 0.06, 0.0, 0.0);
  const Prediction r = p.predictAt(state(0, 0, 0, 0, 0.8), kNow, kNow);
  EXPECT_NEAR(r.state.w, 0.3432496008, 1e-9);    // 0.8·e^(−0.055/0.065)
  EXPECT_NEAR(r.state.yaw, 0.0296887760, 1e-9);  // 0.8·0.065·(1 − e^(−0.055/0.065))
  EXPECT_DOUBLE_EQ(r.state.x, 0.0);
}

// 5: 구간 안에서 명령이 바뀐다(0.035 s 명령 A, 0.02 s 명령 B)
TEST(Predictor, TwoSegments)
{
  auto p = make(0.055, 0.065);
  p.add(kNow - 0.15, 0.1, 0.5);   // A: 9.905부터
  p.add(kNow - 0.02, 0.0, -0.3);  // B: 10.035부터
  const Prediction r = p.predictAt(state(0, 0, 0.3, 0.05, 0.2), kNow, kNow);
  EXPECT_NEAR(r.state.v, 0.0520610480, 1e-9);
  EXPECT_NEAR(r.state.w, 0.1593945842, 1e-9);
  EXPECT_NEAR(r.state.yaw, 0.3141393520, 1e-9);
  EXPECT_NEAR(r.state.x, 0.0032083744, 1e-6);
  EXPECT_NEAR(r.state.y, 0.0010179896, 1e-6);
  EXPECT_FALSE(r.unknown);
}

// 6: 일정 속도 호는 원호 닫힌 해와 1e-6 안
TEST(Predictor, ArcMatchesClosedForm)
{
  auto p = make(0.055, 0.065);
  p.add(kNow - 0.1, 0.1, 0.6);
  const State s0 = state(1.0, 2.0, 0.4, 0.1, 0.6);
  const Prediction r = p.predictAt(s0, kNow, kNow);
  const State want = arc(s0, 0.055);
  EXPECT_NEAR(r.state.x, want.x, 1e-6);
  EXPECT_NEAR(r.state.y, want.y, 1e-6);
  EXPECT_NEAR(r.state.yaw, want.yaw, 1e-12);
  EXPECT_NEAR(r.state.v, 0.1, 1e-12);
  EXPECT_NEAR(r.state.w, 0.6, 1e-12);
}

// 7: τ = 0이면 속도가 곧 명령
TEST(Predictor, ZeroTauIsPureDelay)
{
  auto p = make(0.055, 0.0);
  p.add(kNow - 0.1, 0.1, 0.5);
  const Prediction r = p.predictAt(state(0, 0, 0.2, 0.0, 0.0), kNow, kNow);
  EXPECT_DOUBLE_EQ(r.state.v, 0.1);
  EXPECT_DOUBLE_EQ(r.state.w, 0.5);
  EXPECT_NEAR(r.state.yaw, 0.2 + 0.5 * 0.055, 1e-12);
  const State want = arc(state(0, 0, 0.2, 0.1, 0.5), 0.055);
  EXPECT_NEAR(r.state.x, want.x, 1e-6);
  EXPECT_NEAR(r.state.y, want.y, 1e-6);
}

// 8: 기록이 비면 속도 유지, 자세는 일정 속도로 d만큼
TEST(Predictor, EmptyHistoryKeepsVelocity)
{
  auto p = make(0.055, 0.065);
  const State s0 = state(1.0, 2.0, 0.4, 0.1, 0.6);
  const Prediction r = p.predictAt(s0, kNow, kNow);
  const State want = arc(s0, 0.055);
  EXPECT_TRUE(r.unknown);
  EXPECT_DOUBLE_EQ(r.state.v, 0.1);
  EXPECT_DOUBLE_EQ(r.state.w, 0.6);
  EXPECT_NEAR(r.state.yaw, want.yaw, 1e-12);
  EXPECT_NEAR(r.state.x, want.x, 1e-6);
  EXPECT_NEAR(r.state.y, want.y, 1e-6);
}

// 9-1: 마지막 명령이 구간 처음부터 낡았다
TEST(Predictor, StaleFromStart)
{
  auto p = make(0.055, 0.065);
  p.add(kNow - 0.3, 0.0, 0.0);  // 9.955에 낡음
  const State s0 = state(0, 0, 0, 0.05, 0.3);
  const Prediction r = p.predictAt(s0, kNow, kNow);
  const State want = arc(s0, 0.055);
  EXPECT_TRUE(r.unknown);
  EXPECT_DOUBLE_EQ(r.state.v, 0.05);
  EXPECT_DOUBLE_EQ(r.state.w, 0.3);
  EXPECT_NEAR(r.state.yaw, want.yaw, 1e-12);
  EXPECT_NEAR(r.state.x, want.x, 1e-6);
  EXPECT_NEAR(r.state.y, want.y, 1e-6);
}

// 9-2: 구간 중간(10.02)에 낡는다: 앞 0.02 s는 명령, 뒤 0.035 s는 속도 유지
TEST(Predictor, StaleMidway)
{
  auto p = make(0.055, 0.065);
  p.add(kNow - 0.235, 0.1, 0.4);  // 9.82부터 먹히고 10.02에 낡음
  const Prediction r = p.predictAt(state(0, 0, 0, 0, 0), kNow, kNow);
  EXPECT_TRUE(r.unknown);
  EXPECT_NEAR(r.state.v, 0.0264858519, 1e-9);    // 0.1·(1 − e^(−0.02/0.065))
  EXPECT_NEAR(r.state.w, 0.1059434078, 1e-9);    // 0.4·(1 − e^(−0.02/0.065))
  EXPECT_NEAR(r.state.yaw, 0.0048216978, 1e-9);  // 앞 조각 θ + w·0.035
  EXPECT_NEAR(r.state.x, 0.0012054198, 1e-6);
  EXPECT_NEAR(r.state.y, 0.0000029061, 1e-7);
}

// 10: 나이 켬 · 끔, 상한 자르기, 머리 시각 0 · 미래는 나이 0
TEST(Predictor, StampAge)
{
  const State s0;
  auto on = make(0.055, 0.065, true);
  auto off = make(0.055, 0.065, false);
  Prediction r = on.predictAt(s0, kNow, kNow - 0.03);
  EXPECT_DOUBLE_EQ(r.t0, kNow - 0.03);
  EXPECT_DOUBLE_EQ(r.t1, kNow + 0.055);
  EXPECT_NEAR(r.t1 - r.t0, 0.085, 1e-12);
  EXPECT_FALSE(r.stamp_bad);
  r = off.predictAt(s0, kNow, kNow - 0.03);
  EXPECT_DOUBLE_EQ(r.t0, kNow);
  EXPECT_NEAR(r.t1 - r.t0, 0.055, 1e-12);
  EXPECT_FALSE(r.stamp_bad);
  r = on.predictAt(s0, kNow, kNow - 0.2);  // 상한 0.1: 구간 d + 0.1
  EXPECT_NEAR(r.t1 - r.t0, 0.155, 1e-12);
  EXPECT_FALSE(r.stamp_bad);
  r = on.predictAt(s0, kNow, 0.0);  // 머리 시각 0: 상한이 아니라 나이 0
  EXPECT_DOUBLE_EQ(r.t0, kNow);
  EXPECT_NEAR(r.t1 - r.t0, 0.055, 1e-12);
  EXPECT_TRUE(r.stamp_bad);
  r = on.predictAt(s0, kNow, kNow + 0.02);  // 미래: 나이 0
  EXPECT_DOUBLE_EQ(r.t0, kNow);
  EXPECT_NEAR(r.t1 - r.t0, 0.055, 1e-12);
  EXPECT_TRUE(r.stamp_bad);
  r = off.predictAt(s0, kNow, 0.0);  // 나이를 안 쓰면 세지 않는다
  EXPECT_FALSE(r.stamp_bad);
}

// 11: 보관 길이를 넘은 기록은 지워지고 조회는 남은 것만
TEST(Predictor, HistoryPrune)
{
  auto p = make(0.055, 0.065);
  p.add(9.5, 0.2, 0.0);
  p.add(8.0, 0.1, 0.0);  // 늦게 와도 시각 순서로
  p.add(9.9, 0.3, 0.0);
  Cmd c;
  ASSERT_TRUE(p.commandAt(8.1 + 0.055, c));
  EXPECT_DOUBLE_EQ(c.v, 0.1);
  p.prune(kNow);  // 9.0보다 오래된 것
  EXPECT_EQ(p.size(), 2u);
  EXPECT_FALSE(p.commandAt(8.1 + 0.055, c));
  EXPECT_FALSE(p.commandAt(9.4 + 0.055, c));
  ASSERT_TRUE(p.commandAt(9.6 + 0.055, c));
  EXPECT_DOUBLE_EQ(c.v, 0.2);
  EXPECT_DOUBLE_EQ(c.t, 9.5);
  // 9.75 기준 가장 늦은 기록 9.5는 0.25 s 묵어 hold 0.2를 넘는다
  EXPECT_FALSE(p.commandAt(9.75 + 0.055, c));
  ASSERT_TRUE(p.commandAt(9.9 + 0.055, c));
  EXPECT_DOUBLE_EQ(c.v, 0.3);
}

// 정착: 가장 늦게 받은 기록
TEST(DelayPredictor, LastCommand)
{
  DelayPredictor p = make(0.055, 0.065);
  Cmd c;
  EXPECT_FALSE(p.last(c));
  p.add(9.5, 0.2, 0.1);
  p.add(9.9, 0.0, 0.8);
  p.add(9.7, 0.3, 0.0);  // 늦게 들어와도 시각 순서로 끼운다
  ASSERT_TRUE(p.last(c));
  EXPECT_DOUBLE_EQ(c.t, 9.9);
  EXPECT_DOUBLE_EQ(c.v, 0.0);
  EXPECT_DOUBLE_EQ(c.w, 0.8);
}
