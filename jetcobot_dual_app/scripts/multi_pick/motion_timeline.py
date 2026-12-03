#!/usr/bin/env python3
"""Record when each arm really moves (2026-12-03, concurrency analysis; read-only).

Subscribes /left/real_joint_states and /right/real_joint_states (measured, ~2 Hz).
Between two samples of one arm, the arm counts as moving when any joint changed by
more than --move-deg. Prints START/STOP per arm live, keeps every sample, and on
Ctrl+C writes a summary: time both arms moved together, only one moved, none moved.
Sends nothing to the robot.

  source ~/iponic_net/phody_net.sh dev && source ~/pinky_ws/install/setup.bash &&
  python3 ~/pinky_ws/src/jetcobot_dual/jetcobot_dual_app/scripts/multi_pick/motion_timeline.py
"""
import argparse
import json
import math
import time
from datetime import datetime
from pathlib import Path

import rclpy
from rclpy.qos import qos_profile_sensor_data
from sensor_msgs.msg import JointState

SIDES = ('left', 'right')
NAMES = [f'{i}_Joint' for i in range(1, 7)]
OUT_DIR = Path(__file__).resolve().parents[1] / 'sam_yaw_output' / 'motion_timeline'


def clock(t):
    return datetime.fromtimestamp(t).strftime('%H:%M:%S.%f')[:-4]


class Recorder:
    def __init__(self, node, move_deg, folder):
        self.move_deg = move_deg
        self.last = {side: None for side in SIDES}      # (t, positions)
        self.moving = {side: False for side in SIDES}
        self.intervals = {side: [] for side in SIDES}   # [t0, t1] while moving
        self.samples = (folder / 'samples.jsonl').open('a')
        self.events = (folder / 'events.csv').open('a')
        self.events.write('unix_time,clock,arm,event,max_joint_change_deg\n')
        for side in SIDES:
            node.create_subscription(JointState, f'/{side}/real_joint_states',
                                     lambda msg, s=side: self.receive(s, msg),
                                     qos_profile_sensor_data)

    def receive(self, side, msg):
        values = dict(zip(msg.name, msg.position))
        if not all(n in values and math.isfinite(values[n]) for n in NAMES):
            return
        stamp = msg.header.stamp.sec + msg.header.stamp.nanosec / 1e9
        t = stamp if stamp > 0 else time.time()
        q = [values[n] for n in NAMES]
        self.samples.write(json.dumps({'t': t, 'arm': side, 'q_deg': [round(math.degrees(v), 2) for v in q]}) + '\n')
        previous = self.last[side]
        self.last[side] = (t, q)
        if previous is None or t <= previous[0]:
            return
        change = max(abs(math.degrees(a - b)) for a, b in zip(q, previous[1]))
        moving = change > self.move_deg
        if moving:
            self.intervals[side].append([previous[0], t])
        if moving != self.moving[side]:
            self.moving[side] = moving
            event = 'START' if moving else 'STOP'
            when = previous[0] if moving else t
            print(f'{clock(when)}  {side.upper():5s} {event}  (max joint change {change:.1f} deg)', flush=True)
            self.events.write(f'{when:.3f},{clock(when)},{side},{event},{change:.2f}\n')
        self.samples.flush()
        self.events.flush()

    def summary(self, folder):
        """Sweep both arms' moving intervals: together / left only / right only / none."""
        merged = {}
        for side in SIDES:
            out = []
            for a, b in sorted(self.intervals[side]):
                if out and a <= out[-1][1]:
                    out[-1][1] = max(out[-1][1], b)
                else:
                    out.append([a, b])
            merged[side] = out
        starts = [i[0] for s in SIDES for i in merged[s]]
        ends = [i[1] for s in SIDES for i in merged[s]]
        if not starts:
            return 'No movement recorded.'
        t0, t1 = min(starts), max(ends)
        cuts = sorted({t0, t1, *starts, *ends})
        total = {'both': 0.0, 'left_only': 0.0, 'right_only': 0.0, 'none': 0.0}
        for a, b in zip(cuts, cuts[1:]):
            mid = (a + b) / 2
            on = {s: any(x <= mid < y for x, y in merged[s]) for s in SIDES}
            key = ('both' if on['left'] and on['right'] else 'left_only' if on['left']
                   else 'right_only' if on['right'] else 'none')
            total[key] += b - a
        span = t1 - t0
        lines = [f'Window {clock(t0)} - {clock(t1)} ({span:.1f} s), move threshold {self.move_deg:g} deg',
                 *(f'  {k:10s} {v:6.1f} s  {100*v/span:5.1f} %' for k, v in total.items()),
                 f'  left moving {sum(b-a for a, b in merged["left"]):.1f} s in {len(merged["left"])} pieces, '
                 f'right moving {sum(b-a for a, b in merged["right"]):.1f} s in {len(merged["right"])} pieces']
        (folder / 'summary.json').write_text(json.dumps(
            {'window': [t0, t1], 'seconds': total, 'moving_intervals': merged,
             'move_deg': self.move_deg}, indent=2))
        return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--move-deg', type=float, default=0.5,
                        help='joint change between two samples that counts as moving (default 0.5)')
    args = parser.parse_args()
    folder = OUT_DIR / datetime.now().strftime('%Y%m%d_%H%M%S')
    folder.mkdir(parents=True, exist_ok=True)
    rclpy.init()
    node = rclpy.create_node('motion_timeline_recorder')
    recorder = Recorder(node, args.move_deg, folder)
    print(f'MOTION TIMELINE: recording to {folder} (Ctrl+C to stop and summarize)', flush=True)
    try:
        rclpy.spin(node)
    except KeyboardInterrupt:
        pass
    finally:
        text = recorder.summary(folder)
        print('\n' + text, flush=True)
        (folder / 'summary.txt').write_text(text + '\n')
        node.destroy_node()
        if rclpy.ok():
            rclpy.shutdown()


if __name__ == '__main__':
    main()
