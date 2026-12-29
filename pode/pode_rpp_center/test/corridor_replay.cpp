// 실물 라이다 다시 보기: 한 줄에 "시각 점수 x y x y ..."를 읽어 "시각 각 옆거리 폭"(없으면 "시각 -")을 낸다
#include <cstdio>
#include <iostream>
#include <vector>

#include "pode_rpp_center/corridor.hpp"

int main()
{
  double t;
  std::size_t n;
  while (std::cin >> t >> n) {
    std::vector<pode_rpp_center::Point> p(n);
    for (auto & q : p) {
      std::cin >> q.x >> q.y;
    }
    const auto c = pode_rpp_center::findCenter(p, pode_rpp_center::CorridorParams());
    if (c) {
      std::printf("%.3f %.5f %.5f %.5f %d %d\n", t, c->angle, c->offset, c->width, c->left, c->right);
    } else {
      std::printf("%.3f -\n", t);
    }
  }
  return 0;
}
