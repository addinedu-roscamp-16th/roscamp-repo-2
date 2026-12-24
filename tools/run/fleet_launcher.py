#!/usr/bin/env python3
"""주행 관제 실행 창: 실행 환경을 고르고 주행 관제(비상정지 노드 포함)를 켜고 끈다.

    python3 tools/run/fleet_launcher.py

주행 관제는 tmux 세션 iponic-fleet 안에서 돈다. 창을 닫아도 꺼지지 않고, 로그는
tmux attach -t iponic-fleet 으로 본다. 판단은 fleet_launcher_core, 명령 실행은 fleet_launcher_sys.
설계: docs/superpowers/specs/2026-12-18-fleet-launcher-design.md
"""
from __future__ import annotations

import os
import queue
import sys
import threading
import time
import tkinter as tk
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
sys.path.insert(0, str(HERE))

from fleet_launcher_core import (  # noqa: E402
    DEVICE_KEYS,
    DEVICE_LABELS,
    NET_TIMEOUT_S,
    POLL_S,
    SETTINGS_REL,
    START_TIMEOUT_S,
    Choice,
    Status,
    button_for,
    check_server,
    choice_notes,
    default_server,
    fault_text,
    load_settings,
    resolve_workspace,
    save_settings,
    shell_command,
    status_from,
    status_on_read_failure,
)
from fleet_launcher_sys import Probe, observe, prechecks  # noqa: E402

COLORS = {
    Status.OFF: "#9e9e9e",
    Status.STARTING: "#f2c200",
    Status.ON: "#2e9e44",
    Status.STOPPING: "#f2c200",
    Status.FAULT: "#d32f2f",
}
DEVICES = tuple((key, DEVICE_LABELS[key]) for key in DEVICE_KEYS)


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.probe = Probe(REPO)
        self.settings_path = Path.home() / SETTINGS_REL
        self.status = Status.OFF
        self.deadline: float | None = None
        self.busy = False          # 검사 · 시작 · 정지 중에는 읽은 상태로 화면을 덮지 않는다
        self.polling = False
        self.read_failures = 0
        self.gen = 0               # 시작 · 정지 때마다 올림. 그 전에 시작한 상태 읽기는 버림
        self.events: queue.Queue = queue.Queue()

        c = load_settings(self.settings_path, default_server(REPO))
        self.kind = {key: tk.StringVar(value="mock" if mock else "real")
                     for key, mock in c.mocks().items()}
        self.server = tk.StringVar(value=c.server)
        self.message = tk.StringVar()
        self.note = tk.StringVar()
        self._build()
        for var in self.kind.values():
            var.trace_add("write", lambda *_: self._show_choice_notes())
        self._show_choice_notes()
        self._set_status(Status.OFF)
        self.root.after(0, self._poll)
        self.root.after(100, self._drain)

    # ---- 화면 ----

    def _build(self) -> None:
        self.root.title("주행 관제")
        frame = tk.Frame(self.root, padx=14, pady=12)
        frame.pack(fill="both", expand=True)
        self.inputs: list[tk.Widget] = []
        for row, (key, label) in enumerate(DEVICES):
            tk.Label(frame, text=label, width=8, anchor="w").grid(row=row, column=0, sticky="w")
            for col, (value, text) in enumerate((("real", "실물"), ("mock", "목업")), start=1):
                rb = tk.Radiobutton(frame, text=text, variable=self.kind[key], value=value)
                rb.grid(row=row, column=col, sticky="w")
                self.inputs.append(rb)
        tk.Label(frame, text="디스커버리 서버", anchor="w").grid(row=len(DEVICES), column=0,
                                                           sticky="w", pady=(8, 0))
        entry = tk.Entry(frame, textvariable=self.server, width=24)
        entry.grid(row=len(DEVICES), column=1, columnspan=2, sticky="we", pady=(8, 0))
        self.inputs.append(entry)

        line = tk.Frame(frame)
        line.grid(row=len(DEVICES) + 1, column=0, columnspan=3, sticky="we", pady=(14, 4))
        tk.Label(line, text="상태").pack(side="left")
        self.dot = tk.Canvas(line, width=16, height=16, highlightthickness=0)
        self.dot.pack(side="left", padx=(6, 2))
        self.dot_id = self.dot.create_oval(2, 2, 14, 14, outline="")
        self.status_label = tk.Label(line, width=8, anchor="w")
        self.status_label.pack(side="left")
        self.button = tk.Button(line, width=8, command=self._on_button)
        self.button.pack(side="right")

        tk.Label(frame, textvariable=self.message, justify="left", anchor="w",
                 wraplength=380).grid(row=len(DEVICES) + 2, column=0, columnspan=3, sticky="we")
        tk.Label(frame, textvariable=self.note, justify="left", anchor="w", fg="#555555",
                 wraplength=380).grid(row=len(DEVICES) + 3, column=0, columnspan=3, sticky="we")

    def _set_status(self, status: Status) -> None:
        self.status = status
        self.dot.itemconfigure(self.dot_id, fill=COLORS[status])
        self.status_label.configure(text=status.value)
        text, enabled = button_for(status)
        self.button.configure(text=text, state="normal" if enabled else "disabled")
        lock = "normal" if status is Status.OFF else "disabled"
        for w in self.inputs:
            w.configure(state=lock)

    def _show_choice_notes(self) -> None:
        self.note.set("\n".join(choice_notes(self._choice())))

    def _choice(self) -> Choice:
        mocks = {f"{k}_mock": self.kind[k].get() == "mock" for k in DEVICE_KEYS}
        return Choice(**mocks, server=self.server.get())

    # ---- 일 ----

    def _work(self, kind: str, fn) -> None:
        """fn을 작업 스레드에서 돌리고 결과를 (kind, 결과 또는 예외)로 넘긴다."""
        def run():
            try:
                result = fn()
            except Exception as e:   # 화면에 알리고 계속 돈다
                result = e
            self.events.put((kind, result))
        threading.Thread(target=run, daemon=True).start()

    def _poll(self) -> None:
        self._poll_now()
        self.root.after(POLL_S * 1000, self._poll)

    def _poll_now(self) -> None:
        if not self.polling:
            self.polling = True
            gen = self.gen
            self._work("observed", lambda: (gen, observe(self.probe)))

    def _begin(self, status: Status, text: str) -> None:
        self.busy = True
        self.gen += 1
        self._set_status(status)
        self.message.set(text)

    def _end(self) -> None:
        self.busy = False
        self.gen += 1

    def _on_button(self) -> None:
        if self.status is Status.OFF:
            self._start()
        elif self.status in (Status.ON, Status.FAULT):
            self._begin(Status.STOPPING, "끄는 중입니다(최대 20초)")
            self._work("stopped", self.probe.stop)

    def _start(self) -> None:
        server, err = check_server(self.server.get())
        ws, ws_err = resolve_workspace(os.environ, Path.home())
        if err or ws_err:
            self.message.set(err or ws_err)
            return
        choice = replace(self._choice(), server=server)
        self._begin(Status.STARTING, f"실행 전 확인 중입니다(망 확인에 최대 {NET_TIMEOUT_S}초)")

        def run():
            blockers, notes = prechecks(self.probe, choice, ws)
            if blockers:
                return choice, blockers, notes
            self.probe.start(shell_command(REPO, ws, choice))
            return choice, [], notes
        self._work("started", run)

    def _drain(self) -> None:
        while True:
            try:
                kind, result = self.events.get_nowait()
            except queue.Empty:
                break
            try:
                getattr(self, f"_on_{kind}")(result)
            except Exception as e:   # 처리 하나가 실패해도 이벤트 처리는 멈추지 않는다
                self.message.set(f"창 처리 중 오류: {e}")
        self.root.after(100, self._drain)

    def _on_observed(self, result) -> None:
        self.polling = False
        if isinstance(result, Exception):
            if not self.busy:
                self.read_failures += 1
                self._set_status(status_on_read_failure(self.status, self.read_failures))
                self.message.set(f"상태를 읽지 못했습니다({result})")
            return
        self.read_failures = 0
        gen, result = result
        if self.busy or gen != self.gen:
            return
        status = status_from(result, self.deadline, time.monotonic())
        if status is Status.ON:
            self.deadline = None
        if status is Status.FAULT:
            self.deadline = None
            self.message.set(fault_text(result))
        elif self.status is Status.FAULT:
            self.message.set("")
        self._set_status(status)

    def _on_started(self, result) -> None:
        self._end()
        if isinstance(result, Exception):
            self.message.set(f"실행하지 못했습니다: {result}")
            self._set_status(Status.OFF)
            self._poll_now()
            return
        choice, blockers, notes = result
        if blockers:
            self.message.set("\n".join(blockers + notes))
            self._set_status(Status.OFF)
            return
        self.deadline = time.monotonic() + START_TIMEOUT_S
        saved = ""
        try:
            save_settings(self.settings_path, choice)
        except OSError as e:
            saved = f"고른 값을 저장하지 못했습니다({e})"
        self.message.set("\n".join(x for x in ["띄웠습니다. 로그: tmux attach -t iponic-fleet",
                                                *notes, saved] if x))
        self._set_status(Status.STARTING)
        self._poll_now()

    def _on_stopped(self, result) -> None:
        self._end()
        self.deadline = None
        self.message.set(f"정지 중 문제가 있었습니다: {result}" if isinstance(result, Exception)
                         else "")
        self._poll_now()


def main() -> None:
    root = tk.Tk()
    root.resizable(False, False)
    App(root)
    root.mainloop()


if __name__ == "__main__":
    main()
