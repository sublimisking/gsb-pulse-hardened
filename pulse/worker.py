"""The single worker thread: user commands first, background steps when idle."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import Future, InvalidStateError
from dataclasses import dataclass
import logging
import threading
import time
from typing import Any

from pulse.store.vault import DecryptError

TICK_SECONDS = 3.0
STOP_SECONDS = 2.0

BUSY = "Başka bir işlem sürüyor."
UNEXPECTED = "Beklenmeyen bir hata oluştu. Ayrıntılar kayıt dosyasında."
CLOSING = {"ok": False, "status": "cancelled", "message": "Uygulama kapanıyor."}

_logger = logging.getLogger("pulse")
_logger.addHandler(logging.NullHandler())  # late threads must not fall back to unredacted stderr output

Result = dict[str, Any]


class Backoff:
    def __init__(self, *delays: float) -> None:
        self._delays = delays
        self.reset()

    def reset(self) -> None:
        self.failures, self._until = 0, float("-inf")

    def fail(self, now: float) -> None:
        self._until = now + self._delays[min(self.failures, len(self._delays) - 1)]
        self.failures += 1

    def ready(self, now: float) -> bool:
        return now >= self._until


@dataclass(eq=False)
class Command:
    run: Callable[[], Result | None]
    message: str = ""  # empty: not shown as busy in the UI
    future: Future | None = None  # None: started by the engine itself
    preemptible: bool = False


def _resolve(future: Future, result: Result) -> None:
    try:
        future.set_result(result)
    except InvalidStateError:
        pass


class Worker:
    """Without `start()` commands run in the calling thread, which is how the unit tests drive it."""

    _steps: list[tuple[Callable[[], None], Backoff]] = []

    def __init__(self, monotonic: Callable[[], float]) -> None:
        self._mono = monotonic
        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._stopping = threading.Event()
        self._interrupt = threading.Event()  # ends waits and logins: shutdown, or a user command is waiting
        self._worker: threading.Thread | None = None
        self._ticker: threading.Thread | None = None
        self._queued: Command | None = None
        self._after: Command | None = None  # a logout that waits for the running operation
        self._op: Command | None = None
        self._busy_message = ""
        self._woken = False
        self._generation = 0  # changes when an operation begins and ends
        self._beat = monotonic()  # last round without an error

    def publish(self) -> None:
        raise NotImplementedError

    def _operation_started(self) -> None:
        pass

    def _on_stop(self) -> None:
        raise NotImplementedError

    # -- threads

    def start(self) -> None:
        self._start_worker()
        self._ticker = threading.Thread(target=self._tick_loop, daemon=True, name="pulse-ticker")
        self._ticker.start()

    def _start_worker(self) -> None:
        self._worker = threading.Thread(target=self._work_loop, daemon=True, name="pulse-worker")
        self._worker.start()

    def running(self) -> bool:
        return self._worker is not None and self._worker.is_alive()

    def stop(self) -> None:
        """Bounded: a worker stuck in a request is left behind as a daemon thread."""
        with self._cond:
            if self._stopping.is_set():
                return
            self._stopping.set()
            self._interrupt.set()
            waiting = [c for c in (self._queued, self._after) if c]
            self._queued = self._after = None
            self._cond.notify_all()
        for command in waiting:
            _resolve(command.future, dict(CLOSING))
        deadline = time.monotonic() + STOP_SECONDS
        for thread in (self._worker, self._ticker):
            if thread and thread is not threading.current_thread():
                thread.join(max(0.0, deadline - time.monotonic()))
        closing = threading.Thread(target=self._on_stop, daemon=True)
        closing.start()
        closing.join(STOP_SECONDS)
        with self._lock:
            running = self._op
        if running and running.future:
            _resolve(running.future, dict(CLOSING))

    def nap(self, seconds: float) -> None:
        self._interrupt.wait(seconds)

    def wake(self) -> None:
        with self._cond:
            self._woken = True
            self._cond.notify_all()

    def _work_loop(self) -> None:
        while not self._stopping.is_set():
            self.step()
            with self._cond:
                if not (self._queued or self._after or self._woken or self._stopping.is_set()):
                    self._cond.wait(TICK_SECONDS)
                self._woken = False

    def _tick_loop(self) -> None:
        while not self._stopping.wait(1.0):
            try:
                self.pulse()
            except Exception:
                _logger.exception("Saniyelik denetim başarısız")

    def pulse(self) -> None:
        if self._worker and not self._worker.is_alive() and not self._stopping.is_set():
            _logger.error("Otomatik bağlanma durmuştu, yeniden başlatıldı")
            self._start_worker()

    # -- commands

    @property
    def busy(self) -> bool:
        with self._lock:
            return any((self._op, self._queued, self._after))

    def call(
        self, run: Callable[[], Result], message: str = "", *, busy_message: str = BUSY, patient: bool = False
    ) -> Result:
        """Run a user command on the worker and wait for it. Interrupts an unattended login.

        A `patient` command waits for a running operation instead of being refused, one at a time.
        """
        command = Command(run, message, Future())
        with self._cond:
            if self._stopping.is_set():
                return dict(CLOSING)
            if patient and self._after:
                command = self._after
            elif self._queued or self._after or (self._op and not self._op.preemptible):
                if not patient:
                    return {"ok": False, "status": "busy", "message": busy_message}
                self._after = command
            else:
                self._queued = command
                if self._op:
                    self._interrupt.set()
            self._cond.notify_all()
        if self._worker is None:
            self.step()
        return command.future.result()

    def step(self) -> None:
        """One round: a waiting command, otherwise the due background steps."""
        with self._cond:
            if self._queued:
                command, self._queued = self._queued, None
            else:
                command, self._after = self._after, None
            self._op = command
        if command:
            self._execute(command)
            return
        clean = True
        for step, backoff in self._steps:
            if not backoff.ready(self._mono()):
                clean = False
                continue
            try:
                step()
                backoff.reset()
            except Exception:
                clean = False
                backoff.fail(self._mono())
                _logger.exception("Otomatik bağlanma adımı başarısız: %s", step.__name__)
        if clean:
            self._beat = self._mono()

    def _execute(self, command: Command) -> None:
        with self._cond:
            if self._stopping.is_set() or (command.future is None and (self._queued or self._after)):
                self._op = None
                if command.future:
                    _resolve(command.future, dict(CLOSING))
                return
            self._op, self._busy_message = command, command.message
            self._generation += 1
            self._interrupt.clear()
            self._operation_started()
        self._beat = self._mono()
        result: Result | None = {"ok": False, "status": "error", "message": UNEXPECTED}
        try:
            if command.message:
                self.publish()
            result = command.run()
        except DecryptError as error:
            result = {"ok": False, "status": error.code, "message": str(error)}
        except Exception:
            if command.future is None:
                raise
            _logger.exception("İşlem tamamlanamadı")
        finally:
            with self._lock:
                self._op, self._busy_message = None, ""
                self._generation += 1
            self.publish()
            if command.future:
                _resolve(command.future, result)

    def progress(self, message: str) -> None:
        self._beat = self._mono()
        with self._lock:
            self._busy_message = message
        self.publish()
