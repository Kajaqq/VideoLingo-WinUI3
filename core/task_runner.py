"""Single-process sequential runner shared by Streamlit and the local API."""

from __future__ import annotations

import threading
import time
import traceback
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Callable, ClassVar


class StopTask(Exception):
    """Raised when the task is stopped by user."""

    pass


@dataclass
class TaskRunner:
    """Manages a background thread that executes a sequence of steps with pause/stop control."""

    # Public read-only state
    state: str = "idle"  # idle | running | paused | stopping | stopped | completed | error
    current_step: int = -1  # 0-indexed, -1 = not started
    total_steps: int = 0
    current_label: str = ""
    error_msg: str = ""
    pause_message: str = ""  # why the task paused itself, empty when the user paused it
    run_id: str = ""  # new for every start(), so clients can tell runs apart
    sub_done: int = 0  # progress inside the current step, from report()
    sub_total: int = 0
    detail: str = ""
    llm_cost: float = 0.0  # LLM cost of this run in USD, when the server reports it (OpenRouter)
    llm_requests: int = 0  # requests with a reported cost
    seq: int = 0  # id of the last event

    # Internal
    _pause_event: threading.Event = field(default_factory=threading.Event)
    _stop_event: threading.Event = field(default_factory=threading.Event)
    _thread: threading.Thread | None = None
    _steps: list = field(default_factory=list)
    _events: deque = field(default_factory=lambda: deque(maxlen=2000))
    _events_lock: threading.Lock = field(default_factory=threading.Lock)
    _last_report: float = 0.0

    # Class-level pointer to the currently executing runner so that long-running
    # core functions can call ``TaskRunner.check_cancel()`` without needing a
    # direct reference. The pointer is only meaningful inside the background
    # thread that ``start()`` launches.
    _current: ClassVar["TaskRunner | None"] = None

    def __post_init__(self):
        self._pause_event.set()  # not paused initially

    # ------ Cancellation and progress helpers (called from core code) ------

    @classmethod
    def check_cancel(cls) -> None:
        """Block while paused and raise :class:`StopTask` if a stop was requested.

        Safe to call from any thread; becomes a no-op when no runner is active
        (e.g. when core scripts are invoked from the CLI).
        """
        runner = cls._current
        if runner is None:
            return
        # Block while paused so long loops freeze on pause too.
        runner._pause_event.wait()
        if runner._stop_event.is_set():
            raise StopTask()

    @classmethod
    def report(cls, done, total, detail=""):
        """Progress inside the current step from long loops; a no-op without an active runner."""
        runner = cls._current
        if runner is None:
            return
        runner.sub_done, runner.sub_total, runner.detail = done, total, detail
        now = time.monotonic()
        # At most ten events a second, but always the first and the last one
        if done <= 0 or done >= total or now - runner._last_report >= 0.1:
            runner._last_report = now
            runner._emit("progress", done=done, total=total, detail=detail, overall=runner.progress)

    @classmethod
    def add_cost(cls, cost):
        """Add the cost of one LLM request (called from worker threads); a no-op without an active runner."""
        runner = cls._current
        if runner is None:
            return
        with runner._events_lock:
            runner.llm_cost += cost
            runner.llm_requests += 1
            total, requests = runner.llm_cost, runner.llm_requests
        runner._emit("cost", cost=total, requests=requests)

    # ------ Events (read by the local API) ------

    def _emit(self, kind, **data):
        with self._events_lock:
            self.seq += 1
            self._events.append((self.seq, kind, {"run_id": self.run_id, **data}))

    def _emit_state(self):
        self._emit("state", state=self.state, pause_message=self.pause_message or None,
                   error=self.error_msg or None)

    def emit_log(self, text):
        self._emit("log", text=text)

    def events_after(self, seq):
        """(events after seq, complete); complete is False when some of them are no longer kept."""
        with self._events_lock:
            if seq > self.seq:
                return [], False
            events = [event for event in self._events if event[0] > seq]
            oldest = self._events[0][0] if self._events else self.seq + 1
            return events, seq >= oldest - 1

    # ------ Control API ------

    def start(self, steps: list[tuple[str, Callable]]):
        """Start executing steps in a background thread.

        Args:
            steps: list of (label, callable) — each callable takes no args.
        """
        if self.is_active:
            raise RuntimeError("A task is already active")

        self._steps = steps
        self.total_steps = len(steps)
        self.current_step = -1
        self.current_label = ""
        self.error_msg = ""
        self.pause_message = ""
        self.sub_done = self.sub_total = 0
        self.detail = ""
        self.llm_cost, self.llm_requests = 0.0, 0
        self.run_id = uuid.uuid4().hex
        self.state = "running"
        self._emit_state()

        self._pause_event.set()
        self._stop_event.clear()

        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def pause(self, message: str = ""):
        if self.state == "running":
            self._pause_event.clear()
            self.pause_message = message
            self.state = "paused"
            self._emit_state()

    def resume(self):
        if self.state == "paused":
            self.pause_message = ""
            self._pause_event.set()
            self.state = "running"
            self._emit_state()

    def stop(self):
        """Request stop. The task will halt before the next step."""
        if self.state in ("running", "paused"):
            self.state = "stopping"
            self.pause_message = ""
            self._stop_event.set()
            self._pause_event.set()  # unblock if paused so thread can exit
            self._emit_state()

    def reset(self):
        """Reset to idle state (only when not running)."""
        if not self.is_active:
            self.state = "idle"
            self.current_step = -1
            self.total_steps = 0
            self.current_label = ""
            self.error_msg = ""
            self.pause_message = ""
            self.sub_done = self.sub_total = 0
            self.detail = ""
            self._steps = []
            self._emit_state()

    @property
    def is_active(self) -> bool:
        return self.state in ("running", "paused", "stopping") or bool(self._thread and self._thread.is_alive())

    @property
    def is_done(self) -> bool:
        return self.state in ("completed", "stopped", "error")

    @property
    def progress(self) -> float:
        """0.0 to 1.0, including the progress inside the current step"""
        if self.total_steps == 0:
            return 0.0
        if self.state == "completed":
            return 1.0
        sub = min(self.sub_done / self.sub_total, 1.0) if self.sub_total > 0 else 0.0
        return (max(self.current_step, 0) + sub) / self.total_steps

    # ------ Internal ------

    def _run(self):
        """Execute steps sequentially in background thread."""
        type(self)._current = self
        try:
            for i, (label, func) in enumerate(self._steps):
                # Check stop before each step
                if self._stop_event.is_set():
                    self.state = "stopped"
                    return

                # Block if paused
                self._pause_event.wait()

                # Check stop again after resume
                if self._stop_event.is_set():
                    self.state = "stopped"
                    return

                self.current_step = i
                self.current_label = label
                self.sub_done = self.sub_total = 0
                self.detail = ""
                self._emit("step", index=i, total=self.total_steps, label=label, overall=self.progress)
                func()
                self.check_cancel()

            self.state = "completed"
        except StopTask:
            self.state = "stopped"
        except Exception as e:
            self.error_msg = str(e)
            self.state = "error"
            traceback.print_exc()
        finally:
            if type(self)._current is self:
                type(self)._current = None
            self._emit_state()
