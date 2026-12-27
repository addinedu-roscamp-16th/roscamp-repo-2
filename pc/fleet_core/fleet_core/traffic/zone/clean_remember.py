# ---- 막힌 물체 구간 기억(clean_avoid_remember): 바퀴 끝 다시 시도도 물체에 막힌 구간은 다음 바퀴부터 줄에서 잘라 낸다 ----
# 기억은 CleanJob에 둔다: 관제를 다시 띄우거나 reinstate하면 바퀴 수와 함께 잊는다.
from __future__ import annotations

import math
from dataclasses import dataclass

from fleet_core.fleet_map.geometry import point_segment_distance

SAME_M = 1e-3  # 같은 점 · 같은 줄로 보는 거리


# ---- 기억한 구간 하나: 계획 줄 시작부터의 길이 [s0, s1], 막은 치명 칸들 ----
@dataclass(frozen=True)
class Kept:
    s0: float
    s1: float
    hits: tuple


def _line_box(line, reach: float) -> tuple:
    """줄을 감싼 상자를 reach만큼 넓힌 것. 이 상자 밖 칸은 줄에서도 reach 넘게 떨어진다(거리를 셈하지 않고 건너뛴다).
    여유는 좌표 크기와 reach(받을 칸 좌표가 그만큼 커질 수 있다)에 비례해 point_segment_distance의 부동소수점 오차보다 넓다."""
    (ax, ay), (bx, by) = line[0][:2], line[1][:2]
    pad = reach + 1e-9 * (1.0 + max(abs(ax), abs(ay), abs(bx), abs(by), abs(reach)))
    return (min(ax, bx) - pad, min(ay, by) - pad, max(ax, bx) + pad, max(ay, by) + pad)


class CleanRemember:
    def _kept_place(self, seg) -> tuple | None:
        """seg가 놓인 (계획 줄 번호, 그 줄 시작에서 seg 시작 · 끝까지 길이). 계획 줄 위가 아니면 None."""
        for k, line in enumerate(self._clean_plan.lines):
            a, u, span = self._axis(line)
            if any(abs((q[0] - a[0]) * u[1] - (q[1] - a[1]) * u[0]) > SAME_M for q in seg):
                continue
            lo, hi = (self._along(a, u, q) for q in seg)
            if -SAME_M <= lo <= hi <= span + SAME_M:
                return k, lo, hi
        return None

    # ---- 앞서 본 물체 칸: 돌아오는 길의 비용 지도에는 물체의 한쪽 면만 있을 수 있어 본 칸을 계획 줄마다 모아 둔다 ----
    def _seen_note(self, m, job, seg, lmap) -> None:
        found = self._kept_place(seg) if self.params.clean_avoid_remember and lmap is not None else None
        if found is None:
            return
        line = self._clean_plan.lines[found[0]]
        reach = self.params.footprint_radius_m + self.params.clean_avoid_margin_m + lmap.res
        robots, cells = self._avoid_robots(m), job.avoid_seen.setdefault(found[0], set())
        box = _line_box(line, reach)
        cells.update((c, lmap.res / 2) for c in map(lmap.centre, lmap.cells)
                     if box[0] <= c[0] <= box[2] and box[1] <= c[1] <= box[3]
                     and point_segment_distance(c, *line) <= reach and self._avoid_new(lmap, c)
                     and (c in lmap.objects or not any(math.dist(c, q) <= r for q, r in robots)))

    def _seen_near(self, job, line: int, q) -> bool:
        """계획 줄 line에서 앞서 본 물체 칸이 q의 몸 + 여유 안에 있는가."""
        reach = self.params.footprint_radius_m + self.params.clean_avoid_margin_m
        return any(math.dist(c, q) <= reach + half for c, half in job.avoid_seen.get(line, ()))

    def _kept_clear(self, m, job, line: int, s: float, step: float) -> float:
        """구간 끝 s에서 step 쪽으로 물러나며 처음 만나는 빈자리(1바퀴 돌아가기의 규칙 + 앞서 본 칸). 줄을 벗어나면 줄 끝.
        다른 로봇의 칸은 보지 않는다: 그 자리까지 갈 때 goal이 따로 본다."""
        plan, p, lmap = self._clean_plan, self.params, self._avoid_map(m)
        whole, reach = plan.lines[line], p.footprint_radius_m + p.clean_avoid_margin_m
        span = math.dist(*whole)
        if lmap is None:
            s += math.copysign(reach, step)
        while 0.0 < s < span:
            q = self._avoid_point(whole, s)
            if not self._seen_near(job, line, q) and (lmap is None or (
                    self._avoid_stands(lmap, q) and self._avoid_lethal(m, lmap, q, reach) is None)):
                break
            s += step
        return min(max(s, 0.0), span)

    def _kept_back(self, job, seg) -> float:
        """비용 지도 없이 seg로 갈 때 seg 시작에서 더 물러날 길이: 바로 앞 기억한 구간 끝에서 몸 + 여유 밖."""
        line, lo, _ = self._kept_place(seg)
        reach = self.params.footprint_radius_m + self.params.clean_avoid_margin_m
        return max([0.0, *(g.s1 + reach - lo for g in job.avoid_kept.get(line, ()) if g.s1 <= lo + SAME_M)])

    def _kept_split(self, m, job, seg) -> tuple[list, list]:
        """seg를 기억한 구간으로 자른다: (남는 부분들, 뺀 부분들). 부분은 (시작점, 끝점).
        자르는 자리는 구간 끝이 아니라 거기서 물러난 빈자리다(_kept_clear)."""
        found = self._kept_place(seg) if job.avoid_kept else None
        if found is None:
            return [tuple(seg)], []
        line, lo, hi = found
        whole, res = self._clean_plan.lines[line], self._clean_plan.grid.res
        cuts = []
        for g in job.avoid_kept.get(line, ()):
            s0, s1 = self._kept_clear(m, job, line, g.s0, -res), self._kept_clear(m, job, line, g.s1, res)
            if cuts and s0 <= cuts[-1][1]:
                cuts[-1] = (min(s0, cuts[-1][0]), max(s1, cuts[-1][1]))
            else:
                cuts.append((s0, s1))
        cuts = [(s0, s1) for s0, s1 in cuts if min(s1, hi) - max(s0, lo) > SAME_M]
        if not cuts:
            return [tuple(seg)], []
        parts, at, start = [], lo, seg[0]
        for s0, s1 in cuts:
            if s0 - at >= res:
                parts.append((start, self._avoid_point(whole, s0)))
            at, start = s1, self._avoid_point(whole, s1)
        if hi - at >= res:
            parts.append((start, seg[1]))
        return parts, [(self._avoid_point(whole, max(s0, lo)), self._avoid_point(whole, min(s1, hi)))
                       for s0, s1 in cuts]

    def _kept_hits(self, job, seg) -> tuple:
        """seg가 놓인 계획 줄에서 기억한 구간들을 막은 치명 칸."""
        found = self._kept_place(seg) if job.avoid_kept else None
        return () if found is None else tuple(c for g in job.avoid_kept.get(found[0], ()) for c in g.hits)

    # ---- 기억하기: 바퀴 끝에 다시 보냈는데 치명 칸 hit에 또 막힌 부분 p0 ~ p1. hit이 없으면 물체 때문인지 모르므로 두지 않는다 ----
    def _avoid_keep(self, m, job, p0, p1, hit, why: str) -> None:
        if not self.params.clean_avoid_remember or hit is None:
            return
        found = self._kept_place((p0, p1))
        if found is None:
            return
        self._seen_note(m, job, (p0, p1), self._avoid_map(m))
        line, lo, hi = found
        whole, p, lmap = self._clean_plan.lines[line], self.params, self._avoid_map(m)
        # 구간 양 끝에 섰을 때 몸 + 여유 안에 치명 칸이 있으면 다음 바퀴에 거기서 또 막힌다: 닿지 않는 자리까지 넓힌다
        reach, res, span = p.footprint_radius_m + p.clean_avoid_margin_m, self._clean_plan.grid.res, math.dist(*whole)

        def touches(s):
            q = self._avoid_point(whole, s)
            return (self._seen_near(job, line, q)
                    or (lmap is not None and self._avoid_lethal(m, lmap, q, reach) is not None))

        lo, hi = max(lo, 0.0), min(hi, span)
        while lo > 0.0 and touches(lo):
            lo = max(lo - res, 0.0)
        while hi < span and touches(hi):
            hi = min(hi + res, span)
        if hi - lo <= SAME_M:
            return
        rest, hits = [], (hit,)
        for g in job.avoid_kept.get(line, ()):
            if g.s1 < lo - SAME_M or g.s0 > hi + SAME_M:
                rest.append(g)
                continue
            lo, hi, hits = min(lo, g.s0), max(hi, g.s1), tuple(dict.fromkeys((*g.hits, *hits)))
        job.avoid_kept[line] = sorted([*rest, Kept(lo, hi, hits)], key=lambda g: g.s0)
        job.avoid_cut_due = True
        self._kept_event(m, line, self._avoid_point(whole, lo), self._avoid_point(whole, hi),
                         f"remembers it, no more tries ({why})")

    def _kept_event(self, m, line: int, p0, p1, what: str) -> None:
        self._event("INFO", "CLEAN_AVOID_REMEMBER", f"line {line} ({p0[0]:.3f}, {p0[1]:.3f})-"
                    f"({p1[0]:.3f}, {p1[1]:.3f}), {math.dist(p0, p1):.2f} m: {what}", m.name)

    # ---- 보내기 전에 자르기: 남는 부분이 여럿이면 뒤의 것은 새 줄 번호로 바로 뒤에 잇는다 ----
    def _avoid_cut(self, m, job) -> None:
        if not job.avoid_cut_due:
            return
        job.avoid_cut_due = False
        for lines in (job.queue, job.waiting):
            for k in list(lines):
                parts, gone = self._kept_split(m, job, job.segs[k])
                if not gone:
                    continue
                for p0, p1 in gone:
                    self._kept_event(m, self._kept_place((p0, p1))[0], p0, p1,
                                     f"skips the remembered part in lap {job.lap}")
                names = []
                for i, (p0, p1) in enumerate(parts):
                    n = k if i == 0 else len(job.segs)
                    if i == 0:
                        job.segs[k] = (p0, p1)
                    else:
                        job.segs.append((p0, p1))
                        job.avoid_piece[n] = job.avoid_piece.get(k, k)
                        if k in job.avoid_retry:
                            job.avoid_retry[n] = (job.avoid_retry[k][0], p0, p1)
                    names.append(n)
                at = lines.index(k)
                lines[at:at + 1] = names

    # ---- 다시 시도 줄까지 가는 다리가 실패해 seg를 포기했다: 물체가 걸린 부분만 기억한다 ----
    # 길을 무엇이 닫았는지 모른다(주차한 운반 로봇이 함께 닫았을 수 있다): 물체가 없는 부분은 다음 바퀴에 다시 간다
    def _kept_on(self, m, job, seg) -> None:
        lmap, res = self._avoid_map(m), self._clean_plan.grid.res
        if not self.params.clean_avoid_remember or lmap is None:
            return
        span = math.dist(*seg)
        hits = []
        for i in range(math.ceil(span / res) + 1):
            s = min(i * res, span)
            c = self._avoid_lethal(m, lmap, self._avoid_point(seg, s), self.params.footprint_radius_m)
            if c is not None:
                hits.append((s, c))
        if hits:
            self._avoid_keep(m, job, self._avoid_point(seg, hits[0][0]), self._avoid_point(seg, hits[-1][0]),
                             hits[0][1], "the object is still on it")
