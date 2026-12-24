# ---- 닿기 전 양보(early_yield): 앞길로 다가오는 상대 로봇 앞에서 낮은 쪽이 서서 기다리는 믹스인 ----
from __future__ import annotations

import math
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass, replace

from pode_fsm.commands import CancelNav
from pode_fsm.geometry import Polyline
from pode_fsm.local_yield import Peer, approaching_peer, yields_to, yields_to_role
from pode_fsm.nav_goal import NavGoal
from pode_fsm.records import Move
from pode_fsm.recovery import Obstacle

KEEP_M = 0.10  # 서 있는 동안은 이만큼 더 멀리까지 앞길로 본다(경계에서 섰다 갔다 하지 않게)


# ---- 서서 기다리는 중 ----
@dataclass
class PeerHold:
    peer: str
    since: float
    line: Polyline  # 선 때 달리던 길. 비었는지도 같은 길 · 같은 폭으로 본다
    line_s: float  # 그 길에서 선 자리
    seen_at: float  # 상대가 마지막으로 앞길에 있던 때


class PeerMoves:
    def _peer_init(self) -> None:
        self._peer_hold: PeerHold | None = None
        self._peer_track: dict[str, deque] = {}
        self._peer_spent: set[str] = set()  # 상한까지 기다린 상대: 앞길에서 한 번 벗어날 때까지 다시 서지 않는다
        self._peer_logs: list[str] = []
        # 한 번이라도 task_type이 CLEAN이던 로봇. 관제는 지도 밖 · OUT_OF_SERVICE인 청소 로봇의
        # task_type을 비우므로(manager_views), 그동안에도 청소 로봇으로 본다(역할은 판 중에 안 바뀐다)
        self._cleaners: set[str] = set()

    # ---- 노드가 넣는 상대 자리: 다가옴을 재려고 early_yield_window_s 동안 남긴다 ----
    def _track_peers(self, now: float, peers: Sequence[Peer]) -> None:
        if not self.p.early_yield:
            return
        seen = set()
        for p in peers:
            if p.cleaner:
                self._cleaners.add(p.name)
            if p.name == self.robot_id:
                continue
            seen.add(p.name)
            track = self._peer_track.setdefault(p.name, deque())
            track.append((now, p.x, p.y))
            while len(track) > 1 and now - track[1][0] >= self.p.early_yield_window_s:
                track.popleft()
        for name in list(self._peer_track):
            if name not in seen:
                del self._peer_track[name]

    def take_peer_logs(self) -> list[str]:
        out, self._peer_logs = self._peer_logs, []
        return out

    # ---- 역할 · 우선순위: 내 줄이 없으면 마지막 goal의 우선순위. 청소 로봇은 한 번 보면 계속 ----
    def _known(self, peer: Peer) -> Peer:
        return replace(peer, cleaner=True) if peer.name in self._cleaners else peer

    def _my_role(self) -> tuple[int, bool]:
        mine = next((p for p in self._peers if p.name == self.robot_id), None)
        cleaner = self.robot_id in self._cleaners or (mine is not None and mine.cleaner)
        return (self._priority if mine is None else mine.priority), cleaner

    def _peer_yields(self, peer: Peer) -> bool:
        """정체 양보(_backs_up)의 물러날지 판정. early_yield가 켜져 있으면 역할부터 본다."""
        priority, cleaner = self._my_role()
        if self.p.early_yield:
            return yields_to_role(self.robot_id, priority, cleaner, self._known(peer))
        return yields_to(self.robot_id, priority, peer)

    # ---- 지금 달리는 길: 고정 경로는 그 경로, Nav2 목표는 Nav2 길. 길을 모르면 판단하지 않는다 ----
    def _peer_line(self, g, pose) -> tuple[Polyline, float] | None:
        if isinstance(g, Move):
            return g.route, g.s
        line = self._nav_path
        if line is None or math.dist(line.points[-1], g.target[:2]) > self.p.arrival_tolerance_m:
            return None
        s, off = line.project(pose[:2])
        if off > self.p.connect_tolerance_m:
            return None
        return line, s

    def _peer_can_start(self, g) -> bool:
        if (self._recovery is not None or self._blocked or self._hold is not None
                or self._handing_over(g)):
            return False  # 이미 지금 흐름이 막힘을 풀거나 사람 앞에 서 있다
        if isinstance(g, Move):
            return g.nav_running and g.waiting_since is None
        return isinstance(g, NavGoal) and g.seq != 0 and not g.blocked

    def _peers_fresh(self, now: float) -> bool:
        return now - self._peers_at <= self.p.peers_timeout_s

    def _on_line(self, line: Polyline, here_s: float, peer: Peer, reach_m: float) -> bool:
        s, off = line.project((peer.x, peer.y), s_min=here_s)
        along = s - here_s
        return 1e-3 < along <= reach_m and off <= self.p.early_yield_corridor_m

    # ---- tick: 서기, 기다리기, 다시 가기 ----
    def _watch_peer(self, now: float, g, pose, obstacle: Obstacle) -> list:
        if not self.p.early_yield or pose is None:
            return []
        if self._peer_hold is not None:
            return self._peer_wait(self._peer_hold, now, g, pose, obstacle)
        if not self._peers_fresh(now) or not self._peer_can_start(g):
            return []
        live = self._peer_line(g, pose)
        if live is None:
            return []
        line, here_s = live
        others = [self._known(p) for p in self._peers if p.name != self.robot_id]
        self._peer_spent &= {p.name for p in others
                             if self._on_line(line, here_s, p, self.p.early_yield_ahead_m)}
        # 다가옴은 꼭 early_yield_window_s 넘게 쌓인 자리로만 잰다(처음 보인 상대는 그만큼 기다림)
        full = now - self.p.early_yield_window_s + 1e-6
        earlier = {name: (track[0][1], track[0][2]) for name, track in self._peer_track.items()
                   if name not in self._peer_spent and track[0][0] <= full}
        priority, cleaner = self._my_role()
        peer = approaching_peer(line, here_s, (float(pose[0]), float(pose[1])), self.robot_id,
                                priority, cleaner, others, earlier,
                                self.p.early_yield_corridor_m, self.p.early_yield_ahead_m,
                                self.p.early_yield_close_m)
        if peer is None:
            return []
        return self._peer_stop(now, g, line, here_s, peer, pose)

    def _peer_stop(self, now: float, g, line: Polyline, here_s: float, peer: Peer,
                   pose) -> list:
        self._peer_hold = PeerHold(peer.name, now, line, here_s, now)
        gap = math.dist((peer.x, peer.y), pose[:2])
        self._peer_logs.append(f"PEER_STOP peer={peer.name} gap={gap:.2f}")
        if isinstance(g, NavGoal):
            return self._goals.pause(g)
        # 주행만 멈춘다: 늦게 오는 취소 결과는 seq가 달라 흘려보낸다
        self._nav_running = g.nav_running = False
        self._seq += 1
        g.seq = self._seq
        return [CancelNav()]

    def _peer_wait(self, h: PeerHold, now: float, g, pose, obstacle: Obstacle) -> list:
        why = self._peer_over(h, now, pose)
        if not why:
            return []
        self._peer_hold, self._stopped_since = None, None
        if why == "limit":
            self._peer_spent.add(h.peer)
        self._peer_logs.append(f"PEER_GO why={why} peer={h.peer} after={now - h.since:.1f}s")
        seen = self._person_ahead(now, g, pose)
        if seen is not None:  # 길 위에 사람이 있다: 다시 보내지 않고 사람 앞 기다리기가 잇는다
            return self._person_stop(now, g, *seen)
        if isinstance(g, NavGoal):
            return self._goals.send(g, now, pose)
        if obstacle(self._ahead(g, pose)):
            g.waiting_since = now  # 라이다에는 아직 있다: 지금 흐름이 기다리고 비킨다
            return []
        return self._send_rest(g, now, pose)

    # ---- 그만 기다릴 까닭: 끊김, 비킴, 한도. 없으면 빈 글 ----
    def _peer_over(self, h: PeerHold, now: float, pose) -> str:
        if not self._peers_fresh(now):
            return "lost"
        peer = next((p for p in self._peers if p.name == h.peer), None)
        here_s, _ = h.line.project(pose[:2], s_min=h.line_s - self.p.track_back_m,
                                   s_max=h.line_s + KEEP_M)
        if peer is not None and self._on_line(h.line, here_s, peer,
                                              self.p.early_yield_ahead_m + KEEP_M):
            h.seen_at = now
        elif now - h.seen_at >= self.p.early_yield_clear_s:
            return "clear"
        if now - h.since >= self.p.early_yield_wait_s:
            return "limit"
        return ""
